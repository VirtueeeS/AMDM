from pathlib import Path

app = Path('/opt/amd-dashboard/static/app.js')
style = Path('/opt/amd-dashboard/static/style.css')
js = app.read_text()

helper = r'''
function albumCoverImg(src, fallback='♪') {
  return `<div class="album-cover">${src ? `<img src="${esc(src)}" alt="" loading="lazy" onerror="this.remove();this.parentElement.classList.add('missing')" />` : ''}<span>${esc(fallback)}</span></div>`;
}
function downloadCoverUrl(a) {
  return a?.has_cover && a?.path_hint ? `/api/download-cover?path=${encodeURIComponent(a.path_hint)}` : '';
}
function navCoverUrl(a) {
  return a?.cover_art ? `/api/futureecho/cover?id=${encodeURIComponent(a.cover_art)}&size=320` : '';
}

'''
if 'function albumCoverImg(' not in js:
    marker = 'function downloadAlbumItem(a) {\n'
    if marker not in js:
        raise SystemExit('downloadAlbumItem marker not found')
    js = js.replace(marker, helper + marker, 1)

old_download = """function downloadAlbumItem(a) {
  return `<button class="album nav-album download-album-card nav-click" type="button" data-download-artist="${esc(a.artist || '未知艺人')}" data-download-album="${esc(a.album || '未知专辑')}"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start">${sourceBadge(a)}<span class="badge">${esc((a.tracks || 0) + ' 首')}</span>${a.storefront ? `<span class="badge">${esc(a.storefront)}</span>` : ''}</div><div class="meta">更新：${fmtTime(a.updated_at || a.finished_at)}</div></button>`;
}
"""
new_download = """function downloadAlbumItem(a) {
  return `<button class="album album-with-cover nav-album download-album-card nav-click" type="button" data-download-artist="${esc(a.artist || '未知艺人')}" data-download-album="${esc(a.album || '未知专辑')}">${albumCoverImg(downloadCoverUrl(a), 'DL')}<div class="album-info"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start">${sourceBadge(a)}<span class="badge">${esc((a.tracks || 0) + ' 首')}</span>${a.storefront ? `<span class="badge">${esc(a.storefront)}</span>` : ''}</div><div class="meta">更新：${fmtTime(a.updated_at || a.finished_at)}</div></div></button>`;
}
"""
if old_download in js:
    js = js.replace(old_download, new_download, 1)
else:
    raise SystemExit('downloadAlbumItem block not found')

old_album = """function albumItem(a) {
  return `<div class="album"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start">${sourceBadge(a)}<span class="badge ok">${a.tracks || 0} 首</span>${a.storefront ? `<span class="badge">${esc(a.storefront)}</span>` : ''}${a.has_cover ? '<span class="badge ok">封面</span>' : ''}${a.has_lyrics_file ? '<span class="badge ok">歌词文件</span>' : ''}</div><div class="meta">更新：${fmtTime(a.updated_at || a.finished_at)}</div></div>`;
}

"""
new_album = """function albumItem(a) {
  return `<div class="album album-with-cover">${albumCoverImg(downloadCoverUrl(a), 'DL')}<div class="album-info"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start">${sourceBadge(a)}<span class="badge ok">${a.tracks || 0} 首</span>${a.storefront ? `<span class="badge">${esc(a.storefront)}</span>` : ''}${a.has_cover ? '<span class="badge ok">封面</span>' : ''}${a.has_lyrics_file ? '<span class="badge ok">歌词文件</span>' : ''}</div><div class="meta">更新：${fmtTime(a.updated_at || a.finished_at)}</div></div></div>`;
}

"""
if old_album in js:
    js = js.replace(old_album, new_album, 1)
else:
    raise SystemExit('albumItem block not found')

old_nav = """function navAlbumItem(a) {
  return `<button class="album nav-album nav-click" type="button" data-nav-album="${esc(a.id || '')}"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.name || a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start"><span class="badge ok">FutureEcho</span><span class="badge">${esc((a.song_count ?? 0) + ' 首')}</span>${a.year ? `<span class="badge">${esc(a.year)}</span>` : ''}${a.genre ? `<span class="badge">${esc(a.genre)}</span>` : ''}</div><div class="meta">入库：${fmtTime(a.created)}</div></button>`;
}
"""
new_nav = """function navAlbumItem(a) {
  return `<button class="album album-with-cover nav-album nav-click" type="button" data-nav-album="${esc(a.id || '')}">${albumCoverImg(navCoverUrl(a), 'FE')}<div class="album-info"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.name || a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start"><span class="badge ok">FutureEcho</span><span class="badge">${esc((a.song_count ?? 0) + ' 首')}</span>${a.year ? `<span class="badge">${esc(a.year)}</span>` : ''}${a.genre ? `<span class="badge">${esc(a.genre)}</span>` : ''}</div><div class="meta">入库：${fmtTime(a.created)}</div></div></button>`;
}
"""
if old_nav in js:
    js = js.replace(old_nav, new_nav, 1)
else:
    raise SystemExit('navAlbumItem block not found')

app.write_text(js)

css = style.read_text()
if '.album-cover' not in css:
    css += r'''

.album-with-cover{display:grid;grid-template-columns:82px minmax(0,1fr);gap:12px;align-items:center;min-height:112px}
.album-cover{position:relative;width:82px;height:82px;border-radius:16px;overflow:hidden;display:grid;place-items:center;flex:0 0 auto;background:linear-gradient(135deg,var(--pink),rgb(36 71 159 / .14));color:var(--blue);font-size:22px;font-weight:900;box-shadow:inset 0 0 0 1px rgb(36 71 159 / .08)}
.album-cover img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}.album-cover img+span{display:none}.album-cover.missing span{display:block}.album-info{min-width:0}.album-info .name{margin-top:3px}.album-info .badges{margin-top:8px}
@media(max-width:720px){.album-with-cover{grid-template-columns:64px minmax(0,1fr);gap:10px;min-height:86px}.album-cover{width:64px;height:64px;border-radius:13px;font-size:17px}}
'''
    style.write_text(css)
print('album covers patched')
