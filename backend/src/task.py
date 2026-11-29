import asyncio

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Optional

from src.logger import RipLogger
from src.metadata import SongMetadata
from src.models import PlaylistInfo
from src.types import SongInfo, M3U8Info, ParentDoneHandler


class Status(StrEnum):
    WAITING = "WAITING"
    DOWNLOADING = "DOWNLOADING"
    DECRYPTING = "DECRYPTING"
    DONE = "DONE"
    FAILED = "FAILED"


@dataclass
class Task:
    adamId: str
    parentDone: Optional[ParentDoneHandler] = None
    playlist: Optional[PlaylistInfo] = None
    status: Status = Status.WAITING
    info: Optional[SongInfo] = None
    m3u8Info: Optional[M3U8Info] = None
    metadata: Optional[SongMetadata] = None
    metadata_mapping_sources: dict[str, str] = field(default_factory=dict)
    metadata_mapping_summary: str = ""
    metadata_mapping_requested: str = "auto"
    local_filename: Optional[str] = None
    logger: Optional[RipLogger] = None
    decrypted_samples_futures: dict[int, asyncio.Future] = field(default_factory=dict)
    error: Optional[Exception] = None
    progress_percent: Optional[float] = None
    progress_label: Optional[str] = None
    downloaded_bytes: Optional[int] = None
    total_bytes: Optional[int] = None
    progress_source: Optional[str] = None

    def update_status(self, status: Status):
        self.status = status

    def update_progress(self, *, percent: Optional[float] = None, label: Optional[str] = None,
                        downloaded_bytes: Optional[int] = None, total_bytes: Optional[int] = None,
                        source: Optional[str] = None):
        if percent is not None:
            self.progress_percent = max(0.0, min(100.0, float(percent)))
        if label is not None:
            self.progress_label = label
        if downloaded_bytes is not None:
            self.downloaded_bytes = int(downloaded_bytes)
        if total_bytes is not None:
            self.total_bytes = int(total_bytes)
        if source is not None:
            self.progress_source = source

    def clear_progress(self):
        self.progress_percent = None
        self.progress_label = None
        self.downloaded_bytes = None
        self.total_bytes = None
        self.progress_source = None

    def progress_dict(self) -> dict:
        return {
            'progress_percent': self.progress_percent,
            'progress_label': self.progress_label,
            'downloaded_bytes': self.downloaded_bytes,
            'total_bytes': self.total_bytes,
            'progress_source': self.progress_source,
        }
