from pathlib import Path

app = Path('/opt/amd-dashboard/static/app.js')
style = Path('/opt/amd-dashboard/static/style.css')
index = Path('/opt/amd-dashboard/static/index.html')
js = app.read_text()

def replace_function(text, name, body):
    starts = [p for p in [text.find(f'function {name}('), text.find(f'async function {name}(')] if p >= 0]
    if not starts:
        raise SystemExit(f'{name} not found')
    start = min(starts)
    candidates = [p for p in [text.find('\nfunction ', start + 1), text.find('\nasync function ', start + 1)] if p > start]
    end = min(candidates) if candidates else len(text)
    return text[:start] + body + text[end:]

helpers = r'''
function detailMetric(label, value) {
  if (value == null || value === '') return '';
  return `<div class="detail-metric"><span>${esc(label)}</span><b>${esc(value)}</b></div>`;
}
function albumDetailHero(coverSrc, fallback, eyebrow, title, subtitle, badges='', metrics='') {
  return `<div class="detail-hero album-detail-hero">${albumCoverImg(coverSrc, fallback)}<div class="detail-main"><p class="eyebrow">${esc(eyebrow)}</p><h2>${esc(title || '未知专辑')}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}${badges ? `<div class="badges detail-hero-badges">${badges}</div>` : ''}${metrics ? `<div class="detail-metrics">${metrics}</div>` : ''}</div></div>`;
}
function downloadAlbumRow(row) {
  return `<div class="detail-info-row"><div><b>${esc(downloadSourceName(downloadSourceOf(row)))}</b><span>${esc([row.source_type, row.storefront, row.path_hint].filter(Boolean).join(' · ') || '下载记录')}</span></div><div class="badges"><span class="badge">${esc((row.tracks || 0) + ' 首')}</span>${row.has_cover ? '<span class="badge ok">封面</span>' : ''}${row.has_lyrics_file ? '<span class="badge ok">歌词文件</span>' : ''}<span class="badge">${esc(fmtTime(row.updated_at || row.finished_at))}</span></div></div>`;
}

'''
if 'function albumDetailHero(' not in js:
    marker = 'function renderDownloadDetail(albums) {\n'
    if marker not in js:
        raise SystemExit('renderDownloadDetail marker not found')
    js = js.replace(marker, helpers + marker, 1)

render_download_detail = r'''function renderDownloadDetail(albums) {
  const detail = $('#downloadDetail');
  const grid = $('#downloadGrid');
  if (!detail || !grid) return false;
  if (downloadView === 'artist' && downloadArtist) {
    const artistAlbums = albums.filter(a => (a.artist || '未知艺人') === downloadArtist).sort((a,b) => (b.updated_at || b.finished_at || 0) - (a.updated_at || a.finished_at || 0));
    detail.classList.remove('hidden');
    detail.innerHTML = `${navCrumbs(downloadArtist, `${artistAlbums.length} 张下载专辑`)}<div class="album-grid">${artistAlbums.length ? artistAlbums.map(downloadAlbumItem).join('') : '<div class="empty">这个艺人暂无下载记录。</div>'}</div>`;
    grid.innerHTML = '';
    bindDownloadClicks();
    return true;
  }
  if (downloadView === 'album' && downloadArtist && downloadAlbum) {
    const rows = albums.filter(a => (a.artist || '未知艺人') === downloadArtist && (a.album || '未知专辑') === downloadAlbum)
      .sort((a,b) => (b.updated_at || b.finished_at || 0) - (a.updated_at || a.finished_at || 0));
    const a = rows.find(item => item.has_cover && item.path_hint) || rows[0] || { artist: downloadArtist, album: downloadAlbum };
    const sources = Array.from(new Set(rows.map(downloadSourceOf))).map(src => sourceBadge({source_type: src, source: src})).join('');
    const metrics = [
      detailMetric('曲目', `${Math.max(...rows.map(row => Number(row.tracks || 0)), 0)} 首`),
      detailMetric('来源', rows.length ? `${rows.length} 条记录` : '1 条记录'),
      detailMetric('更新', fmtTime(a.updated_at || a.finished_at)),
      detailMetric('路径', a.path_hint || '未提供'),
    ].join('');
    detail.classList.remove('hidden');
    detail.innerHTML = `${navCrumbs(a.album || '专辑详情', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '))}${albumDetailHero(downloadCoverUrl(a), 'DL', 'Downloaded Album', a.album || '未知专辑', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '), sources, metrics)}<section class="detail-section"><div class="detail-section-head"><h3>下载记录</h3><p>同一专辑可能同时来自 Apple Music、Qobuz 或文件库扫描。</p></div><div class="detail-info-list">${rows.length ? rows.map(downloadAlbumRow).join('') : '<div class="empty">暂无可展示的下载记录。</div>'}</div></section>`;
    grid.innerHTML = '';
    bindDownloadClicks();
    return true;
  }
  detail.classList.add('hidden');
  detail.innerHTML = '';
  return false;
}
'''
js = replace_function(js, 'renderDownloadDetail', render_download_detail)

