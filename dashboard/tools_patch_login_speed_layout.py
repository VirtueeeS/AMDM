from pathlib import Path
import re

app = Path('/opt/amd-dashboard/app.py')
index = Path('/opt/amd-dashboard/static/index.html')
js_path = Path('/opt/amd-dashboard/static/app.js')
style = Path('/opt/amd-dashboard/static/style.css')

text = app.read_text()
if "-o', 'ControlMaster=auto'" not in text:
    text = text.replace("'-o', 'ConnectTimeout=8', DOWNLOAD_TARGET, *args]", "'-o', 'ConnectTimeout=8', '-o', 'ControlMaster=auto', '-o', 'ControlPersist=120', '-o', f'ControlPath={BASE}/keys/ssh_mux_%r_%h_%p', DOWNLOAD_TARGET, *args]", 2)
app.write_text(text)

html = index.read_text()
html = html.replace('      <button id="logoutBtn" class="monitor-link logout-link" type="button">退出登录</button>\n      <a class="monitor-link" href="/monitor/" target="_blank" rel="noreferrer">Beszel 监控</a>', '      <button id="logoutBtn" class="monitor-link logout-link" type="button">退出登录</button>')
html = html.replace('<span class="status-pill live">实时更新</span>', '<span class="status-pill live">实时更新</span>\n          <a id="beszelBtn" class="status-pill beszel-pill hidden" href="/monitor/" target="_blank" rel="noreferrer">Beszel 监控</a>')
html = re.sub(r'/app\.js\?v=\d+', '/app.js?v=2026050410', html)
index.write_text(html)

js = js_path.read_text()
js = js.replace("  if ($('#loginBtn')) $('#loginBtn').textContent = '登录中…';", "  document.body.classList.add('login-loading');\n  if ($('#loginBtn')) { $('#loginBtn').classList.add('loading'); $('#loginBtn').innerHTML = '<span class=\"tiny-spinner login-spinner\"></span>正在验证账号'; $('#loginBtn').disabled = true; }")
js = js.replace("    if ($('#loginBtn')) $('#loginBtn').textContent = '登录';", "    document.body.classList.remove('login-loading');\n    if ($('#loginBtn')) { $('#loginBtn').classList.remove('loading'); $('#loginBtn').textContent = '登录'; $('#loginBtn').disabled = false; }")
old_route_tail = """  $$('.nav').forEach(a => a.classList.toggle('active', a.getAttribute('href') === hash));
  document.body.classList.toggle('auth-login', !AUTH_USER);
}
"""
new_route_tail = """  $$('.nav').forEach(a => a.classList.toggle('active', a.getAttribute('href') === hash));
  document.body.classList.toggle('auth-login', !AUTH_USER);
  $('#beszelBtn')?.classList.toggle('hidden', !AUTH_USER || AUTH_USER.role !== 'admin');
}
"""
if old_route_tail not in js:
    raise SystemExit('route tail not found')
js = js.replace(old_route_tail, new_route_tail, 1)
js_path.write_text(js)

css = style.read_text()
if '.login-card.busy' not in css:
    css += r'''

.login-loading .login-card{position:relative;overflow:hidden}.login-loading .login-card:after{content:"";position:absolute;inset:0;border-radius:30px;background:linear-gradient(110deg,transparent 0%,rgb(255 255 255 / .35) 35%,transparent 70%);transform:translateX(-100%);animation:loginSheen 1.15s ease-in-out infinite;pointer-events:none}.login-spinner{width:15px;height:15px;border-color:rgb(255 255 255 / .35);border-top-color:#fff}.login-card .search-btn{display:inline-flex;align-items:center;justify-content:center;gap:9px}.login-card .search-btn:disabled{opacity:.78;cursor:wait}.beszel-pill{background:rgb(36 71 159 / .08);border:1px solid rgb(36 71 159 / .10);color:var(--blue)}.rail .monitor-link.logout-link{margin-top:auto;background:rgb(194 65 75 / .08);color:var(--red);border:1px solid rgb(194 65 75 / .12)}@keyframes loginSheen{to{transform:translateX(100%)}}
'''
style.write_text(css)
print('login speed and layout patched')
