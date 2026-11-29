from pathlib import Path

app = Path('/opt/amd-dashboard/static/app.js')
style = Path('/opt/amd-dashboard/static/style.css')
js = app.read_text()
old = """    detail.innerHTML = `${navCrumbs(title, [album.artist, album.quality, album.exists ? `已存在：${album.existsSource}` : '可下载'].filter(Boolean).join(' · '))}<div class="detail-hero discover-detail-hero"><div><p class="eyebrow">Album Detail</p><h2>${esc(album.title || '未知专辑')}</h2><p>${esc([album.artist, album.releaseDate, album.quality].filter(Boolean).join(' · ') || '正在读取详情')}</p></div></div><div class="song-list discover-song-list">${loading ? '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在读取专辑详情…</div>' : (songs.length ? songs.map(discoverSongRow).join('') : '<div class="empty">暂无曲目详情。</div>')}</div>`;
"""
new = """    const detailDownloadButton = loading
      ? '<button class="search-btn detail-download-btn" type="button" disabled>读取中</button>'
      : `<button class="search-btn detail-download-btn" type="button" data-discover-download-source="${esc(album.source || '')}" data-discover-url="${esc(album.url || '')}" data-discover-title="${esc(album.title || '')}" data-discover-artist="${esc(album.artist || '')}" ${album.exists ? 'disabled' : ''}>${album.exists ? '资料库已存在' : `下载 ${album.source === 'qobuz' ? 'Qobuz' : 'AM'}`}</button>`;
    const detailStateBadge = album.exists
      ? `<span class="badge fail">已存在：${esc(album.existsSource || '资料库')}</span>`
      : '<span class="badge ok">可下载</span>';
    detail.innerHTML = `${navCrumbs(title, [album.artist, album.quality, album.exists ? `已存在：${album.existsSource}` : '可下载'].filter(Boolean).join(' · '))}<div class="detail-hero discover-detail-hero"><div><p class="eyebrow">Album Detail</p><h2>${esc(album.title || '未知专辑')}</h2><p>${esc([album.artist, album.releaseDate, album.quality].filter(Boolean).join(' · ') || '正在读取详情')}</p></div><div class="detail-actions"><div class="badges">${detailStateBadge}</div>${detailDownloadButton}</div></div><div class="song-list discover-song-list">${loading ? '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在读取专辑详情…</div>' : (songs.length ? songs.map(discoverSongRow).join('') : '<div class="empty">暂无曲目详情。</div>')}</div>`;
"""
if old not in js:
    raise SystemExit('discover detail template anchor not found')
js = js.replace(old, new, 1)
app.write_text(js)

css = style.read_text()
if '.detail-actions' not in css:
    css += r'''

.detail-actions{display:flex;flex-direction:column;align-items:flex-end;gap:10px;min-width:180px}.detail-download-btn{min-width:150px}.detail-actions .badges{justify-content:flex-end}
@media(max-width:720px){.discover-detail-hero{align-items:stretch;flex-direction:column}.detail-actions{align-items:flex-start;min-width:0}.detail-download-btn{width:100%}.detail-actions .badges{justify-content:flex-start}}
'''
style.write_text(css)
print('discover detail download button patched')
