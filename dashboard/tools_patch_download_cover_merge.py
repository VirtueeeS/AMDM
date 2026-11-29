from pathlib import Path

path = Path('/opt/amd-dashboard/static/app.js')
text = path.read_text()
old = """  const seen = new Set();
  const merged = [...albumsFromDb, ...qobuzRecent].filter(a => {
    const key = `${downloadSourceOf(a)}|${a.source || a.source_type || ''}|${a.artist || ''}|${a.album || ''}`.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  return merged.length ? merged : (lib.albums || []);
}
"""
new = """  const fileAlbums = lib.albums || [];
  const fileMeta = new Map(fileAlbums.map(a => [`${a.artist || ''}|${a.album || ''}`.toLowerCase(), a]));
  const seen = new Set();
  const merged = [...albumsFromDb, ...qobuzRecent, ...fileAlbums].map(a => {
    const meta = fileMeta.get(`${a.artist || ''}|${a.album || ''}`.toLowerCase());
    return meta ? { ...meta, ...a, has_cover: a.has_cover || meta.has_cover, path_hint: a.path_hint || meta.path_hint, has_lyrics_file: a.has_lyrics_file || meta.has_lyrics_file } : a;
  }).filter(a => {
    const key = `${downloadSourceOf(a)}|${a.source || a.source_type || ''}|${a.artist || ''}|${a.album || ''}`.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  return merged;
}
"""
if old not in text:
    raise SystemExit('downloadAlbumsData merge block not found')
path.write_text(text.replace(old, new, 1))
print('download album file metadata merged')
