from pathlib import Path
import re

path = Path('/opt/amd-dashboard/static/app.js')
text = path.read_text()

if "let downloadSource = null;" not in text:
    text = text.replace("let downloadAlbum = null;\n", "let downloadAlbum = null;\nlet downloadSource = null;\n", 1)

old_card = """function downloadAlbumItem(a) {
  return `<button class="album album-with-cover nav-album download-album-card nav-click" type="button" data-download-artist="${esc(a.artist || '未知艺人')}" data-download-album="${esc(a.album || '未知专辑')}">${albumCoverImg(downloadCoverUrl(a), 'DL')}<div class="album-info"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start">${sourceBadge(a)}<span class="badge">${esc((a.tracks || 0) + ' 首')}</span>${a.storefront ? `<span class="badge">${esc(a.storefront)}</span>` : ''}</div><div class="meta">更新：${fmtTime(a.updated_at || a.finished_at)}</div></div></button>`;
}
"""
new_card = """function downloadAlbumItem(a) {
  return `<button class="album album-with-cover nav-album download-album-card nav-click" type="button" data-download-artist="${esc(a.artist || '未知艺人')}" data-download-album="${esc(a.album || '未知专辑')}" data-download-source="${esc(downloadSourceOf(a))}">${albumCoverImg(downloadCoverUrl(a), 'DL')}<div class="album-info"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start">${sourceBadge(a)}<span class="badge">${esc((a.tracks || 0) + ' 首')}</span>${a.storefront ? `<span class="badge">${esc(a.storefront)}</span>` : ''}</div><div class="meta">更新：${fmtTime(a.updated_at || a.finished_at)}</div></div></button>`;
}
"""
if old_card not in text:
    raise SystemExit('downloadAlbumItem block not found')
text = text.replace(old_card, new_card, 1)

old_filter = """    const rows = albums.filter(a => (a.artist || '未知艺人') === downloadArtist && (a.album || '未知专辑') === downloadAlbum)
      .sort((a,b) => (b.updated_at || b.finished_at || 0) - (a.updated_at || a.finished_at || 0));
"""
new_filter = """    const rows = albums.filter(a => (a.artist || '未知艺人') === downloadArtist && (a.album || '未知专辑') === downloadAlbum && (!downloadSource || downloadSourceOf(a) === downloadSource))
      .sort((a,b) => (b.updated_at || b.finished_at || 0) - (a.updated_at || a.finished_at || 0));
"""
if old_filter not in text:
    raise SystemExit('download album rows filter not found')
text = text.replace(old_filter, new_filter, 1)

old_bind = """  $$('[data-download-artist]').forEach(el => el.onclick = () => {
    downloadArtist = el.dataset.downloadArtist;
    downloadAlbum = el.dataset.downloadAlbum || null;
    downloadView = downloadAlbum ? 'album' : 'artist';
    renderAlbums();
  });
"""
new_bind = """  $$('[data-download-artist]').forEach(el => el.onclick = () => {
    downloadArtist = el.dataset.downloadArtist;
    downloadAlbum = el.dataset.downloadAlbum || null;
    downloadSource = el.dataset.downloadSource || null;
    downloadView = downloadAlbum ? 'album' : 'artist';
    renderAlbums();
  });
"""
if old_bind not in text:
    raise SystemExit('bind download click block not found')
text = text.replace(old_bind, new_bind, 1)

old_back = """    if (downloadView === 'album') { downloadView = 'artist'; downloadAlbum = null; }
    else { downloadView = 'artists'; downloadArtist = null; downloadAlbum = null; }
"""
new_back = """    if (downloadView === 'album') { downloadView = 'artist'; downloadAlbum = null; downloadSource = null; }
    else { downloadView = 'artists'; downloadArtist = null; downloadAlbum = null; downloadSource = null; }
"""
if old_back not in text:
    raise SystemExit('download back block not found')
text = text.replace(old_back, new_back, 1)

index = Path('/opt/amd-dashboard/static/index.html')
html = index.read_text()
html = re.sub(r'/app\.js\?v=\d+', '/app.js?v=2026050406', html)
index.write_text(html)
path.write_text(text)
print('download album detail source scoped')
