from pathlib import Path

app = Path('/opt/amd-dashboard/static/app.js')
style = Path('/opt/amd-dashboard/static/style.css')
js = app.read_text()
old = """  const albums = [...(DISCOVER?.appleMusic || []), ...(DISCOVER?.qobuz || [])];
  grid.innerHTML = albums.length ? albums.map(discoverAlbumCard).join('') : '';
"""
new = """  const amAlbums = DISCOVER?.appleMusic || [];
  const qobuzAlbums = DISCOVER?.qobuz || [];
  const showSections = DISCOVER && DISCOVER.ok !== false;
  grid.innerHTML = showSections ? [
    discoverSourceSection('Apple Music', 'AM 原始专辑结果', 'apple_music', amAlbums),
    discoverSourceSection('Qobuz', '最高质量专辑版本', 'qobuz', qobuzAlbums),
  ].join('') : '';
"""
if old not in js:
    raise SystemExit('renderDiscover albums anchor not found')
js = js.replace(old, new, 1)
anchor = """function discoverAlbumCard(album) {
"""
insert = """function discoverSourceSection(title, subtitle, source, albums) {
  const emptyText = source === 'qobuz'
    ? 'Qobuz 没有找到匹配专辑，或没有可显示的最高质量版本。'
    : 'Apple Music 没有找到匹配专辑。';
  return `<section class=\"discover-source-section ${source}\"><div class=\"discover-source-head\"><div><h3>${esc(title)}</h3><p>${esc(subtitle)}</p></div><span class=\"badge ${source === 'qobuz' ? 'qobuz' : 'am'}\">${albums.length ? `${albums.length} 项` : '无结果'}</span></div><div class=\"discover-source-list\">${albums.length ? albums.map(discoverAlbumCard).join('') : `<div class=\"empty discover-empty\">${esc(emptyText)}</div>`}</div></section>`;
}

"""
if insert.strip() not in js:
    js = js.replace(anchor, insert + anchor, 1)
app.write_text(js)

css = style.read_text()
if '.discover-source-section' not in css:
    css += r'''

.discover-source-section{display:grid;gap:12px;align-content:start;border:1px solid var(--line);border-radius:24px;background:rgb(255 253 249 / .58);padding:14px}
.discover-source-head{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;padding:2px 2px 0}.discover-source-head h3{margin:0;font-size:18px;letter-spacing:-.02em}.discover-source-head p{margin:4px 0 0;color:var(--muted);font-size:12px}.discover-source-list{display:grid;gap:12px}.discover-source-list .discover-card{grid-template-columns:108px minmax(0,1fr);box-shadow:none}.discover-source-list .discover-card .cover{width:108px;height:108px}.discover-empty{min-height:132px;display:grid;place-items:center;text-align:center}
@media(max-width:980px){.discover-source-section{padding:12px}.discover-source-list .discover-card{grid-template-columns:92px minmax(0,1fr)}.discover-source-list .discover-card .cover{width:92px;height:92px}}
@media(max-width:720px){.discover-source-head{align-items:flex-start}.discover-empty{min-height:96px}}
'''
style.write_text(css)
print('discover dual source sections patched')
