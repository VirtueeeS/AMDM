import asyncio
import copy
import subprocess
from typing import Dict, Optional

from creart import it
from tenacity import retry, stop_after_attempt, wait_fixed

from src.grpc.manager import (
    WrapperManager,
    decrypt_failure_exception,
    raise_unwrapped_retry_error,
    raise_unwrapped_wrapper_error,
)

from src.api import WebAPI
from src.config import Config
from src.exceptions import CodecNotFoundException, SongNotPassIntegrityCheckException
from src.flags import Flags
from src.lyrics_fallback import fetch_fallback_lyrics
from src.legacy.decrypt import WidevineDecrypt
from src.legacy.mp4 import decrypt as legacy_decrypt
from src.legacy.mp4 import extract_media as legacy_extract_media
from src.logger import RipLogger, GlobalLogger
from src.measurer import Measurer
from src.metadata import SongMetadata
from src.metadata_mapping import resolve_display_metadata
from src.models import PlaylistInfo
from src.mp4 import extract_media, extract_song, encapsulate, write_metadata, fix_encapsulate, fix_esds_box, \
    check_song_integrity
from src.save import save
from src.task import Task, Status
from src.types import Codec, ParentDoneHandler
from src.url import Song, Album, URLType, Playlist
from src.utils import get_codec_from_codec_id, check_song_existence, check_song_exists, if_raw_atmos, \
    check_album_existence, playlist_write_song_index, run_sync, safely_create_task, language_exist, query_language


class DownloadManager:
    def __init__(self):
        self.adam_id_task_mapping: Dict[str, Task] = {}
        self.task_lock = asyncio.Semaphore(it(Config).download.maxRunningTasks)

    async def register_task(self, task: Task):
        self.adam_id_task_mapping[task.adamId] = task
        await self.task_lock.acquire()
        it(Measurer).record_task_start()

    async def unregister_task(self, task: Task):
        if task.adamId in self.adam_id_task_mapping:
            del self.adam_id_task_mapping[task.adamId]
            self.task_lock.release()
            it(Measurer).record_task_finish()

    def get_task(self, adam_id: str) -> Optional[Task]:
        return self.adam_id_task_mapping.get(adam_id)


