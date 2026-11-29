from pathlib import Path
import re

index = Path('/opt/amd-dashboard/static/index.html')
app = Path('/opt/amd-dashboard/static/app.js')
style = Path('/opt/amd-dashboard/static/style.css')
html = index.read_text()

if 'id="login"' not in html:
    login = r'''
      <section id="login" class="page hidden">
        <div class="login-shell">
          <div class="login-copy">
            <p class="eyebrow">Private Console</p>
            <h2>使用 Bot 创建的 Web 账号登录</h2>
            <p>Web 不开放注册。请先在 Telegram bot 中执行 <b>/web_register 用户名 密码</b>，再回到这里登录。</p>
            <div class="login-rules"><span>TG 权限绑定</span><span>HttpOnly Session</span><span>可由 Bot 改密</span></div>
          </div>
          <form id="loginForm" class="login-card">
            <h3>登录 Dashboard</h3>
            <label>用户名<input id="loginUsername" autocomplete="username" /></label>
            <label>密码<input id="loginPassword" type="password" autocomplete="current-password" /></label>
            <button id="loginBtn" class="search-btn" type="submit">登录</button>
            <div id="loginError" class="alert hidden"></div>
          </form>
        </div>
      </section>
'''
    html = html.replace('      <section id="overview" class="page">', login + '\n      <section id="overview" class="page">', 1)
if 'id="logoutBtn"' not in html:
    html = html.replace('<a class="monitor-link" href="/monitor/" target="_blank" rel="noreferrer">Beszel 监控</a>', '<button id="logoutBtn" class="monitor-link logout-link" type="button">退出登录</button>\n      <a class="monitor-link" href="/monitor/" target="_blank" rel="noreferrer">Beszel 监控</a>', 1)
html = re.sub(r'/app\.js\?v=\d+', '/app.js?v=2026050409', html)
index.write_text(html)

js = app.read_text()
if 'let AUTH_USER' not in js:
    js = js.replace('let DATA = null;\n', 'let AUTH_USER = null;\nlet DATA = null;\n', 1)

if 'async function loadAuthUser(' not in js:
    auth_js = r'''
async function loadAuthUser() {
  try {
    const data = await fetchJsonWithTimeout('/api/me', 5000);
    AUTH_USER = data.ok ? data.user : null;
  } catch (e) {
    AUTH_USER = null;
  }
  return AUTH_USER;
}
async function submitLogin(e) {
  e?.preventDefault();
  const username = ($('#loginUsername')?.value || '').trim();
  const password = $('#loginPassword')?.value || '';
  const box = $('#loginError');
  if (box) box.classList.add('hidden');
  if (!username || !password) {
    if (box) { box.textContent = '请输入用户名和密码。'; box.classList.remove('hidden'); }
    return;
  }
  if ($('#loginBtn')) $('#loginBtn').textContent = '登录中…';
  try {
    const result = await fetchJsonWithTimeout('/api/login', 20000, { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({username,password}) });
    if (!result.ok) throw new Error(result.error || '登录失败');
    AUTH_USER = result.user;
    location.hash = '#overview';
    await loadStatus(true);
    await loadAccountHealth(true);
    await loadFutureEcho(false);
    route();
  } catch (err) {
    if (box) { box.textContent = err.message || '登录失败'; box.classList.remove('hidden'); }
  } finally {
    if ($('#loginBtn')) $('#loginBtn').textContent = '登录';
  }
}
async function logout() {
  try { await fetchJsonWithTimeout('/api/logout', 5000, { method:'POST' }); } catch(e) {}
  AUTH_USER = null;
  DATA = null; NAVI = null; ACCOUNT_HEALTH = null;
  location.hash = '#login';
  route();
}

'''
    js = js.replace('const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));\n', auth_js + 'const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));\n', 1)

