from pathlib import Path

app = Path('/opt/amd-dashboard/static/app.js')
js = app.read_text()
if "let discoverView = 'search';" not in js:
    js = js.replace("let discoverDetail = null;\n", "let discoverDetail = null;\nlet discoverView = 'search';\n")

old = """  const amAlbums = DISCOVER?.appleMusic || [];
  const qobuzAlbums = DISCOVER?.qobuz || [];
  const showSections = DISCOVER && DISCOVER.ok !== false;
  grid.innerHTML = showSections ? [
    discoverSourceSection('Apple Music', 'AM 原始专辑结果', 'apple_music', amAlbums),
    discoverSourceSection('Qobuz', '最高质量专辑版本', 'qobuz', qobuzAlbums),
  ].join('') : '';
  if (discoverDetail) {
    detail.classList.remove('hidden');
    const album = discoverDetail.album || {};
    const songs = discoverDetail.songs || [];
    detail.innerHTML = `${navCrumbs(`${album.source === 'qobuz' ? 'Qobuz' : 'Apple Music'}：${album.title || '专辑详情'}`, [album.artist, album.quality, album.exists ? `已存在：${album.existsSource}` : '可下载'].filter(Boolean).join(' · '))}<div class="detail-hero discover-detail-hero"><div><p class="eyebrow">Album Detail</p><h2>${esc(album.title || '未知专辑')}</h2><p>${esc([album.artist, album.releaseDate, album.quality].filter(Boolean).join(' · '))}</p></div></div><div class="song-list discover-song-list">${songs.length ? songs.map(discoverSongRow).join('') : '<div class="empty">暂无曲目详情。</div>'}</div>`;
  } else {
    detail.classList.add('hidden');
    detail.innerHTML = '';
  }
"""
new = """  const amAlbums = DISCOVER?.appleMusic || [];
  const qobuzAlbums = DISCOVER?.qobuz || [];
  const showSections = DISCOVER && DISCOVER.ok !== false && discoverView === 'search';
  grid.classList.toggle('hidden', discoverView !== 'search');
  grid.innerHTML = showSections ? [
    discoverSourceSection('Apple Music', 'AM 原始专辑结果', 'apple_music', amAlbums),
    discoverSourceSection('Qobuz', '最高质量专辑版本', 'qobuz', qobuzAlbums),
  ].join('') : '';
  if (discoverView === 'detail') {
    detail.classList.remove('hidden');
    const album = discoverDetail?.album || {};
    const songs = discoverDetail?.songs || [];
    const loading = album.title === '读取中';
    const title = `${album.source === 'qobuz' ? 'Qobuz' : 'Apple Music'}：${album.title || '专辑详情'}`;
    detail.innerHTML = `${navCrumbs(title, [album.artist, album.quality, album.exists ? `已存在：${album.existsSource}` : '可下载'].filter(Boolean).join(' · '))}<div class="detail-hero discover-detail-hero"><div><p class="eyebrow">Album Detail</p><h2>${esc(album.title || '未知专辑')}</h2><p>${esc([album.artist, album.releaseDate, album.quality].filter(Boolean).join(' · ') || '正在读取详情')}</p></div></div><div class="song-list discover-song-list">${loading ? '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在读取专辑详情…</div>' : (songs.length ? songs.map(discoverSongRow).join('') : '<div class="empty">暂无曲目详情。</div>')}</div>`;
  } else {
    detail.classList.add('hidden');
    detail.innerHTML = '';
  }
"""
if old not in js:
    raise SystemExit('renderDiscover detail block anchor not found')
js = js.replace(old, new, 1)

js = js.replace("    discoverDetail = null;\n", "    discoverDetail = null;\n    discoverView = 'search';\n", 1)
js = js.replace("  discoverDetail = { album:{ title:'读取中', source }, songs:[] };\n", "  discoverView = 'detail';\n  discoverDetail = { album:{ title:'读取中', source }, songs:[] };\n")
js = js.replace("  $$('#discoverDetail .nav-back').forEach(btn => btn.onclick = () => { discoverDetail = null; renderDiscover(); });\n", "  $$('#discoverDetail .nav-back').forEach(btn => btn.onclick = () => { discoverDetail = null; discoverView = 'search'; renderDiscover(); });\n")
app.write_text(js)
print('discover detail route view patched')
