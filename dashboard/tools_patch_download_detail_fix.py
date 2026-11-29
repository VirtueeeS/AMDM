from pathlib import Path
import re

path = Path('/opt/amd-dashboard/static/app.js')
text = path.read_text()
old_merge = """  const seen = new Set();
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
new_merge = """  const raw = [...albumsFromDb, ...qobuzRecent];
  const seen = new Set();
  const merged = raw.map(a => {
    const meta = fileMeta.get(`${a.artist || ''}|${a.album || ''}`.toLowerCase());
    return meta ? { ...a, has_cover: a.has_cover || meta.has_cover, path_hint: a.path_hint || meta.path_hint, has_lyrics_file: a.has_lyrics_file || meta.has_lyrics_file, file_updated_at: meta.updated_at } : a;
  }).filter(a => {
    const key = `${downloadSourceOf(a)}|${a.source || a.source_type || ''}|${a.artist || ''}|${a.album || ''}`.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  if (merged.length) return merged;
  return fileAlbums.map(a => ({ ...a, source: '文件库', source_type: 'library_scan' }));
}
"""
if old_merge not in text:
    raise SystemExit('old merge block not found')
text = text.replace(old_merge, new_merge, 1)

old_detail = """    detail.innerHTML = `${navCrumbs(a.album || '专辑详情', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '))}${albumDetailHero(downloadCoverUrl(a), 'DL', 'Downloaded Album', a.album || '未知专辑', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '), sources, metrics)}<section class=\"detail-section\"><div class=\"detail-section-head\"><h3>下载记录</h3><p>同一专辑可能同时来自 Apple Music、Qobuz 或文件库扫描。</p></div><div class=\"detail-info-list\">${rows.length ? rows.map(downloadAlbumRow).join('') : '<div class=\"empty\">暂无可展示的下载记录。</div>'}</div></section>`;
"""
new_detail = """    detail.innerHTML = `${navCrumbs(a.album || '专辑详情', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '))}${albumDetailHero(downloadCoverUrl(a), 'DL', 'Downloaded Album', a.album || '未知专辑', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '), sources, metrics)}<section class=\"detail-section\"><div class=\"detail-section-head\"><h3>下载来源</h3><p>按真实下载任务去重展示；文件库扫描只用于补充封面和路径。</p></div><div class=\"detail-info-list\">${rows.length ? rows.map(downloadAlbumRow).join('') : '<div class=\"empty\">暂无可展示的下载记录。</div>'}</div></section>`;
"""
if old_detail not in text:
    raise SystemExit('detail copy block not found')
text = text.replace(old_detail, new_detail, 1)

index = Path('/opt/amd-dashboard/static/index.html')
html = index.read_text()
html = re.sub(r'/app\.js\?v=\d+', '/app.js?v=2026050405', html)
index.write_text(html)
path.write_text(text)
print('download detail duplicate records fixed')