old_route = r'''function route() {
  const hash = location.hash === '#admin' ? '#servers' : (location.hash || '#overview');
  $$('.page').forEach(p => p.classList.add('hidden'));
  const el = $(hash);
  if (el) el.classList.remove('hidden');
  if (hash === '#futureecho' && !NAVI) loadFutureEcho(false);
  if (hash === '#discover') renderDiscover();
  $$('.nav').forEach(a => a.classList.toggle('active', a.getAttribute('href') === hash));
}
'''
new_route = r'''function route() {
  let hash = location.hash === '#admin' ? '#servers' : (location.hash || '#overview');
  if (!AUTH_USER && hash !== '#login') hash = '#login';
  if (AUTH_USER && hash === '#login') hash = '#overview';
  $$('.page').forEach(p => p.classList.add('hidden'));
  const el = $(hash);
  if (el) el.classList.remove('hidden');
  if (AUTH_USER && hash === '#futureecho' && !NAVI) loadFutureEcho(false);
  if (AUTH_USER && hash === '#discover') renderDiscover();
  $$('.nav').forEach(a => a.classList.toggle('active', a.getAttribute('href') === hash));
  document.body.classList.toggle('auth-login', !AUTH_USER);
}
'''
if old_route not in js:
    raise SystemExit('route block not found')
js = js.replace(old_route, new_route, 1)

js = js.replace("if ($('#refreshBtn')) $('#refreshBtn').onclick = async () => {", "if ($('#loginForm')) $('#loginForm').addEventListener('submit', submitLogin);\nif ($('#logoutBtn')) $('#logoutBtn').onclick = () => logout();\nif ($('#refreshBtn')) $('#refreshBtn').onclick = async () => {")

old_boot = """route();
scheduleNext(250);
loadStatus(false).then(() => {
  nextStatusAt = Date.now() + STATUS_REFRESH_MS;
}).finally(() => {
  scheduleNext(RESOURCE_TICK_MS);
  loadAccountHealth(false).then(() => { nextAccountHealthAt = Date.now() + ACCOUNT_HEALTH_REFRESH_MS; });
  loadFutureEcho(false);
});
"""
new_boot = """loadAuthUser().then(user => {
  route();
  if (!user) return;
  scheduleNext(250);
  loadStatus(false).then(() => {
    nextStatusAt = Date.now() + STATUS_REFRESH_MS;
  }).finally(() => {
    scheduleNext(RESOURCE_TICK_MS);
    loadAccountHealth(false).then(() => { nextAccountHealthAt = Date.now() + ACCOUNT_HEALTH_REFRESH_MS; });
    loadFutureEcho(false);
  });
});
"""
if old_boot not in js:
    raise SystemExit('boot block not found')
js = js.replace(old_boot, new_boot, 1)
app.write_text(js)

css = style.read_text()
if '.login-shell' not in css:
    css += r'''

.auth-login .rail{display:none}.auth-login .shell{grid-template-columns:1fr;max-width:1180px}.login-shell{min-height:calc(100vh - 170px);display:grid;grid-template-columns:minmax(0,1fr) 420px;gap:22px;align-items:center}.login-copy,.login-card{border:1px solid var(--line);background:var(--card);box-shadow:var(--shadow);border-radius:30px}.login-copy{padding:34px}.login-copy h2{margin:0;font-size:34px;line-height:1.12;letter-spacing:-.04em}.login-copy p{color:var(--muted);font-size:15px}.login-rules{display:flex;gap:8px;flex-wrap:wrap;margin-top:22px}.login-rules span{height:32px;display:inline-flex;align-items:center;padding:0 12px;border-radius:999px;background:rgb(36 71 159 / .08);color:var(--blue);font-weight:850}.login-card{padding:24px;display:grid;gap:14px}.login-card h3{margin:0 0 4px;font-size:22px}.login-card label{display:grid;gap:7px;color:var(--muted);font-weight:800}.login-card input{height:44px;border:1px solid var(--line);border-radius:15px;background:rgb(255 255 255 / .82);padding:0 13px;outline:none}.login-card input:focus{border-color:rgb(36 71 159 / .38);box-shadow:0 0 0 4px rgb(36 71 159 / .08)}.logout-link{border:0;cursor:pointer;width:100%}
@media(max-width:860px){.login-shell{grid-template-columns:1fr}.login-copy h2{font-size:28px}}
'''
    style.write_text(css)
print('dashboard login frontend patched')