class Ripper:
    def __init__(self):
        self.download_manager = DownloadManager()

    async def rip_song(self, url: Song, codec: str, flags: Flags = Flags(),
                       parent_done: ParentDoneHandler = None, playlist: PlaylistInfo = None,
                       timeout_sec: int = 0, album_override: Optional[dict] = None):
        if self.download_manager.get_task(url.id):
            if parent_done:
                await parent_done.try_done()
            return

        task = Task(adamId=url.id, parentDone=parent_done, playlist=playlist)
        task.logger = RipLogger(URLType.Song, task.adamId)

        try:
            await self.download_manager.register_task(task)

            raw_metadata = await it(WebAPI).get_song_info(task.adamId, url.storefront, flags.language)
            album_data = await it(WebAPI).get_album_info(raw_metadata.relationships.albums.data[0].id, url.storefront,
                                                         flags.language)

            display_mapping_result = None
            mapping_cfg = it(Config).metadataMapping
            if mapping_cfg.enable:
                target_storefront = mapping_cfg.targetStorefront.strip().lower()
                if target_storefront and target_storefront != url.storefront.lower():
                    target_language = mapping_cfg.targetLanguage.strip()
                    if not target_language:
                        language_info = query_language(target_storefront)
                        target_language = language_info[0] if language_info else flags.language
                    try:
                        display_mapping_result = await resolve_display_metadata(
                            api=it(WebAPI),
                            source_song=raw_metadata,
                            source_album=album_data,
                            source_storefront=url.storefront,
                            target_storefront=target_storefront,
                            target_language=target_language,
                            duration_tolerance_ms=mapping_cfg.durationToleranceMs,
                            mapping_cfg=mapping_cfg,
                            meta_override=flags.meta_storefront,
                            language_resolver=query_language,
                        )
                    except Exception as e:
                        it(GlobalLogger).logger.warning(f"Metadata mapping failed for {task.adamId}: {e}")

            task.metadata = SongMetadata.parse_from_song_data(raw_metadata)
            task.metadata.parse_from_album_data(album_data)

            display_fields = [field for field in ('title', 'artist') if field in mapping_cfg.overrideFields]
            if display_mapping_result:
                if getattr(display_mapping_result, "field_values", None):
                    mapped_values = {k: v for k, v in display_mapping_result.field_values.items() if k in display_fields}
                    if mapped_values:
                        task.metadata.apply_display_values(mapped_values)
                elif display_fields:
                    task.metadata.apply_display_overrides(
                        display_mapping_result.song,
                        display_mapping_result.album,
                        display_fields,
                    )

            path_metadata = None
            if album_override:
                album_name = album_override.get('album')
                album_artist = album_override.get('album_artist')
                album_id = album_override.get('album_id')
                if album_name:
                    task.metadata.album = album_name
                if album_artist:
                    task.metadata.album_artist = album_artist
                if album_id:
                    task.metadata.album_id = str(album_id)
                path_metadata = copy.copy(task.metadata)

            task.logger.set_fullname(task.metadata.artist, task.metadata.title)
            task.logger.create()
            if display_mapping_result:
                details = ""
                applied_fields = [k for k in (getattr(display_mapping_result, "field_values", {}) or {}).keys() if k in display_fields]
                if getattr(display_mapping_result, "field_sources", None) and applied_fields:
                    task.metadata_mapping_sources = {
                        k: (url.storefront.upper() if display_mapping_result.field_sources.get(k) == "source" else str(display_mapping_result.field_sources.get(k)).upper())
                        for k in applied_fields
                    }
                    task.metadata_mapping_summary = ",".join(
                        f"{k}->{task.metadata_mapping_sources.get(k)}"
                        for k in applied_fields
                    )
                    details = " fields=" + ",".join(
                        f"{k}->{display_mapping_result.field_sources.get(k)}({display_mapping_result.field_reasons.get(k)})"
                        for k in applied_fields
                    )
                else:
                    task.metadata_mapping_sources = {k: display_mapping_result.storefront.upper() for k in applied_fields}
                    task.metadata_mapping_summary = display_mapping_result.storefront.upper()
                task.logger.logger.info(
                    f"Display metadata mapped to {display_mapping_result.storefront.upper()} via {display_mapping_result.strategy}/{display_mapping_result.track_match}{details}"
                )
            else:
                if flags.meta_storefront == "off":
                    task.metadata_mapping_summary = "关闭"
                else:
                    task.metadata_mapping_summary = url.storefront.upper()

            if it(Config).region.languageNotExistWarning and not language_exist(url.storefront, flags.language):
                default_language, _ = query_language(url.storefront)
                task.logger.language_not_exist(url.storefront, flags.language, default_language)

            if not await check_song_existence(url.id, url.storefront):
                task.logger.not_exist()
                task.update_status(Status.FAILED)
                task.error = Exception("Song not found on Apple Music")
                return

            task.metadata.cover = await it(WebAPI).get_cover(task.metadata.cover_url,
                                                             it(Config).download.coverFormat,
                                                             it(Config).download.coverSize)

            if raw_metadata.attributes.hasTimeSyncedLyrics:
                try:
                    task.metadata.lyrics = await it(WrapperManager).lyrics(task.adamId, flags.language, url.storefront)
                except Exception as exc:
                    task.logger.logger.warning(f"Apple Music lyrics unavailable for {task.adamId}: {exc}")
                    try:
                        task.metadata.lyrics, lyrics_source = await fetch_fallback_lyrics(
                            task.metadata.title or "",
                            task.metadata.artist or "",
                            task.metadata.album or "",
                            raw_metadata.attributes.durationInMillis,
                        )
                        if task.metadata.lyrics:
                            task.logger.logger.info(f"Lyrics filled from {lyrics_source} for {task.adamId}")
                        else:
                            task.logger.lyrics_not_exist()
                    except Exception as fallback_exc:
                        task.logger.logger.warning(f"Lyrics fallback failed for {task.adamId}: {fallback_exc}")
                        task.logger.lyrics_not_exist()

            if playlist:
                task.metadata.set_playlist_index(playlist.songIdIndexMapping.get(url.id))

            if not flags.force_save and check_song_exists(task.metadata, codec, playlist):
                task.logger.already_exist()
                task.update_status(Status.DONE)
                return

            m3u8_url = await self._get_m3u8_url(task, codec, raw_metadata)

            if codec == Codec.AAC_LEGACY or (
                    it(Config).download.codecAlternative and not raw_metadata.attributes.extendedAssetUrls.enhancedHls and Codec.AAC_LEGACY in it(
                    Config).download.codecPriority):
                await self._rip_song_legacy(task, timeout_sec, path_metadata)
                return

            if not m3u8_url:
                task.logger.logger.error("Lossless audio does not exist")
                task.update_status(Status.FAILED)
                task.error = Exception("Lossless audio does not exist")
                return

            try:
                task.m3u8Info = await extract_media(m3u8_url, codec, task)
            except CodecNotFoundException:
                task.logger.audio_not_exist()
                task.update_status(Status.FAILED)
                task.error = CodecNotFoundException(f"Audio codec '{codec}' not found")
                return

            task.logger.selected_codec(task.m3u8Info.codec_id)
            if all([bool(task.m3u8Info.bit_depth), bool(task.m3u8Info.sample_rate)]):
                task.metadata.set_bit_depth_and_sample_rate(task.m3u8Info.bit_depth, task.m3u8Info.sample_rate)
                if not flags.force_save and check_song_exists(task.metadata, codec, playlist):
                    task.logger.already_exist()
                    task.update_status(Status.DONE)
                    return

            task.logger.logger.info("Waiting for available download streams...")

            async def _phase2():
                task.logger.downloading()
                task.update_status(Status.DOWNLOADING)
                task.update_progress(percent=1, label='准备下载', source='apple')

                async def _download_progress(downloaded: int, total: int):
                    percent = 5 if total <= 0 else max(5.0, min(70.0, downloaded * 70.0 / total))
                    task.update_progress(
                        percent=percent,
                        label=f'下载中 {int(percent)}%',
                        downloaded_bytes=downloaded,
                        total_bytes=total,
                        source='apple',
                    )

                raw_song = await it(WebAPI).download_song_with_progress(task.m3u8Info.uri, _download_progress)

                task.logger.decrypting()
                task.update_status(Status.DECRYPTING)
                task.update_progress(percent=78, label='解密中', source='apple')

                task.info = await run_sync(extract_song, raw_song, get_codec_from_codec_id(task.m3u8Info.codec_id))
                for i in range(len(task.info.samples)):
                    task.decrypted_samples_futures[i] = asyncio.get_running_loop().create_future()

                decryption_tasks = []
                for sampleIndex, sample in enumerate(task.info.samples):
                    decryption_tasks.append(
                        self.decrypt_sample_with_retry(task.adamId, task.m3u8Info.keys[sample.descIndex], sample.data,
                                                       sampleIndex)
                    )
                    if sampleIndex % 100 == 0:
                        await asyncio.sleep(0)

                try:
                    await asyncio.gather(*decryption_tasks)
                except Exception as exc:
                    raise_unwrapped_retry_error(exc, 'Apple Music 音频解密')

                decrypted_samples = []
                for i in range(len(task.info.samples)):
                    decrypted_samples.append(task.decrypted_samples_futures[i].result())

                local_codec = get_codec_from_codec_id(task.m3u8Info.codec_id)

                song_bytes = await run_sync(encapsulate, task.info, bytes().join(decrypted_samples),
                                            it(Config).download.atmosConventToM4a)
                if not if_raw_atmos(local_codec, it(Config).download.atmosConventToM4a):
                    if local_codec != Codec.EC3 and local_codec != Codec.AC3:
                        song_bytes = await run_sync(fix_encapsulate, song_bytes)
                    song_bytes = await run_sync(write_metadata, song_bytes, task.metadata, it(Config).metadata.embedMetadata,
                                                it(Config).download.coverFormat, task.info.params)
                    if local_codec == Codec.AAC or local_codec == Codec.AAC_DOWNMIX or local_codec == Codec.AAC_BINAURAL:
                        song_bytes = await run_sync(fix_esds_box, task.info.raw, song_bytes)

                if not await run_sync(check_song_integrity, song_bytes):
                    if it(Config).download.failedSongNotPassIntegrityCheck:
                        task.logger.failed_integrity(True)
                        task.update_status(Status.FAILED)
                        raise SongNotPassIntegrityCheckException("Integrity Check Failed")
                    else:
                        task.logger.failed_integrity(False)
                        task.error = SongNotPassIntegrityCheckException("Integrity Check Warning")

                local_filename = await run_sync(save, song_bytes, local_codec, task.metadata, task.playlist, path_metadata)
                task.local_filename = local_filename
                task.logger.saved()
                task.update_progress(percent=100, label='下载完成', source='apple')
                task.update_status(Status.DONE)

                if it(Config).download.afterDownloaded:
                    command = it(Config).download.afterDownloaded.format(filename=local_filename)
                    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            if timeout_sec > 0:
                await asyncio.wait_for(_phase2(), timeout=timeout_sec)
            else:
                await _phase2()

        except asyncio.TimeoutError:
            task.logger.logger.warning("Task processing timed out after waiting in queue")
            task.update_status(Status.FAILED)
            task.error = Exception("Task execution timed out")

        except Exception as e:
            task.logger.logger.exception(f"Error processing song: {e}")
            task.update_status(Status.FAILED)
            task.error = e
        except asyncio.CancelledError:
            task.logger.logger.warning("Task processing timed out or was cancelled")
            task.update_status(Status.FAILED)
            task.error = Exception("Task execution timed out")
            raise
        finally:
            await self.download_manager.unregister_task(task)
            task.update_status(task.status)
            if task.parentDone:
                await task.parentDone.try_done()

    async def _get_m3u8_url(self, task: Task, codec: str, raw_metadata) -> Optional[str]:
        if not raw_metadata.attributes.extendedAssetUrls:
            task.logger.audio_not_exist()
            return None

        m3u8_url = None
        if codec == Codec.ALAC and raw_metadata.attributes.extendedAssetUrls.enhancedHls:
            try:
                m3u8_url = await it(WrapperManager).m3u8(task.adamId)
            except Exception as exc:
                raise_unwrapped_wrapper_error(exc, '获取 Apple Music ALAC 播放地址')
        else:
            if codec != Codec.AAC_LEGACY:
                m3u8_url = raw_metadata.attributes.extendedAssetUrls.enhancedHls

        return m3u8_url

    async def _rip_song_legacy(self, task: Task, timeout_sec: int = 0, path_metadata: Optional[SongMetadata] = None):
        try:
            try:
                webplayback = await it(WrapperManager).webPlayback(task.adamId)
            except Exception as exc:
                raise_unwrapped_wrapper_error(exc, '获取 Apple Music legacy 播放地址')
            task.m3u8Info = await legacy_extract_media(webplayback)

            async def _phase2():
                task.logger.downloading()
                task.update_status(Status.DOWNLOADING)
                task.update_progress(percent=1, label='准备下载', source='apple-legacy')

                async def _download_progress(downloaded: int, total: int):
                    percent = 5 if total <= 0 else max(5.0, min(70.0, downloaded * 70.0 / total))
                    task.update_progress(
                        percent=percent,
                        label=f'下载中 {int(percent)}%',
                        downloaded_bytes=downloaded,
                        total_bytes=total,
                        source='apple-legacy',
                    )

                raw_song = await it(WebAPI).download_song_with_progress(task.m3u8Info.uri, _download_progress)
                task.info = await run_sync(extract_song, raw_song, Codec.AAC_LEGACY)

                task.logger.decrypting()
                task.update_status(Status.DECRYPTING)
                task.update_progress(percent=78, label='解密中', source='apple-legacy')
                wvDecrypt = WidevineDecrypt()
                challenge = wvDecrypt.generate_challenge(task.m3u8Info.keys[0].split(",")[1])
                try:
                    wvLicense = await it(WrapperManager).license(adam_id=task.adamId, challenge=challenge,
                                                                 kid=task.m3u8Info.keys[0])
                except Exception as exc:
                    raise_unwrapped_wrapper_error(exc, '获取 Apple Music license')
                keys = wvDecrypt.generate_key(wvLicense)
                song_bytes = await run_sync(legacy_decrypt, raw_song, keys[1].kid.hex, keys[1].key.hex())

                song_bytes = await run_sync(write_metadata, song_bytes, task.metadata, it(Config).metadata.embedMetadata,
                                            it(Config).download.coverFormat, task.info.params)

                if not await run_sync(check_song_integrity, song_bytes):
                    task.logger.failed_integrity(True)

                local_filename = await run_sync(save, song_bytes, Codec.AAC_LEGACY, task.metadata, task.playlist, path_metadata)
                task.local_filename = local_filename
                task.logger.saved()
                task.update_progress(percent=100, label='下载完成', source='apple-legacy')
                task.update_status(Status.DONE)

                if it(Config).download.afterDownloaded:
                    command = it(Config).download.afterDownloaded.format(filename=local_filename)
                    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            if timeout_sec > 0:
                await asyncio.wait_for(_phase2(), timeout=timeout_sec)
            else:
                await _phase2()

        except asyncio.TimeoutError:
            task.logger.logger.warning("Task processing timed out after waiting in queue")
            task.update_status(Status.FAILED)
            task.error = Exception("Legacy Task execution timed out")
        except Exception as e:
            task.logger.logger.exception(f"Legacy rip failed: {e}")
            task.update_status(Status.FAILED)
            task.error = e
            raise e

    async def rip_album(self, url: Album, codec: str, flags: Flags = Flags(), parent_done: ParentDoneHandler = None):
        album_info = await it(WebAPI).get_album_info(url.id, url.storefront, flags.language)
        logger = RipLogger(url.type, url.id)
        logger.set_fullname(album_info.data[0].attributes.artistName, album_info.data[0].attributes.name)

        logger.create()
        if not await check_album_existence(url.id, url.storefront):
            logger.not_exist()
            return

        async def on_children_done():
            logger.done()
            if parent_done:
                await parent_done.try_done()

        done_handler = ParentDoneHandler(len(album_info.data[0].relationships.tracks.data), on_children_done)
        album_attrs = album_info.data[0].attributes
        album_override = {
            'album': getattr(album_attrs, 'name', None),
            'album_artist': getattr(album_attrs, 'artistName', None),
        }

        for track in album_info.data[0].relationships.tracks.data:
            song = Song(id=track.id, storefront=url.storefront, url="", type=URLType.Song)
            safely_create_task(self.rip_song(song, codec, flags, done_handler, album_override=album_override))

    async def rip_artist(self, url: Album, codec: str, flags: Flags = Flags()):
        artist_info = await it(WebAPI).get_artist_info(url.id, url.storefront, flags.language)
        logger = RipLogger(url.type, url.id)
        logger.set_fullname(artist_info.data[0].attributes.name)

        logger.create()

        async def on_children_done():
            logger.done()

        if flags.include_participate_in_works:
            songs = await it(WebAPI).get_songs_from_artist(url.id, url.storefront, flags.language)
            done_handler = ParentDoneHandler(len(songs), on_children_done)
            for song_url in songs:
                safely_create_task(self.rip_song(Song.parse_url(song_url), codec, flags, done_handler))
        else:
            albums = await it(WebAPI).get_albums_from_artist(url.id, url.storefront, flags.language)
            done_handler = ParentDoneHandler(len(albums), on_children_done)
            for album_url in albums:
                safely_create_task(self.rip_album(Album.parse_url(album_url), codec, flags, done_handler))

    async def rip_playlist(self, url: Playlist, codec: str, flags: Flags = Flags()):
        playlist_info = await it(WebAPI).get_playlist_info_and_tracks(url.id, url.storefront, flags.language)
        playlist_info = playlist_write_song_index(playlist_info)
        logger = RipLogger(url.type, url.id)
        logger.set_fullname(playlist_info.data[0].attributes.curatorName, playlist_info.data[0].attributes.name)

        logger.create()

        async def on_children_done():
            logger.done()

        done_handler = ParentDoneHandler(len(playlist_info.data[0].relationships.tracks.data), on_children_done)

        for track in playlist_info.data[0].relationships.tracks.data:
            song = Song(id=track.id, storefront=url.storefront, url="", type=URLType.Song)
            safely_create_task(self.rip_song(song, codec, flags, done_handler, playlist=playlist_info))

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(1))
    async def decrypt_sample_with_retry(self, adam_id: str, key: str, sample: bytes, sample_index: int):
        task = self.download_manager.get_task(adam_id)
        if not task:
            raise Exception("Task cancelled or not found")

        if task.decrypted_samples_futures[sample_index].done():
            task.decrypted_samples_futures[sample_index] = asyncio.get_running_loop().create_future()

        future = task.decrypted_samples_futures[sample_index]
        await it(WrapperManager).decrypt(adam_id, key, sample, sample_index)
        return await future

    async def on_decrypt_success(self, adam_id: str, key: str, sample: bytes, sample_index: int):
        it(Measurer).record_decrypt(len(sample))
        task = self.download_manager.get_task(adam_id)
        if task and sample_index in task.decrypted_samples_futures:
            if not task.decrypted_samples_futures[sample_index].done():
                task.decrypted_samples_futures[sample_index].set_result(sample)

    async def on_decrypt_failed(self, adam_id: str, key: str, sample: bytes, sample_index: int, detail: str | None = None):
        task = self.download_manager.get_task(adam_id)
        if task and sample_index in task.decrypted_samples_futures:
            if not task.decrypted_samples_futures[sample_index].done():
                task.decrypted_samples_futures[sample_index].set_exception(decrypt_failure_exception(detail))

    # Removed recv_decrypted_sample and on_decrypt_done as they are replaced by linear flow in rip_song