render_nav_detail = r'''function renderNavDetail() {
  const detail = $('#navDetail');
  if (!detail) return;
  if (navView === 'artist' && navDetail?.artist) {
    const a = navDetail.artist, albums = navDetail.albums || [];
    detail.innerHTML = `${navCrumbs(a.name || '艺人详情', `${albums.length} 张专辑`)}<div class="album-grid">${albums.length ? albums.map(navAlbumItem).join('') : '<div class="empty">这个艺人没有可展示专辑。</div>'}</div>`;
    detail.classList.remove('hidden');
  } else if (navView === 'album' && navDetail?.album) {
    const a = navDetail.album, songs = navDetail.songs || [];
    const metrics = [
      detailMetric('曲目', `${songs.length || a.song_count || 0} 首`),
      detailMetric('时长', fmtDuration(a.duration)),
      detailMetric('年份', a.year),
      detailMetric('入库', fmtTime(a.created)),
    ].join('');
    const badges = `<span class="badge ok">FutureEcho</span>${a.genre ? `<span class="badge">${esc(a.genre)}</span>` : ''}${a.year ? `<span class="badge">${esc(a.year)}</span>` : ''}`;
    detail.innerHTML = `${navCrumbs(a.name || '专辑详情', [a.artist, a.year, `${songs.length} 首`].filter(Boolean).join(' · '))}${albumDetailHero(navCoverUrl(a), 'FE', 'FutureEcho Album', a.name || '未知专辑', [a.artist, a.genre, a.year].filter(Boolean).join(' · ') || '未知信息', badges, metrics)}<section class="detail-section"><div class="detail-section-head"><h3>曲目列表</h3><p>来自播放库的专辑曲目与元数据。</p></div><div class="song-list">${songs.length ? songs.map(navSongItem).join('') : '<div class="empty">这个专辑没有可展示歌曲。</div>'}</div></section>`;
    detail.classList.remove('hidden');
  } else {
    detail.classList.add('hidden');
    detail.innerHTML = '';
  }
  bindNavClicks();
}
'''
js = replace_function(js, 'renderNavDetail', render_nav_detail)
app.write_text(js)

css = style.read_text()
if '.album-detail-hero' not in css:
    css += r'''

.album-detail-hero{display:grid;grid-template-columns:168px minmax(0,1fr);gap:22px;align-items:stretch;padding:20px;background:linear-gradient(135deg,rgb(255 253 249 / .88),rgb(36 71 159 / .075))}
.album-detail-hero .album-cover{width:168px;height:168px;border-radius:24px;font-size:34px;box-shadow:0 18px 42px rgb(36 71 159 / .14),inset 0 0 0 1px rgb(36 71 159 / .08)}
.detail-main{min-width:0;display:flex;flex-direction:column;justify-content:center}.detail-main h2{margin:0;font-size:28px;line-height:1.12;letter-spacing:-.04em}.detail-main p:not(.eyebrow){margin:8px 0 0;color:var(--muted)}.detail-hero-badges{justify-content:flex-start;margin-top:14px}.detail-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:16px}.detail-metric{min-width:0;padding:11px 12px;border-radius:15px;background:rgb(255 253 249 / .72);border:1px solid rgb(36 71 159 / .08)}.detail-metric span{display:block;color:var(--muted);font-size:11px;font-weight:800}.detail-metric b{display:block;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--text)}
.detail-section{margin-top:14px;padding:16px;border:1px solid var(--line);border-radius:22px;background:rgb(255 253 249 / .62)}.detail-section-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;margin-bottom:12px}.detail-section-head h3{margin:0;font-size:17px;letter-spacing:-.02em}.detail-section-head p{margin:3px 0 0;color:var(--muted);font-size:12px}.detail-info-list{display:grid;gap:9px}.detail-info-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:12px;align-items:center;padding:12px 13px;border-radius:16px;background:rgb(255 253 249 / .78);border:1px solid var(--line)}.detail-info-row b{display:block}.detail-info-row span{display:block;margin-top:3px;color:var(--muted);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media(max-width:900px){.album-detail-hero{grid-template-columns:124px minmax(0,1fr);gap:16px}.album-detail-hero .album-cover{width:124px;height:124px;border-radius:20px}.detail-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:720px){.album-detail-hero{grid-template-columns:1fr;padding:14px}.album-detail-hero .album-cover{width:112px;height:112px;border-radius:18px}.detail-main h2{font-size:22px}.detail-info-row{grid-template-columns:1fr}.detail-section-head{display:block}.detail-metrics{grid-template-columns:1fr}}
'''
    style.write_text(css)

html = index.read_text()
import re
html = re.sub(r'/app\.js\?v=\d+', '/app.js?v=2026050404', html)
index.write_text(html)
print('album detail layout patched')
