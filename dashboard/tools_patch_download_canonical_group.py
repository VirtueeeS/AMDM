from pathlib import Path
import re

app = Path('/opt/amd-dashboard/static/app.js')
index = Path('/opt/amd-dashboard/static/index.html')
text = app.read_text()
start = text.find('function downloadAlbumsData() {')
if start < 0:
    raise SystemExit('downloadAlbumsData not found')
end_candidates = [p for p in [text.find('\nfunction ', start + 1), text.find('\nasync function ', start + 1)] if p > start]
end = min(end_candidates) if end_candidates else len(text)
new_func = r'''function downloadAlbumsData() {
  const lib = DATA?.business?.library || {}, tasks = DATA?.business?.tasks || {};
  const albumsFromDb = tasks.albums_from_db || [];
  const qobuzRecent = (tasks.recent || [])
    .filter(t => taskGroupSource(t) === 'qobuz' && ['uploaded','done','completed','success'].includes(`${t.status || ''}`.toLowerCase()))
    .map(t => {
      const display = qobuzAlbumDisplay(t);
      return {
        artist: display.artist,
        album: display.album,
        source: t.source || 'Qobuz',
        source_type: t.source_type || 'qobuz_album',
        storefront: t.storefront || 'QOBUZ',
        tracks: t.tracks || t.group_total || 1,
        updated_at: t.updated_at,
        finished_at: t.finished_at,
        has_cover: t.has_cover,
        has_lyrics_file: t.has_lyrics_file,
      };
    });
  const fileAlbums = lib.albums || [];
  const exactMeta = new Map(fileAlbums.map(a => [`${a.artist || ''}|${a.album || ''}`.toLowerCase(), a]));
  const albumMeta = new Map();
  fileAlbums.forEach(a => {
    const key = `${a.album || ''}`.toLowerCase();
    if (!key) return;
    albumMeta.set(key, albumMeta.has(key) ? null : a);
  });
  const fileMetaFor = a => exactMeta.get(`${a.artist || ''}|${a.album || ''}`.toLowerCase()) || albumMeta.get(`${a.album || ''}`.toLowerCase()) || null;
  const grouped = new Map();
  [...albumsFromDb, ...qobuzRecent].forEach(raw => {
    const meta = fileMetaFor(raw);
    const item = meta ? {
      ...raw,
      artist: meta.artist || raw.artist,
      album: meta.album || raw.album,
      tracks: meta.tracks || raw.tracks,
      has_cover: raw.has_cover || meta.has_cover,
      path_hint: raw.path_hint || meta.path_hint,
      has_lyrics_file: raw.has_lyrics_file || meta.has_lyrics_file,
      file_updated_at: meta.updated_at,
    } : raw;
    const key = `${downloadSourceOf(item)}|${item.artist || ''}|${item.album || ''}|${item.storefront || ''}`.toLowerCase();
    const prev = grouped.get(key);
    if (!prev) {
      grouped.set(key, item);
      return;
    }
    grouped.set(key, {
      ...prev,
      ...item,
      source_type: [prev.source_type, item.source_type].includes('album') ? 'album' : (prev.source_type || item.source_type),
      tracks: Math.max(Number(prev.tracks || 0), Number(item.tracks || 0)),
      updated_at: Math.max(Number(prev.updated_at || 0), Number(item.updated_at || 0), Number(prev.file_updated_at || 0), Number(item.file_updated_at || 0)),
      finished_at: Math.max(Number(prev.finished_at || 0), Number(item.finished_at || 0)),
      has_cover: prev.has_cover || item.has_cover,
      path_hint: prev.path_hint || item.path_hint,
      has_lyrics_file: prev.has_lyrics_file || item.has_lyrics_file,
    });
  });
  const merged = Array.from(grouped.values());
  if (merged.length) return merged;
  return fileAlbums.map(a => ({ ...a, source: '文件库', source_type: 'library_scan' }));
}
'''
text = text[:start] + new_func + text[end:]
app.write_text(text)
html = index.read_text()
html = re.sub(r'/app\.js\?v=\d+', '/app.js?v=2026050408', html)
index.write_text(html)
print('download library canonical grouping patched')
