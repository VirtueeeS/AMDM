from pathlib import Path
import re

app = Path('/opt/amd-dashboard/static/app.js')
index = Path('/opt/amd-dashboard/static/index.html')
style = Path('/opt/amd-dashboard/static/style.css')
text = app.read_text()

if "let downloadTrackCache" not in text:
    text = text.replace("let downloadSource = null;\n", "let downloadSource = null;\nlet downloadTrackCache = new Map();\nlet downloadTrackLoading = null;\n", 1)

helpers = r'''
function downloadTrackCacheKey(pathHint, source) {
  return `${source || ''}|${pathHint || ''}`;
}
function downloadTrackItem(t) {
  const num = t.track ? `${t.disc && t.disc > 1 ? `${t.disc}-` : ''}${String(t.track).padStart(2, '0')}` : '';
  return `<div class="song-row download-track-row"><div><div class="title">${num ? `<span class="track-no">${esc(num)}</span>` : ''}${esc(t.title || '未知歌曲')}</div><div class="meta">${esc([t.file, fmtBytes(t.bytes)].filter(Boolean).join(' · '))}</div></div><div class="badges"><span class="badge ok">${esc(t.format || 'Audio')}</span>${t.disc && t.disc > 1 ? `<span class="badge">Disc ${esc(t.disc)}</span>` : ''}</div></div>`;
}
function renderDownloadTracksBox(album, tracksPayload) {
  if (!album?.path_hint) return '<div class="empty">这个专辑没有可读取的下载路径，暂时无法列出曲目。</div>';
  if (!tracksPayload) return '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在读取下载文件中的曲目…</div>';
  if (tracksPayload.ok === false) return `<div class="alert">曲目读取失败：${esc(tracksPayload.error || '未知错误')}</div>`;
  const tracks = tracksPayload.tracks || [];
  return tracks.length ? tracks.map(downloadTrackItem).join('') : '<div class="empty">没有在下载目录中找到音频文件。</div>';
}
async function loadDownloadAlbumTracks(album) {
  if (!album?.path_hint) return;
  const source = downloadSourceOf(album);
  const key = downloadTrackCacheKey(album.path_hint, source);
  if (downloadTrackCache.has(key) || downloadTrackLoading === key) return;
  downloadTrackLoading = key;
  renderAlbums();
  try {
    const data = await fetchJsonWithTimeout(`/api/download-tracks?path=${encodeURIComponent(album.path_hint)}&source=${encodeURIComponent(source)}`, 60000);
    downloadTrackCache.set(key, data);
  } catch (e) {
    downloadTrackCache.set(key, { ok:false, error:e.message, tracks:[] });
  } finally {
    if (downloadTrackLoading === key) downloadTrackLoading = null;
    if (downloadView === 'album' && downloadAlbum === album.album && downloadArtist === album.artist && downloadSource === source) renderAlbums();
  }
}

'''
if 'function downloadTrackItem(' not in text:
    marker = 'function downloadAlbumRow(row) {\n'
    if marker not in text:
        raise SystemExit('downloadAlbumRow marker not found')
    text = text.replace(marker, helpers + marker, 1)

old = """    detail.innerHTML = `${navCrumbs(a.album || '专辑详情', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '))}${albumDetailHero(downloadCoverUrl(a), 'DL', 'Downloaded Album', a.album || '未知专辑', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '), sources, metrics)}<section class=\"detail-section\"><div class=\"detail-section-head\"><h3>下载来源</h3><p>按真实下载任务去重展示；文件库扫描只用于补充封面和路径。</p></div><div class=\"detail-info-list\">${rows.length ? rows.map(downloadAlbumRow).join('') : '<div class=\"empty\">暂无可展示的下载记录。</div>'}</div></section>`;
    grid.innerHTML = '';
    bindDownloadClicks();
    return true;
"""
new = """    const trackKey = downloadTrackCacheKey(a.path_hint, downloadSourceOf(a));
    const trackPayload = downloadTrackCache.get(trackKey);
    detail.innerHTML = `${navCrumbs(a.album || '专辑详情', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '))}${albumDetailHero(downloadCoverUrl(a), 'DL', 'Downloaded Album', a.album || '未知专辑', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '), sources, metrics)}<section class=\"detail-section\"><div class=\"detail-section-head\"><h3>曲目列表</h3><p>从下载目录读取实际音频文件，按曲序展示每首歌。</p></div><div class=\"song-list download-track-list\">${renderDownloadTracksBox(a, trackPayload)}</div></section><section class=\"detail-section compact\"><div class=\"detail-section-head\"><h3>下载来源</h3><p>按真实下载任务去重展示；文件库扫描只用于补充封面和路径。</p></div><div class=\"detail-info-list\">${rows.length ? rows.map(downloadAlbumRow).join('') : '<div class=\"empty\">暂无可展示的下载记录。</div>'}</div></section>`;
    grid.innerHTML = '';
    bindDownloadClicks();
    loadDownloadAlbumTracks(a);
    return true;
"""
if old not in text:
    raise SystemExit('download detail html block not found')
text = text.replace(old, new, 1)

html = index.read_text()
html = re.sub(r'/app\.js\?v=\d+', '/app.js?v=2026050407', html)
index.write_text(html)
app.write_text(text)

css = style.read_text()
if '.download-track-list' not in css:
    css += r'''

.download-track-list{max-height:none}.download-track-row .meta{max-width:720px}.detail-section.compact{background:rgb(255 253 249 / .45)}
@media(max-width:720px){.download-track-row .badges{justify-content:flex-start}}
'''
    style.write_text(css)
print('download album tracks frontend patched')
