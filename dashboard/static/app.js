let AUTH_USER = null;
let DATA = null;
let NAVI = null;
let ACCOUNT_HEALTH = null;
let MAINTENANCE = null;
let MUSIC_ACCOUNTS = null;
let DISCOVER = null;
let DISCOVER_ARTISTS = null;
let DISCOVER_TRACKS = null;
let discoverBusy = false;
let discoverDetail = null;
let discoverSongDetail = null;
let discoverArtistDetail = null;
let discoverView = 'search';
let discoverExact = false;
let discoverSource = 'apple_music';
let discoverLimits = {};
let discoverLoadingMore = null;
let discoverSuggestTimer = null;
let discoverSuggestData = null;
let discoverSuggestVisible = false;
let discoverSuggestIndex = -1;
let navBusy = false;
let navTab = 'artists';
let navView = 'search';
let navStack = [];
let navDetail = null;
let navSearching = false;
let navRequestSeq = 0;
let downloadView = 'artists';
let downloadArtist = null;
let downloadAlbum = null;
let downloadSource = null;
let downloadTrackCache = new Map();
let downloadTrackLoading = null;
let statusBusy = false;
let statusFailureCount = 0; // consecutive loadStatus failures, used for alert throttling
let liveBusy = false;
let fastTasksBusy = false;
let fastTasksWatchTimer = null;
let fastTasksWatchUntil = 0;
let lastFastTasksAt = 0;
let lastFastTasksSseAt = 0;
let accountHealthBusy = false;
let schedulerTimer = null;
let nextStatusAt = 0;
let nextAccountHealthAt = 0;
const RESOURCE_TICK_MS = 2000;
const STATUS_REFRESH_MS = 4000;
const FAST_TASKS_POLL_MS = 1500;
const FAST_TASKS_WATCH_MS = 45000;
const FAST_TASKS_TIMEOUT_MS = 4000;
const ACCOUNT_HEALTH_REFRESH_MS = 60000;
const STATUS_FETCH_TIMEOUT_MS = 12000; // increased timeout for normal polling
const LIVE_FETCH_TIMEOUT_MS = 3500;
const ACCOUNT_HEALTH_FETCH_TIMEOUT_MS = 6000;
const NAVI_FETCH_TIMEOUT_MS = 6500;
const DISCOVER_FETCH_TIMEOUT_MS = 45000;
const DISCOVER_PAGE_SIZE = 24;
const DISCOVER_APPLE_STOREFRONT = 'us';
const DISCOVER_APPLE_LANGUAGE = 'zh-Hans-CN';
const DISCOVER_SOURCES = [
  { key:'apple_music', label:'Apple Music', shortLabel:'AM', badgeClass:'am', albumField:'appleMusic' },
];
const DISCOVER_SOURCE_KEYS = DISCOVER_SOURCES.map(source => source.key);
let schedulerRunning = false;
let schedulerErrorCount = 0;
let authTransitionUntil = 0;
let statusStream = null;
let statusStreamReady = false;
let sseReconnectTimer = null;
let sseRetryCount = 0;
let tasksDisplayLimit = 40;
let lastTasksQuery = '';
let navDirtyTabs = { albums: true, songs: true, artists: true };
let lastCardsSig = '';
let lastHomeServersSig = '';
let lastHeaderSig = '';


async function loadAuthUser() {
  try {
    const data = await fetchJsonWithTimeout('/api/me', 5000);
    AUTH_USER = data.ok ? data.user : null;
    if (data.ok && data.maintenance) MAINTENANCE = data.maintenance;
  } catch (e) {
    AUTH_USER = null;
  }
  return AUTH_USER;
}
function isAuthTransition() {
  return Date.now() < authTransitionUntil;
}
async function handleRefreshUnauthorized() {
  if (isAuthTransition()) return true;
  const user = await loadAuthUser();
  if (user) return true;
  stopScheduler();
  closeStatusStream(true);
  DATA = null;
  NAVI = null;
  ACCOUNT_HEALTH = null;
  location.hash = '#login';
  route();
  return true;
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
  document.body.classList.add('login-loading');
  if ($('#loginBtn')) { $('#loginBtn').classList.add('loading'); $('#loginBtn').innerHTML = '<span class="tiny-spinner login-spinner"></span>正在验证账号'; $('#loginBtn').disabled = true; }
  try {
    const result = await fetchJsonWithTimeout('/api/login', 20000, { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({username,password}) });
    if (!result.ok) throw new Error(result.error || '登录失败');
    AUTH_USER = result.user;
    authTransitionUntil = Date.now() + 3000;
    stopScheduler();
    location.hash = '#overview';
    route();
    await Promise.allSettled([
      loadStatus(false),
      loadMaintenance(),
      loadAccountHealth(false),
    ]);
    route();
    nextStatusAt = Date.now() + STATUS_REFRESH_MS;
    nextAccountHealthAt = Date.now() + ACCOUNT_HEALTH_REFRESH_MS;
    if (!document.hidden) openStatusStream();
    if (!statusStreamReady && !document.hidden) scheduleNext(RESOURCE_TICK_MS);
  } catch (err) {
    if (box) { box.textContent = err.message || '登录失败'; box.classList.remove('hidden'); }
  } finally {
    document.body.classList.remove('login-loading');
    if ($('#loginBtn')) { $('#loginBtn').classList.remove('loading'); $('#loginBtn').textContent = '登录'; $('#loginBtn').disabled = false; }
  }
}
function closeStatusStream(clearReconnect=false) {
  if (clearReconnect && sseReconnectTimer) {
    clearTimeout(sseReconnectTimer);
    sseReconnectTimer = null;
  }
  if (statusStream) {
    try { statusStream.close(); } catch(e) {}
  }
  statusStream = null;
  statusStreamReady = false;
}
function scheduleStreamReconnect() {
  if (!AUTH_USER || document.hidden || sseReconnectTimer || statusStream) return;
  const delay = Math.min(30000, 2000 * (2 ** Math.min(sseRetryCount, 4)));
  sseRetryCount += 1;
  sseReconnectTimer = setTimeout(() => {
    sseReconnectTimer = null;
    if (AUTH_USER && !document.hidden && !statusStream) openStatusStream();
  }, delay);
}
function openStatusStream() {
  if (!AUTH_USER || statusStream || document.hidden) return;
  if (sseReconnectTimer) {
    clearTimeout(sseReconnectTimer);
    sseReconnectTimer = null;
  }
  try {
    statusStream = new EventSource('/api/stream');
    statusStream.addEventListener('status', e => {
      const next = JSON.parse(e.data || '{}');
      if (!next || next.ok === false) return;
      DATA = next;
      statusStreamReady = true;
      sseRetryCount = 0;
      renderStatusOnly();
    });
    statusStream.addEventListener('tasks', e => {
      try {
        const next = JSON.parse(e.data || '{}');
        if (!next || next.ok === false || !next.tasks) return;
        statusStreamReady = true;
        sseRetryCount = 0;
        lastFastTasksSseAt = Date.now();
        lastFastTasksAt = lastFastTasksSseAt;
        if (mergeTasksPayload(next)) renderTasksOnly();
      } catch (err) {}
    });
    statusStream.addEventListener('live', e => {
      const live = JSON.parse(e.data || '{}');
      if (!live || live.ok === false) return;
      mergeLive(live);
      statusStreamReady = true;
      sseRetryCount = 0;
      renderLiveOnly();
    });
    statusStream.addEventListener('account_health', e => {
      ACCOUNT_HEALTH = JSON.parse(e.data || '{}');
      statusStreamReady = true;
      sseRetryCount = 0;
      renderAccountHealth();
    });
    statusStream.onerror = () => {
      closeStatusStream(false);
      nextStatusAt = 0;
      if (!document.hidden) {
        scheduleNext(500);
        scheduleStreamReconnect();
      }
    };
  } catch(e) {
    closeStatusStream(false);
    scheduleStreamReconnect();
  }
}
async function logout() {
  stopScheduler();
  stopFastTasksWatch(true);
  closeStatusStream(true);
  try { await fetchJsonWithTimeout('/api/logout', 5000, { method:'POST' }); } catch(e) {}
  AUTH_USER = null;
  DATA = null; NAVI = null; ACCOUNT_HEALTH = null; MAINTENANCE = null;
  lastCardsSig = ''; lastHomeServersSig = ''; lastHeaderSig = '';
  location.hash = '#login';
  route();
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
const fmtBytes = n => { if (!n && n !== 0) return '未知'; const u = ['B','KB','MB','GB','TB']; let i = 0, v = Number(n) || 0; while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; } return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`; };
const fmtGb = n => n == null ? '未知' : `${Number(n).toFixed(Number(n) >= 10 ? 1 : 2)} GB`;
const fmtPct = n => n == null ? '?' : `${Number(n).toFixed(1)}%`;
const fmtRate = n => n == null ? '0 B/s' : `${fmtBytes(Number(n))}/s`;
const fmtTime = t => { if (!t) return '未知'; if (typeof t === 'string') return t.replace('T',' ').replace(/\.\d+Z$/,' UTC'); const d = new Date(t * 1000); return d.toLocaleString('zh-CN', { hour12:false }); };
const age = s => { if (s == null) return ''; if (s < 60) return `${s}s`; if (s < 3600) return `${Math.floor(s/60)}m`; return `${Math.floor(s/3600)}h ${Math.floor((s%3600)/60)}m`; };
const esc = s => (s ?? '').toString().replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
async function fetchJsonWithTimeout(url, timeoutMs, options={}) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const r = await fetch(url, { cache:'no-store', ...options, signal: controller.signal });
    if (!r.ok) {
      const err = new Error(`HTTP ${r.status}`);
      err.status = r.status;
      err.url = url;
      throw err;
    }
    return await r.json();
  } finally {
    window.clearTimeout(timer);
  }
}

let queueToastTimer = null;
function showQueueToast(message='已加入队列') {
  let toast = $('#queueToast');
  if (!toast) {
    toast = document.createElement('div');
    toast.id = 'queueToast';
    toast.className = 'queue-toast';
    document.body.appendChild(toast);
  }
  toast.textContent = message;
  toast.classList.remove('fade-out');
  toast.classList.add('show');
  window.clearTimeout(queueToastTimer);
  queueToastTimer = window.setTimeout(() => {
    toast.classList.add('fade-out');
    toast.classList.remove('show');
  }, 1000);
}

const TASK_TERMINAL_STATUSES = new Set(['uploaded','completed','done','success','failed','error','cached']);
const TASK_ACTIVE_STATUSES = new Set(['queued','pending','downloading','decrypting','waiting_upload','uploading','processing','mapping','metadata','running']);
function isTaskActive(t) {
  const status = (t?.status || '').toLowerCase();
  return status ? !TASK_TERMINAL_STATUSES.has(status) : false;
}
const TASK_SUCCESS_STATUSES = new Set(['uploaded','completed','done','success','cached']);
function isTaskFailed(t) {
  const status = (t?.status || '').toLowerCase();
  if (!status || TASK_SUCCESS_STATUSES.has(status)) return false;
  return status === 'failed' || status === 'error' || status.includes('fail') || status.includes('error');
}
function taskErrorText(t) {
  return t?.error && isTaskFailed(t) ? `失败原因：${t.error}` : '';
}
function taskGroupSource(t) {
  const hay = [t?.source, t?.source_type, t?.storefront, t?.task_id, t?.request_id, t?.source_url, t?.display_name]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
  if (hay.includes('qobuz')) return 'qobuz';
  if (hay.includes('文件库') || hay.includes('library_scan')) return 'library';
  return 'am';
}

function downloadAlbumSource(a) {
  const source = (a?.source || '').toLowerCase();
  const type = (a?.source_type || '').toLowerCase();
  if (source.includes('文件库') || type === 'library_scan') return 'library';
  return taskGroupSource(a);
}

function downloadAlbumGroupKey(item) {
  if (item.path_hint) return `file|${item.path_hint}`.toLowerCase();
  return `${downloadAlbumSource(item)}|${item.artist || ''}|${item.album || ''}|${item.storefront || ''}`.toLowerCase();
}

function isLibraryScanAlbum(item) {
  return downloadAlbumSource(item) === 'library';
}

function mergeDownloadAlbumGroup(prev, item) {
  const prevLibrary = isLibraryScanAlbum(prev);
  const itemLibrary = isLibraryScanAlbum(item);
  const primary = prevLibrary && !itemLibrary ? item : prev;
  const merged = {
    ...prev,
    ...item,
    source: primary.source || item.source || prev.source,
    source_type: primary.source_type || item.source_type || prev.source_type,
    storefront: primary.storefront || item.storefront || prev.storefront,
    codec: primary.codec || item.codec || prev.codec,
    language: primary.language || item.language || prev.language,
    request_id: primary.request_id || item.request_id || prev.request_id,
    artist: prev.artist || item.artist,
    album: prev.album || item.album,
    tracks: Math.max(Number(prev.tracks || 0), Number(item.tracks || 0)),
    updated_at: Math.max(Number(prev.updated_at || 0), Number(item.updated_at || 0), Number(prev.file_updated_at || 0), Number(item.file_updated_at || 0)),
    finished_at: Math.max(Number(prev.finished_at || 0), Number(item.finished_at || 0)),
    has_cover: prev.has_cover || item.has_cover,
    path_hint: prev.path_hint || item.path_hint,
    has_lyrics_file: prev.has_lyrics_file || item.has_lyrics_file,
  };
  if ([prev.source_type, item.source_type].includes('album')) merged.source_type = 'album';
  return merged;
}

function downloadSourceBadge(a) {
  const src = downloadAlbumSource(a);
  if (src === 'qobuz') return '<span class="badge qobuz">Qobuz</span>';
  if (src === 'library') return '<span class="badge">待上传</span>';
  return '<span class="badge am">AM</span>';
}

function downloadSourceName(source) {
  if (source === 'qobuz') return 'Qobuz';
  if (source === 'library') return '待上传';
  return 'Apple Music';
}

function downloadSourceClass(source) {
  if (source === 'qobuz') return 'qobuz';
  if (source === 'library') return '';
  return 'am';
}

function downloadSourceOf(a) {
  return downloadAlbumSource(a);
}

function downloadSourceRank(source) {
  return source === 'qobuz' ? 0 : source === 'am' ? 1 : 2;
}

function sourceBadgeForDownload(a) {
  return downloadSourceBadge(a);
}

function taskTypeLabel(row, total=1) {
  const source = taskGroupSource(row);
  const q = source === 'qobuz';
  const st = `${row?.source_type || ''}`.toLowerCase();
  if (row?.display_type) return row.display_type;
  if (source === 'library') return '待上传专辑';
  if (q) return st.includes('artist') ? 'Qobuz 艺人' : (st.includes('track') ? 'Qobuz 单曲' : 'Qobuz 专辑');
  if (st === 'album') return 'AM 专辑';
  if (st === 'artist') return 'AM 艺人';
  if (st === 'playlist') return 'AM 歌单';
  return total > 1 ? 'AM 合集' : 'AM 单曲';
}
function taskGroupKey(t) {
  return `${taskGroupSource(t)}:${t?.request_id || t?.task_id || t?.song_id || ''}`;
}
function statusCounts(rows) {
  return rows.reduce((acc, row) => {
    const key = (row.status || 'unknown').toLowerCase();
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
}
function qobuzNameFromUrl(url) {
  if (!url) return '';
  try {
    const parts = new URL(url).pathname.split('/').map(part => decodeURIComponent(part)).filter(Boolean);
    const albumIndex = parts.indexOf('album');
    const artistIndex = parts.indexOf('interpreter') >= 0 ? parts.indexOf('interpreter') : parts.indexOf('artist');
    const trackIndex = parts.indexOf('track');
    const index = albumIndex >= 0 ? albumIndex : (artistIndex >= 0 ? artistIndex : trackIndex);
    const slug = albumIndex >= 0 && parts[index + 2] ? parts[index + 1] : parts[index + 1];
    if (!slug || /^[A-Za-z0-9]+$/.test(slug)) return '';
    const text = slug.replace(/[-_]+/g, ' ').replace(/\s+/g, ' ').trim();
    return /^[\x00-\x7F]+$/.test(text) ? text.replace(/\b\w/g, ch => ch.toUpperCase()) : text;
  } catch(e) {
    return '';
  }
}
function qobuzTaskFallbackName(t) {
  const st = `${t?.source_type || ''}`.toLowerCase();
  const fromUrl = qobuzNameFromUrl(t?.source_url);
  if (fromUrl) return fromUrl;
  if (st.includes('track')) return t?.title || 'Qobuz 单曲';
  if (st.includes('artist')) return t?.artist || 'Qobuz 艺人';
  return t?.album || t?.title || 'Qobuz 专辑';
}

function qobuzTaskDetail(t) {
  const st = `${t?.source_type || ''}`.toLowerCase();
  if (st.includes('track')) return [t?.artist, t?.album].filter(Boolean).join(' · ');
  if (st.includes('artist')) return t?.artist || '';
  return [t?.artist, t?.album].filter(Boolean).join(' · ');
}

function groupProgressValue(rows) {
  const vals = rows.map(row => Number(row?.progress_percent)).filter(v => Number.isFinite(v));
  if (!vals.length) return null;
  return Math.max(...vals);
}

function groupProgressLabel(rows) {
  const latestWithLabel = rows.find(row => (row?.progress_label || '').trim());
  return latestWithLabel ? latestWithLabel.progress_label : '';
}

function groupProgressMeta(rows) {
  const latestWithBytes = rows.find(row => Number.isFinite(Number(row?.downloaded_bytes)) || Number.isFinite(Number(row?.total_bytes)));
  if (!latestWithBytes) return { downloaded: null, total: null };
  return {
    downloaded: Number.isFinite(Number(latestWithBytes.downloaded_bytes)) ? Number(latestWithBytes.downloaded_bytes) : null,
    total: Number.isFinite(Number(latestWithBytes.total_bytes)) ? Number(latestWithBytes.total_bytes) : null,
  };
}

function taskGroupProgressFields(sortedRows) {
  const progressPercent = groupProgressValue(sortedRows);
  const progressLabel = groupProgressLabel(sortedRows);
  const bytes = groupProgressMeta(sortedRows);
  return {
    progress_percent: progressPercent,
    progress_label: progressLabel,
    downloaded_bytes: bytes.downloaded,
    total_bytes: bytes.total,
  };
}

function groupedTasks(rows) {
  const groups = new Map();
  rows.filter(Boolean).forEach(row => {
    const key = taskGroupKey(row);
    if (!groups.has(key)) groups.set(key, []);
    if (!groups.get(key).some(item => item.task_id === row.task_id)) groups.get(key).push(row);
  });
  return Array.from(groups.values()).map(rows => {
    const sorted = rows.slice().sort((a, b) => ((b.updated_at || 0) - (a.updated_at || 0)) || ((b.queued_at || 0) - (a.queued_at || 0)));
    const latest = sorted[0] || {};
    const counts = statusCounts(sorted);
    const total = sorted.length;
    const activeCount = sorted.filter(isTaskActive).length;
    const success = ['uploaded','completed','done','success','cached'].reduce((n, k) => n + (counts[k] || 0), 0);
    const failed = ['failed','error'].reduce((n, k) => n + (counts[k] || 0), 0);
    const artistAlbum = [latest.artist, latest.album].filter(Boolean).join(' - ');
    const displayName = (taskGroupSource(latest) === 'qobuz' ? qobuzNameFromUrl(latest.source_url) : '') || latest.display_name || artistAlbum || latest.title || latest.source_type || '未命名任务';
    return {
      ...latest,
      ...taskGroupProgressFields(sorted),
      task_id: latest.request_id || latest.task_id,
      display_name: displayName,
      display_type: taskTypeLabel(latest, total),
      status: activeCount ? 'processing' : latest.status,
      status_detail: total > 1 ? `成功 ${success} / 失败 ${failed} / 处理中 ${activeCount} / 共 ${total}` : (latest.status_detail || latest.status),
      group_total: total,
      group_active: activeCount,
      group_success: success,
      group_failed: failed,
    };
  }).sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0));
}
function currentTaskRows() {
  const tasks = DATA?.business?.tasks || {};
  return (tasks.active || []).filter(isTaskActive);
}
function activeTaskGroups() {
  return groupedTasks(currentTaskRows()).filter(group => Number(group.group_active || 0) > 0);
}

function taskMotionKey(t) {
  return String(t?.task_id || t?.request_id || t?.song_id || `${t?.source_type || 'task'}:${t?.display_name || t?.artist || ''}:${t?.album || t?.title || ''}:${t?.updated_at || ''}`);
}
function withTaskMotion(item, key, enter=false) {
  return { ...(item || {}), _motion_key: key, _motion_enter: enter };
}
function exitingTaskHtml(el) {
  const html = el.outerHTML;
  return html.includes(' task-exit') ? html : html.replace('class="task', 'class="task task-exit');
}
function taskListSignature(list, keyFn) {
  return list.map(item => `${keyFn(item)}|${item?.status || ''}|${item?.progress_percent ?? ''}|${item?.downloaded_bytes ?? ''}|${item?.updated_at || ''}|${item?.group_active ?? ''}|${item?.title || ''}|${item?.artist || ''}|${item?.album || ''}|${item?.status_detail || ''}|${item?.error || ''}`).join('\n');
}
function renderTaskListWithMotion(selector, items, emptyHtml, renderer=taskItem, keyFn=taskMotionKey) {
  const root = $(selector);
  if (!root) return;
  const list = Array.isArray(items) ? items : [];
  const listSig = list.length ? taskListSignature(list, keyFn) : `empty:${emptyHtml}`;
  if (root.dataset.listSig === listSig && root.children.length && !root.querySelector('.task-exit')) return;
  root.dataset.listSig = listSig;
  const ready = root.dataset.motionReady === '1';
  const existing = Array.from(root.querySelectorAll('[data-task-key]'));
  const currentKeys = new Set(existing.map(el => el.dataset.taskKey));
  const nextKeys = new Set(list.map(item => keyFn(item)));
  const exiting = existing.filter(el => !nextKeys.has(el.dataset.taskKey));
  if (!list.length) {
    if (exiting.length) {
      root.innerHTML = exiting.map(exitingTaskHtml).join('');
      window.setTimeout(() => {
        if (!root.querySelector('[data-task-key]:not(.task-exit)')) root.innerHTML = emptyHtml;
      }, 220);
    } else {
      root.innerHTML = emptyHtml;
    }
    root.dataset.motionReady = '1';
    return;
  }
  const nextHtml = list.map(item => {
    const key = keyFn(item);
    return renderer(withTaskMotion(item, key, !ready || !currentKeys.has(key)));
  }).join('');
  const exitHtml = exiting.map(exitingTaskHtml).join('');
  root.innerHTML = nextHtml + exitHtml;
  if (exitHtml) window.setTimeout(() => root.querySelectorAll('.task-exit').forEach(el => el.remove()), 220);
  root.dataset.motionReady = '1';
}

function statusBadge(t) {
  const s = (t || '').toLowerCase();
  const c = s.includes('fail') || s.includes('error') ? 'fail' : (s.includes('upload') || s.includes('complete') || s.includes('done') ? 'ok' : (s.includes('queue') ? 'warn' : 'run'));
  return `<span class="badge ${c}">${esc(t || 'unknown')}</span>`;
}
function sourceBadge(t) {
  const src = typeof t === 'object' ? taskGroupSource(t) : `${t || ''}`.toLowerCase();
  if (src === 'library' || src.includes('library_scan')) return '<span class="badge">待上传</span>';
  const q = src === 'qobuz' || src.includes('qobuz');
  return `<span class="badge ${q ? 'qobuz' : 'am'}">${q ? 'Qobuz' : 'AM'}</span>`;
}
function card(label, value, sub) {
  return `<div class="card"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div><div class="sub">${esc(sub || '')}</div></div>`;
}
function meter(label, pct, sub) {
  const v = Math.max(0, Math.min(100, Number(pct) || 0));
  const cls = v >= 90 ? 'danger' : (v >= 75 ? 'warn' : '');
  return `<div class="meter ${cls}"><div class="meter-row"><span>${esc(label)}</span><b>${fmtPct(v)}</b></div><div class="meter-track"><span style="width:${v}%"></span></div><div class="meter-sub">${esc(sub || '')}</div></div>`;
}
function taskItem(t) {
  const q = taskGroupSource(t) === 'qobuz';
  const type = t.display_type || '';
  const title = q
    ? (t.display_name || [t.artist, t.album].filter(Boolean).join(' - ') || t.title || qobuzTaskFallbackName(t))
    : (t.display_name || [t.artist, t.album].filter(Boolean).join(' - ') || t.title || type || t.source_type || '未命名任务');
  const detail = t.group_total
    ? (t.status_detail || '')
    : (q
      ? (qobuzTaskDetail(t) || t.status_detail || '等待状态更新')
      : (t.title && t.album && t.title !== t.album ? `当前/曲目：${t.title}` : (type && title ? type : '')));
  const err = taskErrorText(t);
  const requester = t.requester ? `请求者：${t.requester} · ` : '';
  const terminal = ['uploaded','completed','done','success','failed','error','cached'].includes((t.status || '').toLowerCase());
  const active = !terminal;
  const motionKey = t._motion_key || taskMotionKey(t);
  const motionClass = t._motion_enter ? ' task-enter' : '';
  const errHtml = err ? `<div class="meta">${esc(err)}</div>` : '';
  const rawProgress = Number(t.progress_percent);
  const progressPercent = !terminal && Number.isFinite(rawProgress) && rawProgress > 0
    ? Math.max(0, Math.min(100, rawProgress))
    : null;
  const progressLabel = (t.progress_label || detail || '').trim();
  const progressText = progressPercent == null ? '' : `${Math.round(progressPercent)}%`;
  const progressMeta = !terminal && Number.isFinite(Number(t.downloaded_bytes)) && Number.isFinite(Number(t.total_bytes)) && Number(t.total_bytes) > 0
    ? `${fmtBytes(Number(t.downloaded_bytes))} / ${fmtBytes(Number(t.total_bytes))}`
    : '';
  const progressHtml = progressPercent == null
    ? (active ? '<div class="progress"><span></span></div>' : '')
    : `<div class="task-progress"><div class="task-progress-head"><span>${esc(progressLabel || '处理中')}</span><b>${esc(progressText)}</b></div><div class="task-progress-track"><span style="width:${progressPercent}%"></span></div>${progressMeta ? `<div class="task-progress-meta">${esc(progressMeta)}</div>` : ''}</div>`;
  return `<div class="task${motionClass}" data-task-key="${esc(motionKey)}"><div><div class="title">${esc(title)}</div><div class="meta">${esc(detail || t.status_detail || '等待状态更新')}</div>${progressHtml}${errHtml}<div class="meta">${esc(requester)}区服/语言：${esc(t.storefront || t.language || '未知')} · 更新：${fmtTime(t.updated_at)} · 距今：${age(t.age_sec)}</div></div><div class="badges">${sourceBadge(t)}${type ? `<span class="badge">${esc(type)}</span>` : ''}${statusBadge(t.status)}${t.instance_alias ? `<span class="badge">${esc(t.instance_alias)}</span>` : ''}${t.codec ? `<span class="badge">${esc(t.codec)}</span>` : ''}</div></div>`;
}

function downloadAlbumsData() {
  const lib = DATA?.business?.library || {};
  const grouped = new Map();
  (lib.albums || [])
    .filter(item => Number(item.tracks || 0) > 0)
    .map(item => ({ ...item, source: '待上传', source_type: 'library_scan' }))
    .forEach(item => {
      const key = downloadAlbumGroupKey(item);
      const prev = grouped.get(key);
      grouped.set(key, prev ? mergeDownloadAlbumGroup(prev, item) : item);
    });
  return Array.from(grouped.values()).sort((a, b) => Number(b.updated_at || 0) - Number(a.updated_at || 0));
}

function filteredDownloadAlbums() {
  const q = ($('#albumSearch')?.value || '').trim().toLowerCase();
  const data = downloadAlbumsData();
  if (!q) return data;
  return data.filter(a => [a.artist, a.album, a.source, a.source_type, a.storefront].some(v => v && String(v).toLowerCase().includes(q)));
}
function downloadArtistGroups(albums) {
  const map = new Map();
  albums.forEach(a => {
    const artist = a.artist || '未知艺人';
    if (!map.has(artist)) map.set(artist, { artist, albums: [], sources: new Set(), tracks: 0, updated_at: 0 });
    const item = map.get(artist);
    item.albums.push(a);
    item.sources.add(downloadSourceOf(a));
    item.tracks += Number(a.tracks || 0);
    item.updated_at = Math.max(item.updated_at || 0, a.updated_at || a.finished_at || 0);
  });
  return Array.from(map.values()).sort((a,b) => (b.updated_at || 0) - (a.updated_at || 0));
}
function downloadSourceBadges(sources) {
  return Array.from(sources).sort((a,b) => downloadSourceRank(a)-downloadSourceRank(b)).map(src => `<span class="badge ${downloadSourceClass(src)}">${downloadSourceName(src)}</span>`).join('');
}
function downloadArtistItem(group) {
  const initial = (group.artist || '?').slice(0,1);
  const sources = downloadSourceBadges(group.sources);
  return `<button class="artist-card download-artist-card nav-click" type="button" data-download-artist="${esc(group.artist)}"><div class="artist-avatar">${esc(initial)}</div><div><div class="name">${esc(group.artist)}</div><div class="meta">${esc(group.albums.length + ' 张专辑 · ' + group.tracks + ' 首')}</div><div class="badges">${sources}<span class="badge">${esc(fmtTime(group.updated_at))}</span></div></div></button>`;
}

function albumCoverImg(src, fallback='♪') {
  return `<div class="album-cover">${src ? `<img src="${esc(src)}" alt="" loading="lazy" decoding="async" onerror="this.parentElement?.classList.add('missing');this.remove()" />` : ''}<span>${esc(fallback)}</span></div>`;
}
function downloadCoverUrl(a) {
  return a?.has_cover && a?.path_hint ? `/api/download-cover?path=${encodeURIComponent(a.path_hint)}` : '';
}
function navCoverUrl(a) {
  return a?.cover_art ? `/api/futureecho/cover?id=${encodeURIComponent(a.cover_art)}&size=160` : '';
}

function downloadAlbumItem(a) {
  return `<button class="album album-with-cover nav-album download-album-card nav-click" type="button" data-download-artist="${esc(a.artist || '未知艺人')}" data-download-album="${esc(a.album || '未知专辑')}" data-download-source="${esc(downloadSourceOf(a))}" data-download-request="${esc(a.request_id || '')}">${albumCoverImg(downloadCoverUrl(a), 'DL')}<div class="album-info"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start">${sourceBadgeForDownload(a)}<span class="badge">${esc((a.tracks || 0) + ' 首')}</span>${a.storefront ? `<span class="badge">${esc(a.storefront)}</span>` : ''}</div><div class="meta">更新：${fmtTime(a.updated_at || a.finished_at || a.file_updated_at)}</div></div></button>`;
}

function detailMetric(label, value) {
  if (value == null || value === '') return '';
  return `<div class="detail-metric"><span>${esc(label)}</span><b>${esc(value)}</b></div>`;
}
function albumDetailHero(coverSrc, fallback, eyebrow, title, subtitle, badges='', metrics='') {
  return `<div class="detail-hero album-detail-hero">${albumCoverImg(coverSrc, fallback)}<div class="detail-main"><p class="eyebrow">${esc(eyebrow)}</p><h2>${esc(title || '未知专辑')}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}${badges ? `<div class="badges detail-hero-badges">${badges}</div>` : ''}${metrics ? `<div class="detail-metrics">${metrics}</div>` : ''}</div></div>`;
}

function downloadTrackCacheKey(pathHint, source) {
  return `${source || ''}|${pathHint || ''}`;
}
function downloadTrackItem(t) {
  const num = t.track ? `${t.disc && t.disc > 1 ? `${t.disc}-` : ''}${String(t.track).padStart(2, '0')}` : '';
  return `<div class="song-row download-track-row"><div><div class="title">${num ? `<span class="track-no">${esc(num)}</span>` : ''}${esc(t.title || '未知歌曲')}</div><div class="meta">${esc([t.file, fmtBytes(t.bytes)].filter(Boolean).join(' · '))}</div></div><div class="badges"><span class="badge ok">${esc(t.format || 'Audio')}</span>${t.disc && t.disc > 1 ? `<span class="badge">Disc ${esc(t.disc)}</span>` : ''}</div></div>`;
}
function renderDownloadTracksBox(album, tracksPayload) {
  if (!album?.path_hint) return '<div class="empty">这个专辑没有可读取的下载路径，暂时无法列出曲目。</div>';
  if (!tracksPayload) return '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在读取下载文件中的曲目…</div>';
  if (tracksPayload.ok === false) return `<div class="alert">曲目读取失败：${esc(tracksPayload.error || '未知错误')}</div>`;
  const tracks = tracksPayload.tracks || [];
  return tracks.length ? tracks.map(downloadTrackItem).join('') : '<div class="empty">没有在 webdev 待上传目录中找到音频文件。</div>';
}
async function loadDownloadAlbumTracks(album) {
  if (!album?.path_hint) return;
  const source = downloadSourceOf(album);
  const key = downloadTrackCacheKey(album.path_hint, source);
  if (downloadTrackCache.has(key) || downloadTrackLoading === key) return;
  downloadTrackLoading = key;
  try {
    const data = await fetchJsonWithTimeout(`/api/download-tracks?path=${encodeURIComponent(album.path_hint)}&source=${encodeURIComponent(source)}`, 60000);
    downloadTrackCache.set(key, data);
  } catch (e) {
    downloadTrackCache.set(key, { ok:false, error:e.message, tracks:[] });
  } finally {
    if (downloadTrackLoading === key) downloadTrackLoading = null;
    if (downloadView === 'album' && downloadAlbum === album.album && downloadArtist === album.artist && downloadSource === source) {
      const box = $('#downloadDetail .download-track-list');
      if (box) box.innerHTML = renderDownloadTracksBox(album, downloadTrackCache.get(key));
      else renderAlbums();
    }
  }
}

function downloadAlbumRow(row) {
  return `<div class="detail-info-row"><div><b>${esc(downloadSourceName(downloadSourceOf(row)))}</b><span>${esc([row.source_type, row.path_hint].filter(Boolean).join(' · ') || 'webdev 待上传')}</span></div><div class="badges"><span class="badge">${esc((row.tracks || 0) + ' 首')}</span>${row.has_cover ? '<span class="badge ok">封面</span>' : ''}${row.has_lyrics_file ? '<span class="badge ok">歌词文件</span>' : ''}<span class="badge">${esc(fmtTime(row.updated_at || row.finished_at))}</span></div></div>`;
}

function renderDownloadDetail(albums) {
  const detail = $('#downloadDetail');
  const grid = $('#downloadGrid');
  if (!detail || !grid) return false;
  if (downloadView === 'artist' && downloadArtist) {
    const artistAlbums = albums.filter(a => (a.artist || '未知艺人') === downloadArtist).sort((a,b) => (b.updated_at || b.finished_at || 0) - (a.updated_at || a.finished_at || 0));
    const artistKey = `artist|${downloadArtist}|${artistAlbums.length}|${artistAlbums[0]?.updated_at || 0}`;
    detail.classList.remove('hidden');
    if (detail.dataset.detailKey !== artistKey) {
      detail.dataset.detailKey = artistKey;
      detail.innerHTML = `${navCrumbs(downloadArtist, `${artistAlbums.length} 张待上传专辑`)}<div class="album-grid">${artistAlbums.length ? artistAlbums.map(downloadAlbumItem).join('') : '<div class="empty">这个艺人暂无待上传专辑。</div>'}</div>`;
      bindDownloadClicks();
    }
    grid.innerHTML = '';
    return true;
  }
  if (downloadView === 'album' && downloadArtist && downloadAlbum) {
    const selected = albums.find(a => (a.artist || '未知艺人') === downloadArtist && (a.album || '未知专辑') === downloadAlbum && (!downloadSource || downloadSourceOf(a) === downloadSource));
    const selectedRequest = selected?.request_id || null;
    const rows = albums.filter(a => selectedRequest ? a.request_id === selectedRequest : ((a.artist || '未知艺人') === downloadArtist && (a.album || '未知专辑') === downloadAlbum && (!downloadSource || downloadSourceOf(a) === downloadSource)))
      .sort((a,b) => (b.updated_at || b.finished_at || 0) - (a.updated_at || a.finished_at || 0));
    const a = rows.find(item => item.has_cover && item.path_hint) || rows[0] || { artist: downloadArtist, album: downloadAlbum };
    const trackKey = downloadTrackCacheKey(a.path_hint, downloadSourceOf(a));
    const trackPayload = downloadTrackCache.get(trackKey);
    const albumKey = `album|${downloadArtist}|${downloadAlbum}|${downloadSource || ''}|${a.path_hint || ''}|${rows.length}`;
    detail.classList.remove('hidden');
    if (detail.dataset.detailKey === albumKey && detail.querySelector('.download-track-list')) {
      detail.querySelector('.download-track-list').innerHTML = renderDownloadTracksBox(a, trackPayload);
      grid.innerHTML = '';
      if (!trackPayload) loadDownloadAlbumTracks(a);
      return true;
    }
    detail.dataset.detailKey = albumKey;
    const sources = Array.from(new Set(rows.map(downloadSourceOf))).map(src => sourceBadge({source_type: src, source: src})).join('');
    const metrics = [
      detailMetric('曲目', `${Math.max(...rows.map(row => Number(row.tracks || 0)), 0)} 首`),
      detailMetric('来源', rows.length ? `${rows.length} 条记录` : '1 条记录'),
      detailMetric('更新', fmtTime(a.updated_at || a.finished_at)),
      detailMetric('路径', a.path_hint || '未提供'),
    ].join('');
    detail.innerHTML = `${navCrumbs(a.album || '专辑详情', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '))}${albumDetailHero(downloadCoverUrl(a), 'DL', 'Pending Upload Album', a.album || '未知专辑', [a.artist, downloadSourceName(downloadSourceOf(a)), a.storefront].filter(Boolean).join(' · '), sources, metrics)}<section class="detail-section"><div class="detail-section-head"><h3>曲目列表</h3><p>从 webdev 待上传目录读取实际音频文件，按曲序展示每首歌。</p></div><div class="song-list download-track-list">${renderDownloadTracksBox(a, trackPayload)}</div></section><section class="detail-section compact"><div class="detail-section-head"><h3>待上传位置</h3><p>展示当前 webdev 待上传目录中的专辑路径和文件状态。</p></div><div class="detail-info-list">${rows.length ? rows.map(downloadAlbumRow).join('') : '<div class="empty">暂无可展示的待上传文件。</div>'}</div></section>`;
    grid.innerHTML = '';
    bindDownloadClicks();
    loadDownloadAlbumTracks(a);
    return true;
  }
  detail.dataset.detailKey = '';
  detail.classList.add('hidden');
  detail.innerHTML = '';
  return false;
}

function bindDownloadClicks() {
  $$('[data-download-artist]').forEach(el => el.onclick = () => {
    downloadArtist = el.dataset.downloadArtist;
    downloadAlbum = el.dataset.downloadAlbum || null;
    downloadSource = el.dataset.downloadSource || null;
    downloadView = downloadAlbum ? 'album' : 'artist';
    renderAlbums();
  });
  $$('#downloadDetail .nav-back').forEach(el => el.onclick = () => {
    if (downloadView === 'album') { downloadView = 'artist'; downloadAlbum = null; downloadSource = null; }
    else { downloadView = 'artists'; downloadArtist = null; downloadAlbum = null; downloadSource = null; }
    renderAlbums();
  });
}

function navAlbumItem(a) {
  return `<button class="album album-with-cover nav-album nav-click" type="button" data-nav-album="${esc(a.id || '')}">${albumCoverImg(navCoverUrl(a), 'FE')}<div class="album-info"><div class="artist">${esc(a.artist || '未知艺人')}</div><div class="name">${esc(a.name || a.album || '未知专辑')}</div><div class="badges" style="justify-content:flex-start"><span class="badge ok">FutureEcho</span><span class="badge">${esc((a.song_count ?? 0) + ' 首')}</span>${a.year ? `<span class="badge">${esc(a.year)}</span>` : ''}${a.genre ? `<span class="badge">${esc(a.genre)}</span>` : ''}</div><div class="meta">入库：${fmtTime(a.created)}</div></div></button>`;
}
function navSongItem(s) {
  return `<div class="song-row"><div><div class="title">${s.track ? `<span class="track-no">${esc(s.track)}</span>` : ''}${esc(s.title || '未知歌曲')}</div><div class="meta">${esc([s.artist, s.album].filter(Boolean).join(' · ') || '未知来源')}</div></div><div class="badges"><span class="badge ok">FutureEcho</span>${s.genre ? `<span class="badge">${esc(s.genre)}</span>` : ''}${s.year ? `<span class="badge">${esc(s.year)}</span>` : ''}</div></div>`;
}
function navArtistItem(a) {
  return `<button class="artist-card nav-click" type="button" data-nav-artist="${esc(a.id || '')}"><div class="artist-avatar">${esc((a.name || '?').slice(0,1))}</div><div><div class="name">${esc(a.name || '未知艺人')}</div><div class="meta">${esc(a.album_count ?? 0)} 张专辑</div></div></button>`;
}

function serverCard(s) {
  const st = s.stats || {}, b = st.bandwidth_b_s || [];
  const name = s.name || s.hostname || '未知服务器';
  const live = (s.status || '').toLowerCase() === 'up';
  return `<article class="server-card"><div class="server-head"><div><div class="server-name"><span class="status-dot ${live ? 'live' : ''}"></span>${esc(name)}</div><div class="server-meta">${esc(s.display_role || s.os_name || '')} · ${esc((s.cores || '?') + ' core')}</div></div><div class="badges"><span class="badge ${live ? 'ok' : 'fail'}">${esc(s.status || 'unknown')}</span></div></div><div class="server-meters">${meter('CPU', st.cpu_pct, `Load ${(st.loadavg || []).join(' / ') || '未知'}`)}${meter('内存', st.mem_pct, `${fmtGb(st.mem_used_gb)} / ${fmtGb(st.mem_total_gb)}`)}${meter('磁盘', st.disk_pct, `${fmtGb(st.disk_used_gb)} / ${fmtGb(st.disk_total_gb)}`)}</div><div class="server-kv"><div><span>网络入站</span><b>${fmtRate(b[0])}</b></div><div><span>网络出站</span><b>${fmtRate(b[1])}</b></div><div><span>磁盘读</span><b>${fmtRate((st.disk_read_mb_s || 0) * 1024 * 1024)}</b></div><div><span>磁盘写</span><b>${fmtRate((st.disk_write_mb_s || 0) * 1024 * 1024)}</b></div></div><div class="server-foot">更新：${esc(fmtTime(s.stats_updated || s.updated))}</div></article>`;
}
function localResourceState() {
  const b = DATA?.business || {}, res = b?.resources || {}, mon = DATA?.monitor || {};
  return {
    host: b?.host || {},
    services: b?.services || {},
    generatedAt: DATA?.generated_at,
    loadavg: res.loadavg || mon.loadavg || [],
    cpuPct: res.cpu_pct ?? mon.cpu_pct ?? null,
    memory: res.memory || mon.memory || {},
    diskRoot: res.disk_root || mon.disk_root || {},
    diskWebdav: res.disk_webdav || {},
    net: res.net || mon.net || { rx_bps: 0, tx_bps: 0 },
  };
}
function localServerCardData() {
  const s = localResourceState();
  return {
    name: s.host.hostname || '本机',
    hostname: s.host.hostname || '本机',
    status: s.services.bot === 'active' ? 'up' : 'unknown',
    os_name: s.host.os || '本机',
    cores: Number(s.host.cores || 1),
    updated: s.generatedAt,
    stats_updated: s.generatedAt,
    stats: {
      cpu_pct: s.cpuPct,
      mem_total_gb: (s.memory.total || 0) / 1024 / 1024 / 1024,
      mem_used_gb: (s.memory.used || 0) / 1024 / 1024 / 1024,
      mem_pct: s.memory.used_pct,
      disk_total_gb: (s.diskRoot.total || 0) / 1024 / 1024 / 1024,
      disk_used_gb: (s.diskRoot.used || 0) / 1024 / 1024 / 1024,
      disk_pct: s.diskRoot.used_pct,
      bandwidth_b_s: [s.net.rx_bps || 0, s.net.tx_bps || 0],
      loadavg: s.loadavg,
    },
    containers: [],
  };
}
function fallbackServerCards() {
  return [localServerCardData()].map(serverCard).join('');
}

function accountTone(item) {
  if (!item) return 'warn';
  if (item.ok) return 'ok';
  const s = `${item.status || ''} ${item.error || ''}`.toLowerCase();
  return s.includes('timeout') || s.includes('检测') || s.includes('unknown') ? 'warn' : 'fail';
}
function accountExpiryText(item) {
  return `过期：${item?.expires_at || item?.expiry || item?.expires_on || '过期未知'}`;
}
function accountHealthRows(kind, account) {
  const items = account?.items || [];
  if (!items.length && kind === 'apple_music') return '<div class="account-row warn"><span>区服未知</span><b>检测中</b><em>过期：过期未知</em></div>';
  if (!items.length && (kind === 'qobuz' || kind === 'deezer')) return `<div class="account-row ${accountTone(account)}"><span>${esc(account?.scope || (kind === 'deezer' ? 'Deezer' : 'Qobuz'))} 账号</span><b>${esc(account?.status || '检测中')}</b><em>过期：${esc(account?.expires_at || '过期未知')}</em></div>`;
  return items.map(item => {
    const tone = accountTone(item);
    const label = item.label || item.region || item.scope || '账号';
    const right = item.status || (item.ok ? '可用' : '异常');
    const sub = (kind === 'qobuz' || kind === 'deezer')
      ? [item.region || item.scope, item.membership || account?.membership, item.quality || account?.quality, accountExpiryText(item), item.error].filter(Boolean).join(' · ')
      : [accountExpiryText(item), item.error].filter(Boolean).join(' · ');
    return `<div class="account-row ${tone}"><span>${esc(label)}</span><b>${esc(right)}</b>${sub ? `<em>${esc(sub)}</em>` : ''}</div>`;
  }).join('');
}
function accountHealthItem(key, item) {
  const tone = accountTone(item);
  const title = key === 'apple_music' ? 'Apple Music' : (key === 'deezer' ? 'Deezer' : 'Qobuz');
  const value = item?.status || (item?.ok ? '可用' : '检测中');
  const items = item?.items || [];
  const regions = [...new Set((item?.regions || items.map(x => x.region || x.scope)).filter(Boolean))];
  const summary = key === 'apple_music'
    ? `${items.length || regions.length} 个区服`
    : `${items.length || regions.length || 0} 个账号${regions.length ? ` · ${regions.join('/')}` : ''}`;
  return `<article class="account-card ${tone}"><div class="account-main"><span class="account-dot"></span><div><div class="account-title">${esc(title)}</div><div class="account-value">${esc(value)}</div></div></div><div class="account-detail">${esc(summary)}</div><div class="account-rows">${accountHealthRows(key, item)}</div></article>`;
}
function renderAccountHealth() {
  const root = $('#accountHealth');
  if (!root) return;
  if (!ACCOUNT_HEALTH) {
    root.innerHTML = '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在检测 Apple Music 账号…</div>';
    return;
  }
  const accounts = ACCOUNT_HEALTH.accounts || {};
  const footer = ACCOUNT_HEALTH.collector_error ? `<div class="account-health-note warn">采集异常，显示缓存：${esc(ACCOUNT_HEALTH.collector_error)}</div>` : `<div class="account-health-note">最近检测：${fmtTime(ACCOUNT_HEALTH.generated_at)}${ACCOUNT_HEALTH.elapsed_ms ? ` · ${ACCOUNT_HEALTH.elapsed_ms}ms` : ''}</div>`;
  root.innerHTML = `${accountHealthItem('apple_music', accounts.apple_music)}${footer}`;
}


function fmtDuration(value) {
  if (value == null) return '未知';
  const seconds = Number(value) > 10000 ? Math.round(Number(value) / 1000) : Number(value);
  if (!Number.isFinite(seconds)) return '未知';
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60).toString().padStart(2, '0');
  return `${m}:${s}`;
}
function maintenanceBlocksDownloads() {
  return !!MAINTENANCE?.enabled && AUTH_USER?.role !== 'admin';
}
function maintenanceDownloadLabel() {
  return MAINTENANCE?.reason || '服务维护中，普通用户下载入口暂时关闭';
}
function discoverSourceConfig(source) {
  return DISCOVER_SOURCES.find(item => item.key === source) || DISCOVER_SOURCES[0];
}
function discoverSourceLabel(source, short=false) {
  if (source === 'navidrome') return short ? '播放库' : 'FutureEcho 播放库';
  const config = discoverSourceConfig(source);
  return short ? config.shortLabel : config.label;
}
function discoverSourceClass(source) {
  return discoverSourceConfig(source).badgeClass;
}
function discoverResponseItems(data, source) {
  return data?.[discoverSourceConfig(source).albumField] || [];
}
function discoverAlbumsFor(source, data=DISCOVER) {
  return discoverResponseItems(data, source);
}
function setDiscoverAlbums(source, albums) {
  if (!DISCOVER) return;
  DISCOVER[discoverSourceConfig(source).albumField] = albums || [];
}
function discoverErrorFor(source, data=DISCOVER) {
  const field = discoverSourceConfig(source).errorField;
  return field ? data?.[field] : '';
}
function setDiscoverError(source, data) {
  if (!DISCOVER) return;
  const field = discoverSourceConfig(source).errorField;
  if (!field) return;
  if (data?.[field]) DISCOVER[field] = data[field];
  else delete DISCOVER[field];
}
function discoverEmptyText(source) {
  return discoverErrorFor(source) || `${discoverSourceLabel(source)} 没有找到匹配结果。`;
}
function discoverSourceBuckets() {
  return DISCOVER_SOURCE_KEYS.reduce((acc, source) => { acc[source] = []; return acc; }, {});
}
function discoverLimitDefaults(size=DISCOVER_PAGE_SIZE) {
  return DISCOVER_SOURCE_KEYS.reduce((acc, source) => { acc[source] = size; return acc; }, {});
}
function discoverEmptyPayload(extra={}) {
  return { ok:true, appleMusic:[], qobuz:[], deezer:[], ...extra };
}
function discoverSearchParams(source) {
  const params = new URLSearchParams();
  if (source === 'apple_music' || source === 'all') {
    params.set('storefront', DISCOVER_APPLE_STOREFRONT);
    params.set('language', DISCOVER_APPLE_LANGUAGE);
  }
  return params.toString();
}
function discoverHasAnyAlbums(data=DISCOVER) {
  return DISCOVER_SOURCE_KEYS.some(source => discoverAlbumsFor(source, data).length);
}
function albumExistsBadge(album) {
  if (album?.exists) return `<span class="badge fail">已存在：${esc(album.existsSource || '资料库')}</span>`;
  if (maintenanceBlocksDownloads()) return '<span class="badge warn">维护暂停</span>';
  return '<span class="badge ok">可下载</span>';
}
function discoverAlbumCard(album) {
  const disabled = (album.exists || maintenanceBlocksDownloads()) ? 'disabled' : '';
  const btnText = album.exists ? '已存在' : (maintenanceBlocksDownloads() ? '维护暂停' : '下载');
  const src = discoverSourceClass(album.source);
  return `<article class="discover-album-card" data-discover-detail-source="${esc(album.source)}" data-discover-detail-id="${esc(album.id)}" data-storefront="${esc(album.storefront || 'us')}"><div class="album-card-art">${album.coverUrl ? `<img src="${esc(album.coverUrl)}" alt="" loading="lazy" />` : '<span>♪</span>'}${albumExistsBadge(album)}</div><div class="album-card-body"><div class="album-card-title">${esc(album.title || '未知专辑')}</div><div class="album-card-meta">${esc([album.artist, album.year].filter(Boolean).join(' · '))}</div></div></article>`;
}
function discoverTopArtist(artist, index) {
  const albums = (artist.albums || []).slice(0, 6);
  const src = discoverSourceClass(artist.source);
  const albumCount = artist.albumCount || albums.length;
  const meta = [albumCount ? `${albumCount} 张专辑` : '', artist.genre].filter(Boolean).join(' · ');
  const nameAttr = esc(artist.name || '');
  const rawNameAttr = esc(artist.rawName || artist.name || '');
  return `<div class="discover-top-artist" data-discover-artist-index="${index}"><div class="top-artist-art">${artist.coverUrl ? `<img src="${esc(artist.coverUrl)}" alt="" loading="lazy" />` : '<span class="artist-placeholder">♪</span>'}</div><div class="top-artist-info"><span class="badge ${src} top-artist-badge">${discoverSourceLabel(artist.source, true)}</span><h3 class="top-artist-name">${esc(artist.name || '未知艺人')}</h3>${meta ? `<p class="top-artist-meta">${esc(meta)}</p>` : ''}${artist.source === 'apple_music' && artist.url ? `<button class="search-btn artist-download-btn" type="button" data-discover-download-source="${esc(artist.source || '')}" data-discover-url="${esc(artist.url || '')}" data-discover-title="${nameAttr}" data-discover-artist="${nameAttr}" data-discover-raw-artist="${rawNameAttr}" data-discover-storefront="${esc(artist.storefront || DISCOVER_APPLE_STOREFRONT)}" data-discover-language="${esc(DISCOVER_APPLE_LANGUAGE)}" ${maintenanceBlocksDownloads() ? 'disabled' : ''}>${maintenanceBlocksDownloads() ? '\u7ef4\u62a4\u6682\u505c' : '\u4e00\u952e\u4e0b\u8f7d\u8be5\u6b4c\u624b'}</button>` : ''}</div></div>`;
}
function discoverSongItem(track, index) {
  const dur = track.duration ? fmtDuration(track.duration) : '';
  const subtitle = [track.artist, track.album].filter(Boolean).join(' · ');
  return `<div class="discover-song-item" data-discover-song-index="${index}"><div class="song-art">${track.coverUrl ? `<img src="${esc(track.coverUrl)}" alt="" loading="lazy" />` : '<span>♪</span>'}</div><div class="song-body"><div class="song-title">${esc(track.title || '未知')}</div><div class="song-sub">${esc(subtitle)}</div></div><div class="song-actions"><div class="song-meta-line">${dur ? `<span class="song-dur">${esc(dur)}</span>` : ''}${track.quality ? `<span class="song-quality">${esc(track.quality)}</span>` : ''}</div></div></div>`;
}

function canSupplementTrack(song, album) {
  if (!song || !album) return false;
  if (maintenanceBlocksDownloads()) return false;
  if (!song.url) return false;
  if (song.exists) return false;
  return !!album.exists;
}

function supplementTrackLabel(song, album) {
  if (!album?.exists) return '优先下载专辑';
  if (song?.exists) return '曲目已存在';
  if (maintenanceBlocksDownloads()) return '维护暂停';
  return '补这首歌';
}

function supplementTrackMeta(song, album) {
  if (!album?.exists) return '请先下载整张专辑';
  if (song?.exists) return `已存在：${song.existsSource || '资料库'}`;
  return '资料库已有该专辑，可补缺失曲目';
}

function discoverSongButton(song, album) {
  const canDownload = canSupplementTrack(song, album);
  const btn = `<button class="song-download-btn" type="button" data-discover-track-download-source="${esc(song.source || '')}" data-discover-track-download-url="${esc(song.url || '')}" data-discover-track-download-title="${esc(song.title || '')}" data-discover-track-download-artist="${esc(song.artist || '')}" data-discover-track-download-raw-artist="${esc(song.rawArtist || song.artist || '')}" data-discover-track-download-album="${esc(album?.title || song.album || '')}" data-discover-track-download-album-artist="${esc(album?.artist || song.artist || '')}" data-discover-track-download-raw-album-artist="${esc(album?.rawArtist || album?.artist || song.rawArtist || song.artist || '')}" data-discover-track-download-album-id="${esc(album?.id || song.albumId || '')}" data-discover-track-download-storefront="${esc(song.storefront || album?.storefront || DISCOVER_APPLE_STOREFRONT)}" data-discover-track-download-language="${esc(song.language || album?.language || DISCOVER_APPLE_LANGUAGE)}" ${canDownload ? '' : 'disabled'}>${supplementTrackLabel(song, album)}</button>`;
  return `${btn}<span class="song-action-hint">${esc(supplementTrackMeta(song, album))}</span>`;
}

function discoverSongRowState(song, album) {
  if (canSupplementTrack(song, album)) return 'is-ready';
  return 'is-disabled';
}

function discoverSongRow(song) {
  const score = song.metadataScore || {};
  const metadataBadge = score.percent == null ? '' : `<span class="badge">元数据 ${esc(score.percent)}%</span>`;
  const album = discoverDetail?.album || {};
  return `<div class="song-row discover-song-row ${discoverSongRowState(song, album)}"><div><div class="title">${song.track ? `<span class="track-no">${esc(song.track)}</span>` : ''}${esc(song.title || '未知歌曲')}</div><div class="meta">${esc([song.artist, song.isrc ? `ISRC ${song.isrc}` : '', fmtDuration(song.duration), song.releaseDate].filter(Boolean).join(' · '))}</div></div><div class="badges"><span class="badge ok">${esc(song.quality || '质量未知')}</span>${song.explicit ? '<span class="badge warn">Explicit</span>' : ''}${metadataBadge}${discoverSongButton(song, album)}</div></div>`;
}

function renderDiscover() {
  const status = $('#discoverStatus');
  const grid = $('#discoverGrid');
  const detail = $('#discoverDetail');
  const tabs = $('#discoverSourceTabs');
  if (!status || !grid || !detail) return;
  // Toggle tabs visibility
  if (tabs) tabs.classList.toggle('hidden', !DISCOVER || DISCOVER.ok === false || discoverView !== 'search');
  if (discoverBusy) {
    status.innerHTML = '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在查询 Apple Music 与资料库查重…</div>';
  } else if (!DISCOVER) {
    status.innerHTML = '';
  } else if (DISCOVER.ok === false) {
    status.innerHTML = `<div class="alert">搜索失败：${esc(DISCOVER.error || '未知错误')}</div>`;
  } else {
    const src = discoverSource;
    const artists = (DISCOVER_ARTISTS?.[src] || []);
    const albums = discoverAlbumsFor(src);
    const tracks = (DISCOVER_TRACKS?.[src] || []).slice(0, 5);
    const parts = []; if (artists.length) parts.push(`最佳匹配：${artists[0]?.name || ''}`); if (albums.length) parts.push(`${albums.length} 张专辑`); if (tracks.length) parts.push(`${tracks.length} 首单曲`); const count = parts.join(' · ') || '无结果';
    let hint = '';
    if (tracks.length && albums.length) hint = ' · 优先下载整张专辑；若资料库已有该专辑但缺歌，可进入专辑页补单曲';
    else if (!tracks.length && albums.length) hint = ' · 已找到相关专辑，优先从专辑页下载';
    else if (tracks.length) hint = ' · 点击单曲查看详情并下载';
    status.innerHTML = `<div class="empty subtle">${esc(DISCOVER.query || '')} · ${count}${esc(hint)}</div>`;
  }
  // Update tab active state
  if (tabs) {
    tabs.querySelectorAll('.discover-tab').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.discoverSource === discoverSource);
    });
  }
  const showSections = DISCOVER && DISCOVER.ok !== false && discoverView === 'search';
  grid.classList.toggle('hidden', discoverView !== 'search');
  if (!showSections) { grid.innerHTML = ''; }
  else {
    const src = discoverSource;
    const artists = (DISCOVER_ARTISTS?.[src] || []);
    const topArtist = artists[0] || null;
    const albums = discoverAlbumsFor(src);
    const tracks = (DISCOVER_TRACKS?.[src] || []).slice(0, 8);
    const emptyText = discoverEmptyText(src);
    const limit = discoverLimits[src] || DISCOVER_PAGE_SIZE;
    const canLoadMore = albums.length >= limit && limit < 72;
    const loadingMore = discoverLoadingMore === src;
    let html = '';
    // 1. Top Result — full width hero
    if (topArtist) {
      html += `<section class="discover-section"><div class="discover-section-label">Top Result</div>${discoverTopArtist(topArtist, 0)}</section>`;
    }
    // 2. Songs — compact list
    if (tracks.length) {
      html += `<section class="discover-section"><div class="discover-section-label">Songs <span class="discover-section-count">${tracks.length}</span></div><div class="discover-songs-list">${tracks.map((track, index) => discoverSongItem(track, index)).join('')}</div></section>`;
    }
    // 3. Albums — horizontal scroll
    html += `<section class="discover-section discover-albums-section"><div class="discover-section-label">Albums <span class="discover-section-count" id="discoverAlbumsCount">${albums.length}</span></div>`;
    if (albums.length) {
      html += `<div class="discover-album-wrap"><button class="scroll-arrow scroll-left" type="button" aria-label="向左">&lsaquo;</button><div class="discover-album-scroll">${albums.map(discoverAlbumCard).join('')}</div><button class="scroll-arrow scroll-right" type="button" aria-label="向右">&rsaquo;</button></div>`;
      if (canLoadMore || loadingMore) {
        html += `<div class="discover-pager"><button class="discover-more-btn" type="button" data-discover-more-source="${esc(src)}" ${loadingMore ? 'disabled' : ''}>${loadingMore ? '正在加载更多…' : '加载更多专辑'}</button></div>`;
      }
    } else {
      html += `<div class="empty discover-empty">${esc(emptyText)}</div>`;
    }
    html += '</section>';
    grid.innerHTML = html;
  }
  if (discoverView === 'song' && discoverSongDetail) {
    detail.classList.remove('hidden');
    detail.innerHTML = renderDiscoverSongDetail(discoverSongDetail);
  } else if (discoverView === 'artist' && discoverArtistDetail) {
    detail.classList.remove('hidden');
    detail.innerHTML = renderDiscoverArtistDetail(discoverArtistDetail);
  } else if (discoverView === 'detail') {
    detail.classList.remove('hidden');
    const album = discoverDetail?.album || {};
    const songs = discoverDetail?.songs || [];
    const loading = album.title === '读取中';
    const title = `${discoverSourceLabel(album.source)}：${album.title || '专辑详情'}`;
    const canForceDownload = AUTH_USER?.role === 'admin' && album.exists && !maintenanceBlocksDownloads();
    const detailDownloadButton = loading
      ? '<button class="search-btn detail-download-btn" type="button" disabled>读取中</button>'
      : `<button class="search-btn detail-download-btn" type="button" data-discover-download-source="${esc(album.source || '')}" data-discover-url="${esc(album.url || '')}" data-discover-title="${esc(album.title || '')}" data-discover-artist="${esc(album.artist || '')}" data-discover-raw-artist="${esc(album.rawArtist || album.artist || '')}" data-discover-album="${esc(album.title || '')}" data-discover-album-artist="${esc(album.artist || '')}" data-discover-raw-album-artist="${esc(album.rawArtist || album.artist || '')}" data-discover-album-id="${esc(album.id || '')}" data-discover-storefront="${esc(album.storefront || DISCOVER_APPLE_STOREFRONT)}" data-discover-language="${esc(album.language || DISCOVER_APPLE_LANGUAGE)}" data-discover-force="${canForceDownload ? '1' : ''}" ${(album.exists && !canForceDownload) || maintenanceBlocksDownloads() ? 'disabled' : ''}>${album.exists ? (canForceDownload ? '强制重新下载' : '资料库已存在') : (maintenanceBlocksDownloads() ? '维护暂停' : `下载 ${discoverSourceLabel(album.source, true)}`)}</button>`;
    const detailStateBadge = album.exists
      ? `<span class="badge fail">已存在：${esc(album.existsSource || '资料库')}</span>`
      : (maintenanceBlocksDownloads() ? '<span class="badge warn">维护暂停</span>' : '<span class="badge ok">可下载</span>');
    detail.innerHTML = `${navCrumbs(title, [album.artist, album.quality, album.exists ? `已存在：${album.existsSource}` : '可下载'].filter(Boolean).join(' · '))}<div class="detail-hero discover-detail-hero"><div><p class="eyebrow">Album Detail</p><h2>${esc(album.title || '未知专辑')}</h2><p>${esc([album.artist, album.releaseDate, album.quality].filter(Boolean).join(' · ') || '正在读取详情')}</p></div><div class="detail-actions"><div class="badges">${detailStateBadge}</div>${detailDownloadButton}</div></div><div class="song-list discover-song-list">${loading ? '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在读取专辑详情…</div>' : (songs.length ? songs.map(discoverSongRow).join('') : '<div class="empty">暂无曲目详情。</div>')}</div>`;
  } else {
    detail.classList.add('hidden');
    detail.innerHTML = '';
  }
  bindDiscoverTabs();
  bindDiscoverClicks();
}

async function submitDiscoverTrackDownload(source, url, title, artist, album='', albumArtist='', albumId='', storefront='', language='', btn=null, rawArtist='', rawAlbumArtist='') {
  const payload = {};
  if (album) payload.album = album;
  if (albumArtist) payload.album_artist = albumArtist;
  if (rawArtist) payload.raw_artist = rawArtist;
  if (rawAlbumArtist) payload.raw_album_artist = rawAlbumArtist;
  if (albumId) payload.album_id = albumId;
  if (storefront) payload.storefront = storefront;
  if (language) payload.language = language;
  return submitDiscoverDownload(source, url, title, artist, false, payload, btn);
}
function hideSuggest() {
  discoverSuggestVisible = false;
  discoverSuggestIndex = -1;
  const dd = $('#suggestDropdown');
  if (dd) { dd.classList.add('hidden'); dd.innerHTML = ''; }
}
function showSuggest(items) {
  const dd = $('#suggestDropdown');
  if (!dd) return;
  if (!items || !items.length) { hideSuggest(); return; }
  discoverSuggestData = items;
  discoverSuggestVisible = true;
  discoverSuggestIndex = -1;
  dd.innerHTML = items.map((s, i) => {
    const icon = s.type === 'artist' ? '艺' : s.type === 'album' ? '专' : '曲';
    const sourceName = discoverSourceLabel(s.source, s.source !== 'apple_music');
    const sub = s.type === 'artist' ? sourceName
      : s.type === 'album' ? [s.artist, sourceName].filter(Boolean).join(' · ')
      : [s.artist, s.album, sourceName].filter(Boolean).join(' · ');
    return `<div class="suggest-item${i === discoverSuggestIndex ? ' active' : ''}" data-suggest-index="${i}" data-suggest-type="${s.type}" data-suggest-id="${esc(s.id || '')}" data-suggest-source="${esc(s.source || '')}" data-suggest-name="${esc(s.name || s.title || '')}"><span class="suggest-icon ${s.type}">${icon}</span><div class="suggest-text"><div class="suggest-name">${esc(s.name || s.title || '')}</div><div class="suggest-sub">${esc(sub)}</div></div><span class="suggest-badge ${s.type}">${s.type === 'artist' ? '艺人' : s.type === 'album' ? '专辑' : '单曲'}</span></div>`;
  }).join('');
  dd.classList.remove('hidden');
  dd.querySelectorAll('.suggest-item').forEach(el => {
    el.onclick = () => {
      const idx = parseInt(el.dataset.suggestIndex);
      const item = discoverSuggestData[idx];
      if (!item) return;
      const input = $('#discoverSearch');
      if (input) input.value = item.name || item.title || '';
      hideSuggest();
      loadDiscover();
    };
  });
}
let suggestSeq = 0;
async function fetchSuggest(q) {
  if (!q || q.length < 1) { hideSuggest(); return; }
  const seq = ++suggestSeq;
  try {
    const data = await fetchJsonWithTimeout(`/api/search-suggest?q=${encodeURIComponent(q)}&limit=5`, 4000);
    if (seq !== suggestSeq) return;
    if (data.ok && data.suggestions && data.suggestions.length) showSuggest(data.suggestions);
    else hideSuggest();
  } catch {
    if (seq === suggestSeq) hideSuggest();
  }
}
function setupSuggestInput() {
  const input = $('#discoverSearch');
  if (!input) return;
  input.addEventListener('input', () => {
    const q = input.value.trim();
    clearTimeout(discoverSuggestTimer);
    if (q.length < 1) { hideSuggest(); return; }
    discoverSuggestTimer = setTimeout(() => fetchSuggest(q), 200);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      if (discoverSuggestVisible && discoverSuggestData && discoverSuggestIndex >= 0) {
        const item = discoverSuggestData[discoverSuggestIndex];
        if (item) input.value = item.name || item.title || '';
      }
      hideSuggest();
      loadDiscover();
      return;
    }
    if (!discoverSuggestVisible || !discoverSuggestData) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      discoverSuggestIndex = Math.min(discoverSuggestIndex + 1, discoverSuggestData.length - 1);
      updateSuggestActive();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      discoverSuggestIndex = Math.max(discoverSuggestIndex - 1, -1);
      updateSuggestActive();
    } else if (e.key === 'Escape') {
      hideSuggest();
    }
  });
  input.addEventListener('blur', () => { setTimeout(hideSuggest, 200); });
}
function updateSuggestActive() {
  const dd = $('#suggestDropdown');
  if (!dd) return;
  dd.querySelectorAll('.suggest-item').forEach((el, i) => {
    el.classList.toggle('active', i === discoverSuggestIndex);
  });
  if (discoverSuggestIndex >= 0) {
    const active = dd.querySelector('.suggest-item.active');
    if (active) active.scrollIntoView({ block: 'nearest' });
  }
}
async function loadDiscover() {
  const q = ($('#discoverSearch')?.value || '').trim();
  if (q.length < 2 || discoverBusy) return;
  discoverBusy = true;
  discoverExact = !!$('#discoverExact')?.checked;
  discoverLimits = discoverLimitDefaults(24);
  discoverLoadingMore = null;
  discoverView = 'search';
  discoverDetail = null;
  discoverSongDetail = null;
  discoverArtistDetail = null;
  DISCOVER = discoverEmptyPayload({ query:q, exact:discoverExact });
  DISCOVER_ARTISTS = discoverSourceBuckets();
  DISCOVER_TRACKS = discoverSourceBuckets();
  hideSuggest();
  $('#discoverSearchBtn')?.classList.add('loading');
  if ($('#discoverSearchBtn')) {
    $('#discoverSearchBtn').textContent = '搜索中';
    $('#discoverSearchBtn').disabled = true;
  }
  renderDiscover();
  const exactParam = discoverExact ? '&exact=1' : '';
  const mergeAlbums = (source, data) => {
    if (data?.ok === false) return;
    DISCOVER = { ...(DISCOVER || {}), ok:true, query:data?.query || q, exact:discoverExact };
    setDiscoverAlbums(source, discoverResponseItems(data, source));
    setDiscoverError(source, data);
    renderDiscover();
  };
  const albumRequests = DISCOVER_SOURCE_KEYS.map(source => {
    const extra = discoverSearchParams(source);
    const suffix = extra ? `&${extra}` : '';
    return fetchJsonWithTimeout(`/api/album-search?q=${encodeURIComponent(q)}&limit=24&source=${encodeURIComponent(source)}${exactParam}${suffix}`, DISCOVER_FETCH_TIMEOUT_MS).then(data => mergeAlbums(source, data));
  });
  const artistExtra = discoverSearchParams('all');
  const artistSuffix = artistExtra ? `&${artistExtra}` : '';
  const artistResult = fetchJsonWithTimeout(`/api/artist-search?q=${encodeURIComponent(q)}&limit=5${artistSuffix}`, DISCOVER_FETCH_TIMEOUT_MS).catch(() => discoverEmptyPayload({ ok:false }));
  const trackExtra = discoverSearchParams('all');
  const trackSuffix = trackExtra ? `&${trackExtra}` : '';
  const trackResult = fetchJsonWithTimeout(`/api/track-search?q=${encodeURIComponent(q)}&limit=10${trackSuffix}`, DISCOVER_FETCH_TIMEOUT_MS).catch(() => discoverEmptyPayload({ ok:false }));
  try {
    const results = await Promise.allSettled([...albumRequests, artistResult, trackResult]);
    const artists = results[albumRequests.length].status === 'fulfilled' ? results[albumRequests.length].value : discoverEmptyPayload({ ok:false });
    const tracks = results[albumRequests.length + 1].status === 'fulfilled' ? results[albumRequests.length + 1].value : discoverEmptyPayload({ ok:false });
    DISCOVER_ARTISTS = discoverSourceBuckets();
    DISCOVER_TRACKS = discoverSourceBuckets();
    DISCOVER_SOURCE_KEYS.forEach(source => {
      DISCOVER_ARTISTS[source] = discoverResponseItems(artists, source);
      DISCOVER_TRACKS[source] = discoverResponseItems(tracks, source);
    });
    if (!discoverHasAnyAlbums() && results.slice(0, albumRequests.length).every(result => result.status === 'rejected')) {
      const failed = results.find(result => result.status === 'rejected');
      throw new Error(failed?.reason?.message || '搜索失败');
    }
  } catch (e) {
    DISCOVER = discoverEmptyPayload({ ok:false, error:e.message });
    DISCOVER_ARTISTS = null;
    DISCOVER_TRACKS = null;
  } finally {
    discoverBusy = false;
    $('#discoverSearchBtn')?.classList.remove('loading');
    if ($('#discoverSearchBtn')) {
      $('#discoverSearchBtn').textContent = '搜索';
      $('#discoverSearchBtn').disabled = false;
    }
    renderDiscover();
  }
}
async function loadMoreDiscover(source) {
  const q = ($('#discoverSearch')?.value || '').trim();
  if (!DISCOVER || !q || discoverBusy || discoverLoadingMore || !DISCOVER_SOURCE_KEYS.includes(source)) return;
  discoverExact = !!(DISCOVER?.exact || $('#discoverExact')?.checked);
  const prevAlbums = discoverAlbumsFor(source);
  const prevIds = new Set(prevAlbums.map(a => `${a?.source || ''}:${a?.id || ''}`));
  const nextLimit = Math.min((discoverLimits[source] || DISCOVER_PAGE_SIZE) + DISCOVER_PAGE_SIZE, 100);
  discoverLoadingMore = source;
  const moreBtn = $(`[data-discover-more-source="${source}"]`);
  if (moreBtn) { moreBtn.disabled = true; moreBtn.textContent = '正在加载更多…'; }
  try {
    const exactParam = discoverExact ? '&exact=1' : '';
    const extra = discoverSearchParams(source);
    const suffix = extra ? `&${extra}` : '';
    const data = await fetchJsonWithTimeout(`/api/album-search?q=${encodeURIComponent(q)}&limit=${nextLimit}&source=${encodeURIComponent(source)}${exactParam}${suffix}`, DISCOVER_FETCH_TIMEOUT_MS);
    if (data.ok === false) throw new Error(data.error || '加载更多失败');
    const nextAlbums = discoverResponseItems(data, source);
    if (nextAlbums.length > 0) {
      DISCOVER = { ...DISCOVER, ok: data.ok, query: data.query || DISCOVER.query };
      setDiscoverAlbums(source, nextAlbums);
      setDiscoverError(source, data);
      discoverLimits[source] = nextLimit;
      const scroller = $('#discoverGrid .discover-album-scroll');
      if (scroller && discoverView === 'search' && discoverSource === source) {
        const added = nextAlbums.filter(a => !prevIds.has(`${a?.source || ''}:${a?.id || ''}`));
        if (added.length) {
          scroller.insertAdjacentHTML('beforeend', added.map(discoverAlbumCard).join(''));
          const countEl = $('#discoverAlbumsCount');
          if (countEl) countEl.textContent = String(nextAlbums.length);
          bindDiscoverClicks();
        }
        const pager = $('#discoverGrid .discover-pager');
        const stillMore = nextAlbums.length >= nextLimit && nextLimit < 72;
        if (pager && !stillMore) pager.remove();
      } else {
        renderDiscover();
      }
    }
  } catch (e) {
    $('#discoverStatus').innerHTML = `<div class="alert">加载更多失败：${esc(e.message)}</div>`;
  } finally {
    discoverLoadingMore = null;
    const btnAfter = $(`[data-discover-more-source="${source}"]`);
    if (btnAfter) { btnAfter.disabled = false; btnAfter.textContent = '加载更多专辑'; }
  }
}

function openDiscoverSongDetail(index) {
  const track = (DISCOVER_TRACKS?.[discoverSource] || [])[index];
  if (!track) return;
  discoverSongDetail = track;
  discoverArtistDetail = null;
  discoverDetail = null;
  discoverView = 'song';
  renderDiscover();
}
function openDiscoverArtistDetail(index) {
  const artist = (DISCOVER_ARTISTS?.[discoverSource] || [])[index];
  if (!artist) return;
  discoverArtistDetail = artist;
  discoverSongDetail = null;
  discoverDetail = null;
  discoverView = 'artist';
  renderDiscover();
}
function renderDiscoverSongDetail(track) {
  const meta = [track.artist, track.album, track.duration ? fmtDuration(track.duration) : '', track.quality].filter(Boolean).join(' · ');
  const badges = `${track.quality ? `<span class="badge ok">${esc(track.quality)}</span>` : ''}${track.explicit ? '<span class="badge warn">Explicit</span>' : ''}${track.isrc ? `<span class="badge">ISRC ${esc(track.isrc)}</span>` : ''}`;
  const metrics = `<div class="detail-metric"><span>时长</span><b>${esc(track.duration ? fmtDuration(track.duration) : '未知')}</b></div><div class="detail-metric"><span>音质</span><b>${esc(track.quality || '未知')}</b></div><div class="detail-metric"><span>专辑</span><b>${esc(track.album || '未知')}</b></div><div class="detail-metric"><span>艺人</span><b>${esc(track.artist || '未知')}</b></div>`;
  const dlDisabled = maintenanceBlocksDownloads() ? 'disabled' : '';
  const dlBtn = `<button class="search-btn detail-download-btn" type="button" data-discover-track-download-source="${esc(track.source || '')}" data-discover-track-download-url="${esc(track.url || '')}" data-discover-track-download-title="${esc(track.title || '')}" data-discover-track-download-artist="${esc(track.artist || '')}" data-discover-track-download-raw-artist="${esc(track.rawArtist || track.artist || '')}" data-discover-track-download-album="${esc(track.album || '')}" data-discover-track-download-album-artist="${esc(track.artist || '')}" data-discover-track-download-raw-album-artist="${esc(track.rawArtist || track.artist || '')}" data-discover-track-download-album-id="${esc(track.albumId || '')}" data-discover-track-download-storefront="${esc(track.storefront || DISCOVER_APPLE_STOREFRONT)}" data-discover-track-download-language="${esc(DISCOVER_APPLE_LANGUAGE)}" ${dlDisabled}>${maintenanceBlocksDownloads() ? '维护暂停' : '下载这首歌'}</button>`;
  const albumBtn = track.albumId ? `<button class="ghost-small" type="button" data-discover-detail-source="${esc(track.source || '')}" data-discover-detail-id="${esc(track.albumId)}" data-storefront="${esc(track.storefront || 'us')}">查看所属专辑</button>` : '';
  return `${navCrumbs(track.title || '单曲详情', meta)}${albumDetailHero(track.coverUrl || '', '♪', 'Single', track.title || '未知单曲', meta, badges, metrics)}<div class="detail-actions-row">${dlBtn}${albumBtn}</div><p class="empty subtle">下载单曲将通过现有下载通道提交，任务状态会在“任务”页更新。</p>`;
}
function renderDiscoverArtistDetail(artist) {
  const albums = (artist.albums || []).slice(0, 6);
  const albumCount = artist.albumCount || albums.length;
  const meta = [albumCount ? `${albumCount} 张专辑` : '', artist.genre].filter(Boolean).join(' · ');
  const metrics = `<div class="detail-metric"><span>专辑</span><b>${esc(albumCount ? `${albumCount} 张` : '未知')}</b></div><div class="detail-metric"><span>风格</span><b>${esc(artist.genre || '未知')}</b></div>`;
  const dlBtn = (artist.source === 'apple_music' && artist.url) ? `<button class="search-btn artist-download-btn" type="button" data-discover-download-source="${esc(artist.source || '')}" data-discover-url="${esc(artist.url || '')}" data-discover-title="${esc(artist.name || '')}" data-discover-artist="${esc(artist.name || '')}" data-discover-raw-artist="${esc(artist.rawName || artist.name || '')}" data-discover-storefront="${esc(artist.storefront || DISCOVER_APPLE_STOREFRONT)}" data-discover-language="${esc(DISCOVER_APPLE_LANGUAGE)}" ${maintenanceBlocksDownloads() ? 'disabled' : ''}>${maintenanceBlocksDownloads() ? '维护暂停' : '一键下载该歌手'}</button>` : '';
  return `${navCrumbs(artist.name || '艺人详情', meta)}${albumDetailHero(artist.coverUrl || '', '♪', 'Artist', artist.name || '未知艺人', meta, '', metrics)}<div class="detail-actions-row">${dlBtn}</div><section class="discover-section"><div class="discover-section-label">Albums <span class="discover-section-count">${albums.length}</span></div>${albums.length ? `<div class="album-grid">${albums.map(discoverAlbumCard).join('')}</div>` : '<div class="empty">暂无专辑。</div>'}</section>`;
}
async function openDiscoverDetail(source, id, storefront='us') {
  if (!source || !id) return;
  discoverView = 'detail';
  discoverDetail = { album:{ title:'读取中', source }, songs:[] };
  renderDiscover();
  try {
    discoverDetail = await fetchJsonWithTimeout(`/api/album-detail?source=${encodeURIComponent(source)}&id=${encodeURIComponent(id)}&storefront=${encodeURIComponent(storefront || 'us')}`, DISCOVER_FETCH_TIMEOUT_MS);
  } catch (e) {
    discoverDetail = { ok:false, album:{ title:'详情读取失败', source }, songs:[], error:e.message };
  }
  renderDiscover();
}
async function pollDownloadJobStatus(job) {
  const started = Date.now();
  let unknownCount = 0;
  while (Date.now() - started < 120000) {
    await new Promise(r => setTimeout(r, 3000));
    let st;
    try { st = await fetchJsonWithTimeout(`/api/album-download-status?job=${encodeURIComponent(job)}`, 10000); } catch (e) { continue; }
    if (!st || !st.ok) continue;
    if (st.status === 'failed') {
      const el = $('#discoverStatus');
      if (el) el.innerHTML = `<div class="alert">下载未生成任务：${esc(st.error || '未知原因').replace(/\n/g, '<br>')}</div>`;
      showQueueToast('下载失败：未生成任务');
      if (removeOptimisticTask(optimisticTaskIdForJob(job))) renderTasksOnly();
      return;
    }
    if (st.status === 'done') {
      loadFastTasks();
      nextStatusAt = 0;
      if (!statusStreamReady) scheduleNext(250);
      else loadStatus(false);
      return;
    }
    if (st.status === 'unknown') {
      unknownCount += 1;
      if (unknownCount >= 6) return;
    } else {
      unknownCount = 0;
    }
  }
}
async function submitDiscoverDownload(source, url, title, artist, forceDownload=false, extraPayload=null, btn=null) {
  if (!source || !url) return;
  if (btn) {
    if (btn.disabled) return;
    btn.disabled = true;
    btn.classList.add('loading');
  }
  const prevText = btn ? btn.textContent : '';
  if (btn) btn.textContent = '提交中…';
  const payload = { source, url, title, artist, ...(extraPayload || {}) };
  if (forceDownload) payload.force_download = true;
  try {
    const result = await fetchJsonWithTimeout('/api/album-download', 60000, { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify(payload) });
    if (result.ok) {
      const isAlreadyUploaded = result.status === 'already_uploaded'
        || result.already_uploaded
        || result.already_in_library
        || (result.enqueued === false);
      if (isAlreadyUploaded) {
        showQueueToast('已在库中，无需重复下载');
      } else {
        showQueueToast('已加入队列');
        // Show the new task in the task list immediately (optimistic row);
        // the fast watch / poll then confirms it with the real task row.
        if (result.pending_task && addOptimisticTask(result.pending_task)) renderTasksOnly();
        startFastTasksWatch(150);
        nextStatusAt = 0;
        if (!statusStreamReady) scheduleNext(1000);
      }
      if (result.job) pollDownloadJobStatus(result.job);
      $('#discoverStatus').innerHTML = isAlreadyUploaded
        ? `<div class="empty subtle">已在库中：${esc(title || url)}。该内容已上传，无需重复下载。</div>`
        : `<div class="empty subtle">已提交下载任务：${esc(title || url)}。任务状态会在"任务"页更新。</div>`;
    } else {
      $('#discoverStatus').innerHTML = `<div class="alert">提交失败：${esc(result.error || '未知错误')}</div>`;
    }
  } catch (e) {
    $('#discoverStatus').innerHTML = `<div class="alert">提交失败：${esc(e.message)}</div>`;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.classList.remove('loading');
      btn.textContent = prevText;
    }
  }
}
function bindDiscoverTabs() {
  $$('#discoverSourceTabs .discover-tab').forEach(btn => {
    btn.onclick = () => { discoverSource = btn.dataset.discoverSource; renderDiscover(); };
  });
}
function bindDiscoverClicks() {
  // Album scroll arrows + incremental infinite scroll
  $$('.discover-album-wrap').forEach(wrap => {
    const scroller = wrap.querySelector('.discover-album-scroll');
    const left = wrap.querySelector('.scroll-left');
    const right = wrap.querySelector('.scroll-right');
    if (!scroller) return;
    if (scroller.dataset.scrollBound !== '1') {
      scroller.dataset.scrollBound = '1';
      const step = () => Math.max(180, scroller.clientWidth * 0.6);
      const updateArrows = () => {
        const sl = scroller.scrollLeft, max = scroller.scrollWidth - scroller.clientWidth;
        if (left) left.classList.toggle('hidden-arrow', sl < 4);
        if (right) right.classList.toggle('hidden-arrow', sl >= max - 4);
        if (max > 0 && sl >= max - 200 && !discoverLoadingMore) {
          const src = discoverSource;
          const albums = discoverAlbumsFor(src);
          const limit = discoverLimits[src] || DISCOVER_PAGE_SIZE;
          if (albums.length >= limit && limit < 72) {
            loadMoreDiscover(src);
          }
        }
      };
      if (left) left.onclick = () => { scroller.scrollBy({ left: -step(), behavior: 'smooth' }); };
      if (right) right.onclick = () => { scroller.scrollBy({ left: step(), behavior: 'smooth' }); };
      scroller.addEventListener('scroll', updateArrows, { passive: true });
      updateArrows();
    }
  });
  $$('[data-discover-more-source]').forEach(btn => btn.onclick = () => loadMoreDiscover(btn.dataset.discoverMoreSource));
  $$('[data-discover-detail-source]').forEach(btn => btn.onclick = () => openDiscoverDetail(btn.dataset.discoverDetailSource, btn.dataset.discoverDetailId, btn.dataset.storefront));
  $$('[data-discover-song-index]').forEach(el => el.onclick = () => openDiscoverSongDetail(Number(el.dataset.discoverSongIndex)));
  $$('[data-discover-artist-index]').forEach(el => el.onclick = (e) => { if (e.target.closest('[data-discover-download-source]')) return; openDiscoverArtistDetail(Number(el.dataset.discoverArtistIndex)); });
  $$('[data-discover-download-source]').forEach(btn => btn.onclick = () => submitDiscoverDownload(btn.dataset.discoverDownloadSource, btn.dataset.discoverUrl, btn.dataset.discoverTitle, btn.dataset.discoverArtist, btn.dataset.discoverForce === '1', { album: btn.dataset.discoverAlbum || '', album_artist: btn.dataset.discoverAlbumArtist || '', raw_artist: btn.dataset.discoverRawArtist || '', raw_album_artist: btn.dataset.discoverRawAlbumArtist || '', album_id: btn.dataset.discoverAlbumId || '', storefront: btn.dataset.discoverStorefront || '', language: btn.dataset.discoverLanguage || '' }, btn));
  $$('[data-discover-track-download-source]').forEach(btn => btn.onclick = () => submitDiscoverTrackDownload(btn.dataset.discoverTrackDownloadSource, btn.dataset.discoverTrackDownloadUrl, btn.dataset.discoverTrackDownloadTitle, btn.dataset.discoverTrackDownloadArtist, btn.dataset.discoverTrackDownloadAlbum, btn.dataset.discoverTrackDownloadAlbumArtist, btn.dataset.discoverTrackDownloadAlbumId, btn.dataset.discoverTrackDownloadStorefront, btn.dataset.discoverTrackDownloadLanguage, btn, btn.dataset.discoverTrackDownloadRawArtist || '', btn.dataset.discoverTrackDownloadRawAlbumArtist || ''));
  $$('#discoverDetail .nav-back').forEach(btn => btn.onclick = () => { discoverDetail = null; discoverSongDetail = null; discoverArtistDetail = null; discoverView = 'search'; renderDiscover(); });
}

function renderHeader() {
  const b = DATA?.business;
  const bot = b?.services?.bot || 'unknown';
  const username = AUTH_USER?.username || '';
  const am = ACCOUNT_HEALTH?.accounts?.apple_music;
  const regions = (am?.regions || []).join('/');
  const webdavErr = b?.resources?.disk_webdav?.error;
  const sig = `${DATA?.generated_at || ''}|${DATA?.ok}|${DATA?.collector_error || ''}|${bot}|${username}|${regions}|${webdavErr || ''}`;
  if (sig === lastHeaderSig) return;
  lastHeaderSig = sig;
  $('#subtitle').textContent = `音乐下载、服务器资源与播放库状态 · 更新 ${fmtTime(DATA?.generated_at)}`;
  if ($('#botPill')) $('#botPill').textContent = `Bot ${bot}`;
  const avatar = $('#userAvatar');
  if (avatar) {
    avatar.textContent = username ? username.slice(0, 1).toUpperCase() : '?';
    avatar.title = username || '未登录';
  }
  const mountEl = $('#sideMountStatus');
  if (mountEl) {
    mountEl.innerHTML = `<span class="pulse"></span>${esc(webdavErr ? '云盘 FutureEcho · 异常' : '云盘 FutureEcho · 已挂载')}`;
  }
  const regionEl = $('#sideRegionStatus');
  if (regionEl) {
    const rText = regions ? `Apple Music · ${regions} 区` : (am?.status ? `Apple Music · ${am.status}` : 'Apple Music · 检测中');
    regionEl.innerHTML = `<span class="pulse"></span>${esc(rText)}`;
  }
  $('#alert').classList.toggle('hidden', DATA?.ok !== false);
  if (DATA?.ok === false) $('#alert').textContent = '采集异常，当前展示可能是缓存数据：' + (DATA.collector_error || '未知错误');
}
function renderOverviewCards() {
  if ($('#overview')?.classList.contains('hidden')) return;
  const activeGroups = activeTaskGroups();
  const s = localResourceState();
  const sig = `${s.services.bot || ''}|${s.host.uptime || ''}|${s.cpuPct}|${(s.loadavg || []).join(',')}|${s.memory.used_pct}|${s.memory.available}|${s.diskRoot.used_pct}|${s.diskRoot.free}|${s.diskWebdav.error || ''}|${s.diskWebdav.used_pct}|${s.diskWebdav.used}|${s.net.rx_bps}|${s.net.tx_bps}|${activeGroups.length}`;
  if (sig === lastCardsSig) return;
  lastCardsSig = sig;
  $('#cards').innerHTML = [
    card('Bot 状态', s.services.bot || '未知', s.host.uptime || ''),
    card('本机 CPU', fmtPct(s.cpuPct), `Load ${(s.loadavg || []).join(' / ') || '未知'}`),
    card('本机内存', fmtPct(s.memory.used_pct), `可用 ${fmtBytes(s.memory.available || 0)}`),
    card('本机根盘', fmtPct(s.diskRoot.used_pct), `可用 ${fmtBytes(s.diskRoot.free || 0)}`),
    card('WebDAV', (s.diskWebdav.error ? '异常' : '已挂载'), s.diskWebdav.error || `占用 ${fmtPct(s.diskWebdav.used_pct)} · ${fmtBytes(s.diskWebdav.used || 0)}`),
    card('网络吞吐', `${fmtRate(s.net.rx_bps)} ↓`, `${fmtRate(s.net.tx_bps)} ↑ · ${activeGroups.length} 个活跃任务`),
  ].join('');
}
function renderActiveTasks() {
  if ($('#overview')?.classList.contains('hidden')) return;
  const activeGroups = activeTaskGroups();
  renderTaskListWithMotion('#activeTasks', activeGroups, '<div class="empty">当前没有运行中的任务。</div>');
}
function renderServers() {
  const overviewVisible = !$('#overview')?.classList.contains('hidden');
  const serversVisible = !$('#servers')?.classList.contains('hidden');
  if (!overviewVisible && !serversVisible) return;
  const s = localResourceState();
  const sig = `${s.host.hostname || ''}|${s.services.bot || ''}|${s.cpuPct}|${s.memory.used_pct}|${s.diskRoot.used_pct}|${s.net.rx_bps}|${s.net.tx_bps}|${s.generatedAt || ''}`;
  const serverHtml = fallbackServerCards();
  const home = $('#homeServers');
  if (home && overviewVisible && sig !== lastHomeServersSig) {
    lastHomeServersSig = sig;
    home.innerHTML = serverHtml;
  }
  if (!serversVisible) return;
  if ($('#systemStatus')) {
    $('#systemStatus').innerHTML = [
      card('Bot 状态', s.services.bot || '未知', s.host.uptime || ''),
      card('主机名', s.host.hostname || '本机', s.host.os || ''),
      card('本机负载', (s.loadavg || []).join(' / ') || '未知', `CPU ${fmtPct(s.cpuPct)} · 内存 ${fmtPct(s.memory.used_pct)}`),
      card('根盘', fmtPct(s.diskRoot.used_pct), `可用 ${fmtBytes(s.diskRoot.free || 0)}`),
      card('WebDAV', s.diskWebdav.error ? '异常' : '已挂载', s.diskWebdav.error || `占用 ${fmtPct(s.diskWebdav.used_pct)} · ${fmtBytes(s.diskWebdav.used || 0)}`),
      card('网络吞吐', `${fmtRate(s.net.rx_bps)} ↓`, `${fmtRate(s.net.tx_bps)} ↑`),
    ].join('');
  }
  if ($('#serverGrid')) $('#serverGrid').innerHTML = serverHtml;
}
function renderTasks() {
  const q = ($('#taskSearch')?.value || '').trim().toLowerCase();
  if (q !== lastTasksQuery) {
    lastTasksQuery = q;
    tasksDisplayLimit = 40;
  }
  const all = [...visibleOptimisticTasks(), ...(DATA?.business?.tasks?.active || []), ...(DATA?.business?.tasks?.recent || [])];
  const seen = new Set();
  const uniq = all.filter(t => {
    if (seen.has(t.task_id)) return false;
    seen.add(t.task_id);
    if (!q) return true;
    return [t.artist, t.album, t.title, t.display_name, t.display_type, t.requester, t.status, t.source_type, t.storefront, t.source_url, t.song_id, t.task_id, t.request_id].some(v => v && String(v).toLowerCase().includes(q));
  });
  const shown = uniq.slice(0, tasksDisplayLimit);
  renderTaskListWithMotion('#allTasks', shown, '<div class="empty">没有匹配的任务。</div>');
  const root = $('#allTasks');
  if (root && uniq.length > shown.length) {
    const remaining = uniq.length - shown.length;
    let pager = $('#tasksPager');
    if (!pager) {
      pager = document.createElement('div');
      pager.id = 'tasksPager';
      pager.className = 'tasks-pager';
      root.parentElement?.appendChild(pager);
    }
    pager.innerHTML = `<button id="tasksLoadMoreBtn" class="discover-more-btn" type="button">显示更多（剩余 ${remaining} 条）</button>`;
    const btn = $('#tasksLoadMoreBtn');
    if (btn) btn.onclick = () => { tasksDisplayLimit += 40; renderTasks(); };
  } else {
    $('#tasksPager')?.remove();
  }
}
function renderAlbums() {
  const albums = filteredDownloadAlbums();
  const summary = $('#downloadSummary');
  const grid = $('#downloadGrid') || $('#albumGrid');
  if (!grid) return;
  const groups = downloadArtistGroups(albums);
  const trackCount = albums.reduce((sum, album) => sum + Number(album.tracks || 0), 0);
  if (summary) {
    summary.innerHTML = [
      card('待上传艺人', groups.length, '来自 webdev'),
      card('待上传专辑', albums.length, '当前待上传'),
      card('待上传曲目', trackCount, 'webdev 文件'),
    ].join('');
  }
  if (renderDownloadDetail(albums)) return;
  grid.className = 'artist-grid download-library';
  grid.innerHTML = groups.length
    ? groups.map(downloadArtistItem).join('')
    : '<div class="empty">没有匹配的 webdev 待上传专辑。</div>';
  bindDownloadClicks();
}

function bindNavClicks() {
  $$('[data-nav-artist]').forEach(el => el.onclick = () => openNavArtist(el.dataset.navArtist));
  $$('[data-nav-album]').forEach(el => el.onclick = () => openNavAlbum(el.dataset.navAlbum));
  $$('.nav-back').forEach(el => el.onclick = () => navBack());
}
function navCrumbs(title, subtitle='') {
  return `<div class="crumbs"><button class="ghost-small nav-back" type="button">返回</button><div><b>${esc(title)}</b>${subtitle ? `<span>${esc(subtitle)}</span>` : ''}</div></div>`;
}
function renderNavDetail() {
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

function renderFutureEchoPane(tab) {
  if (!NAVI) return;
  if (tab === 'albums' && navDirtyTabs.albums) {
    const albums = NAVI.albums || [];
    $('#navAlbums').innerHTML = albums.length ? albums.map(navAlbumItem).join('') : '<div class="empty">没有找到匹配专辑。</div>';
    navDirtyTabs.albums = false;
  } else if (tab === 'songs' && navDirtyTabs.songs) {
    const songs = NAVI.songs || [];
    $('#navSongs').innerHTML = songs.length ? songs.map(navSongItem).join('') : '<div class="empty">没有找到匹配歌曲。</div>';
    navDirtyTabs.songs = false;
  } else if (tab === 'artists' && navDirtyTabs.artists) {
    const artists = NAVI.artists || [];
    $('#navArtists').innerHTML = artists.length ? artists.map(navArtistItem).join('') : '<div class="empty">没有找到匹配艺人。</div>';
    navDirtyTabs.artists = false;
  }
}

function renderFutureEcho() {
  const status = $('#navStatus');
  if (!$('#navSummary')) return;
  if (!NAVI) {
    $('#navSummary').innerHTML = [card('FutureEcho', '读取中', '正在连接播放器曲库'), card('艺人', '?', ''), card('专辑', '?', ''), card('歌曲', '?', '')].join('');
    status.innerHTML = '<div class="empty">输入关键词可以搜索艺人、专辑或歌曲。</div>';
    return;
  }
  const summary = NAVI.summary || {};
  $('#navSummary').innerHTML = [
    card('连接状态', NAVI.ok ? '正常' : '异常', NAVI.server?.server_version || NAVI.error || ''),
    card('歌曲总数', summary.songs ?? '统计中', summary.stats_generated_at ? `统计：${fmtTime(summary.stats_generated_at)}` : '等待统计'),
    card('专辑总数', summary.albums ?? '统计中', summary.stats_stale ? '缓存统计' : 'FutureEcho 已扫描'),
    card('艺人总数', summary.artists ?? '?', 'FutureEcho 已扫描'),
  ].join('');
  const searchingHint = navSearching ? '<div class="empty subtle search-loading"><span class="tiny-spinner"></span>正在搜索，先保留当前结果…</div>' : '';
  status.innerHTML = searchingHint || (NAVI.ok ? (NAVI.mode === 'search' ? '<div class="empty subtle">点击艺人查看专辑；点击专辑查看歌曲。歌曲仅展示信息，不提供播放。</div>' : '<div class="empty subtle">输入关键词进行完整搜索。默认展示最新入库样本。</div>') : `<div class="alert">FutureEcho 读取异常：${esc(NAVI.error || '未知错误')}</div>`);
  $$('.nav-pane').forEach(el => el.classList.add('hidden'));
  if (navView === 'search') {
    renderFutureEchoPane(navTab);
    const pane = navTab === 'songs' ? '#navSongs' : (navTab === 'albums' ? '#navAlbums' : '#navArtists');
    $(pane)?.classList.remove('hidden');
  }
  $('#navDetail')?.classList.toggle('hidden', navView === 'search');
  $$('[data-nav-tab]').forEach(btn => btn.classList.toggle('active', btn.dataset.navTab === navTab));
  renderNavDetail();
  bindNavClicks();
}

function renderProblems() {
  const tasks = DATA?.business?.tasks || {};
  const problems = [...(tasks.stuck || []), ...(tasks.failed || []).slice(0,20)];
  renderTaskListWithMotion('#problemTasks', problems, '<div class="empty">没有卡住任务，最近失败列表为空。</div>');
}
function renderConstruction() {
  const reason = $('#maintenanceReason');
  if (reason) reason.textContent = maintenanceDownloadLabel();
  const btn = $('#maintenanceRefresh');
  if (btn) btn.textContent = '刷新状态';
}
function renderMaintenance() {
  renderConstruction();
  const panel = $('#maintenancePanel');
  if (!panel) return;
  const admin = AUTH_USER?.role === 'admin';
  panel.classList.toggle('hidden', !admin);
  if (!admin) return;
  const enabled = !!MAINTENANCE?.enabled;
  $('#maintenanceStatus').innerHTML = MAINTENANCE
    ? `<div class="empty subtle">当前状态：${enabled ? '维护暂停中' : '正常开放'}${MAINTENANCE.updated_by ? ` · 操作人 ${esc(MAINTENANCE.updated_by)}` : ''}${MAINTENANCE.updated_at ? ` · ${fmtTime(MAINTENANCE.updated_at)}` : ''}</div>`
    : '<div class="empty subtle">正在读取维护状态…</div>';
  const btn = $('#maintenanceToggle');
  if (btn) btn.textContent = enabled ? '恢复普通用户下载' : '暂停普通用户下载';
}
async function loadMaintenance() {
  if (!AUTH_USER) return false;
  const prevEnabled = !!MAINTENANCE?.enabled;
  try {
    MAINTENANCE = await fetchJsonWithTimeout('/api/maintenance', 8000);
    renderMaintenance();
    if (!$('#discover')?.classList.contains('hidden') && prevEnabled !== !!MAINTENANCE?.enabled) renderDiscover();
    return true;
  } catch(e) {
    MAINTENANCE = { ok:false, error:e.message };
    renderMaintenance();
    return false;
  }
}

async function toggleMaintenance() {
  if (AUTH_USER?.role !== 'admin') return;
  const btn = $('#maintenanceToggle');
  if (btn?.disabled) return;
  const enabled = !MAINTENANCE?.enabled;
  const reason = enabled ? '服务维护中，普通用户下载入口暂时关闭；管理员可继续提交和处理任务。' : '';
  if (btn) { btn.disabled = true; btn.textContent = '切换中…'; }
  try {
    MAINTENANCE = await fetchJsonWithTimeout('/api/maintenance', 10000, { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({enabled, reason}) });
  } catch(e) {
    MAINTENANCE = { ok:false, error:e.message, enabled: !enabled };
  } finally {
    if (btn) btn.disabled = false;
  }
  renderMaintenance();
  if (!$('#discover')?.classList.contains('hidden')) renderDiscover();
}

function musicAccountCard(platform, data) {
  const qobuz = platform === 'qobuz';
  const title = qobuz ? 'Qobuz' : 'Deezer';
  const desc = qobuz
    ? `邮箱：${esc(data?.email || '未配置')} · Token：${esc(data?.auth_token_masked || '未配置')}`
    : `ARL：${esc(data?.arl_masked || '未配置')}`;
  const body = qobuz
    ? `<label>邮箱<input id="musicAccountsQobuzEmail" value="${esc(data?.email || '')}" placeholder="Qobuz 邮箱" /></label>
       <label>App ID<input id="musicAccountsQobuzAppId" value="${esc(data?.app_id || '')}" placeholder="Qobuz App ID" /></label>
       <label>替换 Token<input id="musicAccountsQobuzToken" type="password" placeholder="留空则保持不变" /></label>
       <label>替换 Secrets<input id="musicAccountsQobuzSecrets" placeholder="逗号分隔，留空则保持不变" /></label>`
    : `<label>替换 ARL<input id="musicAccountsDeezerArl" type="password" placeholder="留空则保持不变" /></label>`;
  return `<div class="music-account-card"><div class="music-account-head"><h3>${title}</h3><p>${desc}</p></div><div class="music-account-form">${body}</div></div>`;
}

function musicAccountStatusHtml() {
  if (!MUSIC_ACCOUNTS) return '<div class="empty subtle">正在读取当前凭证配置…</div>';
  if (MUSIC_ACCOUNTS.ok === false && MUSIC_ACCOUNTS.error) return `<div class="alert">${esc(MUSIC_ACCOUNTS.error)}</div>`;
  const validation = MUSIC_ACCOUNTS.validation || {};
  const lines = [];
  if (MUSIC_ACCOUNTS.saved) lines.push('统一源已更新');
  if ('synced_qobuz' in MUSIC_ACCOUNTS) lines.push(`Qobuz 配置${MUSIC_ACCOUNTS.synced_qobuz ? '已同步' : '同步失败'}`);
  if ('synced_deezer' in MUSIC_ACCOUNTS) lines.push(`Deezer 配置${MUSIC_ACCOUNTS.synced_deezer ? '已同步' : '同步失败'}`);
  if (validation.qobuz) lines.push(`Qobuz 即时校验：${validation.qobuz.status}${validation.qobuz.detail ? ` · ${validation.qobuz.detail}` : ''}`);
  if (validation.deezer) lines.push(`Deezer 即时校验：${validation.deezer.status}${validation.deezer.detail ? ` · ${validation.deezer.detail}` : ''}`);
  return `<div class="empty subtle">${esc(lines.join(' ｜ ') || '保存后会自动同步到 qobuz.ini 与 streamrip 配置，并可立即刷新账号健康。')}</div>`;
}

function renderMusicAccounts() {
  const panel = $('#musicAccountsPanel');
  const status = $('#musicAccountsStatus');
  const grid = $('#musicAccountsGrid');
  if (!panel || !status || !grid) return;
  const admin = AUTH_USER?.role === 'admin';
  panel.classList.toggle('hidden', !admin);
  if (!admin) return;
  status.innerHTML = musicAccountStatusHtml();
  if (!MUSIC_ACCOUNTS) {
    grid.innerHTML = '';
    return;
  }
  grid.innerHTML = `${musicAccountCard('qobuz', MUSIC_ACCOUNTS.qobuz || {})}${musicAccountCard('deezer', MUSIC_ACCOUNTS.deezer || {})}<div class="music-account-actions"><button id="musicAccountsSave" class="search-btn" type="button">保存凭证</button></div>`;
  $('#musicAccountsSave')?.addEventListener('click', saveMusicAccounts);
}

async function loadMusicAccounts() {
  if (AUTH_USER?.role !== 'admin') {
    MUSIC_ACCOUNTS = null;
    renderMusicAccounts();
    return false;
  }
  try {
    MUSIC_ACCOUNTS = await fetchJsonWithTimeout('/api/music-accounts', 10000);
    renderMusicAccounts();
    return true;
  } catch (e) {
    MUSIC_ACCOUNTS = { ok:false, error:`读取凭证失败：${e.message}` };
    renderMusicAccounts();
    return false;
  }
}

async function saveMusicAccounts() {
  if (AUTH_USER?.role !== 'admin') return;
  const btn = $('#musicAccountsSave');
  if (btn?.disabled) return;
  if (btn) { btn.disabled = true; btn.textContent = '保存中…'; }
  const qobuzToken = ($('#musicAccountsQobuzToken')?.value || '').trim();
  const qobuzSecrets = ($('#musicAccountsQobuzSecrets')?.value || '').trim();
  const deezerArl = ($('#musicAccountsDeezerArl')?.value || '').trim();
  const payload = {
    qobuz: {
      email: ($('#musicAccountsQobuzEmail')?.value || '').trim(),
      app_id: ($('#musicAccountsQobuzAppId')?.value || '').trim(),
      replace_auth_token: !!qobuzToken,
      auth_token: qobuzToken,
      replace_secrets: !!qobuzSecrets,
      secrets: qobuzSecrets,
    },
    deezer: {
      replace_arl: !!deezerArl,
      arl: deezerArl,
    },
  };
  try {
    MUSIC_ACCOUNTS = await fetchJsonWithTimeout('/api/music-accounts', 60000, { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify(payload) });
    renderMusicAccounts();
    await loadAccountHealth(false);
  } catch (e) {
    MUSIC_ACCOUNTS = { ...(MUSIC_ACCOUNTS || {}), ok:false, error:`保存失败：${e.message}` };
    renderMusicAccounts();
  } finally {
    const saveBtn = $('#musicAccountsSave');
    if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = '保存凭证'; }
  }
}

function renderAll() {
  renderHeader();
  renderOverviewCards();
  renderAccountHealth();
  renderActiveTasks();
  if (!$('#tasks')?.classList.contains('hidden')) renderTasks();
  if (!$('#albums')?.classList.contains('hidden')) renderAlbums();
  if (!$('#servers')?.classList.contains('hidden')) { renderServers(); renderProblems(); }
  else renderServers();
  renderMaintenance();
  if (!$('#futureecho')?.classList.contains('hidden')) renderFutureEcho();
  if (!$('#discover')?.classList.contains('hidden')) renderDiscover();
}
function renderLiveOnly() {
  renderHeader();
  renderOverviewCards();
  renderServers();
}
function renderStatusOnly() {
  renderHeader();
  renderOverviewCards();
  renderActiveTasks();
  if (!$('#tasks')?.classList.contains('hidden')) renderTasks();
  if (!$('#albums')?.classList.contains('hidden')) renderAlbums();
  if (!$('#servers')?.classList.contains('hidden')) { renderServers(); renderProblems(); }
  renderMaintenance();
}

function mergeLive(live) {
  if (!DATA || !live?.ok) return;
  DATA.generated_at = live.generated_at || DATA.generated_at;
  DATA.monitor = { ...(DATA.monitor || {}), ...(live.monitor || {}) };
  if (DATA.business && live.business) {
    DATA.business.resources = live.business.resources || DATA.business.resources;
    DATA.business.services = { ...(DATA.business.services || {}), ...(live.business.services || {}) };
    DATA.business.host = { ...(DATA.business.host || {}), ...(live.business.host || {}) };
  }
  if (live.systems && DATA.beszel) {
    const old = DATA.beszel.systems || [];
    DATA.beszel.systems = live.systems.map(ns => {
      const prev = old.find(o => o.name && o.name === ns.name) || {};
      return { ...prev, ...ns, containers: [] };
    });
  }
}

function mergeTasksPayload(payload) {
  if (!DATA || !payload?.ok || !payload.tasks || typeof payload.tasks !== 'object') return false;
  if (!DATA.business) DATA.business = {};
  DATA.business.tasks = { ...(DATA.business.tasks || {}), ...payload.tasks };
  return true;
}

// Optimistic tasks: rows for jobs just submitted, shown in the task list
// immediately instead of waiting ~1 min for the next probe cycle. They live
// in a separate map (DATA gets wholesale-replaced by status polls), and are
// dropped once the real task row arrives or after 5 minutes.
const optimisticTasks = new Map(); // task_id -> {row, createdAt}
function optimisticTaskIdForJob(job) {
  const name = String(job || '');
  return 'queue-' + (name.endsWith('.json') ? name.slice(0, -5) : name);
}
function addOptimisticTask(row) {
  if (!row || typeof row !== 'object' || !row.task_id) return false;
  optimisticTasks.set(row.task_id, { row, createdAt: Date.now() });
  return true;
}
function removeOptimisticTask(taskId) {
  return optimisticTasks.delete(taskId);
}
function visibleOptimisticTasks() {
  if (!optimisticTasks.size) return [];
  const now = Date.now();
  const real = [...(DATA?.business?.tasks?.active || []), ...(DATA?.business?.tasks?.recent || [])];
  const out = [];
  for (const [taskId, entry] of [...optimisticTasks.entries()]) {
    if (now - entry.createdAt > 300000) { optimisticTasks.delete(taskId); continue; }
    const r = entry.row;
    const key = [r.title, r.artist, r.album].map(v => String(v || '').trim().toLowerCase()).join('|');
    const superseded = real.some(t => {
      if (!t || t.task_id === taskId) return false;
      const tk = [t.title, t.artist, t.album].map(v => String(v || '').trim().toLowerCase()).join('|');
      if (tk !== key) return false;
      const q = Number(t.queued_at || 0);
      const oq = Number(r.queued_at || 0);
      return !q || !oq || Math.abs(q - oq) <= 300;
    });
    if (superseded) { optimisticTasks.delete(taskId); continue; }
    out.push(r);
  }
  return out;
}

function renderTasksOnly() {
  renderOverviewCards();
  renderActiveTasks();
  if (!$('#tasks')?.classList.contains('hidden')) renderTasks();
  if (!$('#servers')?.classList.contains('hidden')) renderProblems();
}


async function openNavArtist(id) {
  if (!id) return;
  const seq = ++navRequestSeq;
  navStack.push({ view: navView, detail: navDetail, tab: navTab });
  navView = 'artist';
  navDetail = null;
  $('#navDetail').innerHTML = '<div class="empty">正在读取艺人专辑…</div>';
  $('#navDetail').classList.remove('hidden');
  $$('.nav-pane').forEach(el => el.classList.add('hidden'));
  try {
    const res = await fetchJsonWithTimeout(`/api/futureecho/artist?id=${encodeURIComponent(id)}`, NAVI_FETCH_TIMEOUT_MS);
    if (seq !== navRequestSeq) return;
    navDetail = res;
  } catch(e) {
    if (seq !== navRequestSeq) return;
    navDetail = { ok:false, error:e.message, artist:{name:'艺人详情'}, albums:[] };
  }
  renderFutureEcho();
}
async function openNavAlbum(id) {
  if (!id) return;
  const seq = ++navRequestSeq;
  navStack.push({ view: navView, detail: navDetail, tab: navTab });
  navView = 'album';
  navDetail = null;
  $('#navDetail').innerHTML = '<div class="empty">正在读取专辑歌曲…</div>';
  $('#navDetail').classList.remove('hidden');
  $$('.nav-pane').forEach(el => el.classList.add('hidden'));
  try {
    const res = await fetchJsonWithTimeout(`/api/futureecho/album?id=${encodeURIComponent(id)}`, NAVI_FETCH_TIMEOUT_MS);
    if (seq !== navRequestSeq) return;
    navDetail = res;
  } catch(e) {
    if (seq !== navRequestSeq) return;
    navDetail = { ok:false, error:e.message, album:{name:'专辑详情'}, songs:[] };
  }
  renderFutureEcho();
}
function navBack() {
  const prev = navStack.pop();
  if (prev) {
    navView = prev.view || 'search';
    navDetail = prev.detail || null;
    navTab = prev.tab || navTab;
  } else {
    navView = 'search';
    navDetail = null;
  }
  renderFutureEcho();
}

async function loadFutureEcho(force=false) {
  const q = ($('#navSearch')?.value || '').trim();
  const seq = ++navRequestSeq;
  if (navBusy && !force) return false;
  navBusy = true;
  navSearching = true;
  $('#navSearchBtn')?.classList.add('loading');
  if ($('#navSearchBtn')) {
    $('#navSearchBtn').textContent = '搜索中';
    $('#navSearchBtn').disabled = true;
  }
  renderFutureEcho();
  try {
    const url = '/api/futureecho' + (q ? `?q=${encodeURIComponent(q)}` : (force ? '?force=1' : ''));
    const next = await fetchJsonWithTimeout(url, NAVI_FETCH_TIMEOUT_MS);
    if (seq !== navRequestSeq) return false;
    NAVI = next;
    navDirtyTabs = { albums: true, songs: true, artists: true };
    navView = 'search';
    navDetail = null;
    navStack = [];
    if (q) navTab = 'artists';
    return true;
  } catch(e) {
    if (seq === navRequestSeq) NAVI = { ok:false, error:e.message, summary:{} };
    return false;
  } finally {
    if (seq === navRequestSeq) {
      navBusy = false;
      navSearching = false;
      $('#navSearchBtn')?.classList.remove('loading');
      if ($('#navSearchBtn')) {
        $('#navSearchBtn').textContent = '搜索';
        $('#navSearchBtn').disabled = false;
      }
      renderFutureEcho();
    }
  }
}
function debounce(fn, ms=450) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

async function loadStatus(force=false) {
  // Load dashboard status. When `force` is true (manual refresh), show cached data immediately
  // and fetch fresh data in background. Alert is displayed only after two consecutive failures.
  if (!AUTH_USER) return false;
  if (statusBusy || liveBusy) return false;
  statusBusy = true;
  if (force && $('#refreshBtn')) {
    $('#refreshBtn').textContent = '刷新中…';
    $('#refreshBtn').disabled = true;
  }
  // If manual refresh and cached data exists, render it instantly and fetch in background
  const isManual = force;
  const useCache = isManual && DATA;
  if (useCache) {
    // Render cached data immediately
    renderAll();
    // Fetch fresh data in background without awaiting
    const url = '/api/status?force=1';
    const timeout = 35000; // relaxed timeout for manual refresh
    fetchJsonWithTimeout(url, timeout)
      .then(freshData => {
        DATA = freshData;
        statusFailureCount = 0;
        $('#alert').classList.add('hidden');
        renderAll();
      })
      .catch(async e => {
        statusFailureCount = (statusFailureCount || 0) + 1;
        if (e.status === 401 && await handleRefreshUnauthorized()) return;
        if (statusFailureCount >= 2) {
          $('#alert').classList.remove('hidden');
          $('#alert').textContent = '前端读取失败：' + e.message;
        }
      })
      .finally(() => {
        statusBusy = false;
        if ($('#refreshBtn')) {
          $('#refreshBtn').textContent = '刷新';
          $('#refreshBtn').disabled = false;
        }
      });
    // Return early; UI already updated with cached data
    return true;
  }
  // No cached data or not manual: proceed with normal load
  try {
    const firstLoad = !DATA;
    const timeout = isManual ? 35000 : STATUS_FETCH_TIMEOUT_MS;
    const url = '/api/status' + (force ? '?force=1' : '');
    const freshData = await fetchJsonWithTimeout(url, timeout);
    DATA = freshData;
    // Reset failure count on success
    statusFailureCount = 0;
    // Hide any previous alert
    $('#alert').classList.add('hidden');
    if (force || firstLoad) renderAll();
    else renderStatusOnly();
    return true;
  } catch(e) {
    // Increment failure count
    statusFailureCount = (statusFailureCount || 0) + 1;
    if (e.status === 401 && await handleRefreshUnauthorized()) return false;
    // Show alert only after two consecutive failures
    if (statusFailureCount >= 2) {
      $('#alert').classList.remove('hidden');
      $('#alert').textContent = '前端读取失败：' + e.message;
    }
    return false;
  } finally {
    // Ensure button state reset for non-background path
    if (!useCache) {
      statusBusy = false;
      if ($('#refreshBtn')) {
        $('#refreshBtn').textContent = '刷新';
        $('#refreshBtn').disabled = false;
      }
    }
  }
}


async function loadAccountHealth(force=false) {
  if (!AUTH_USER) return false;
  if (accountHealthBusy) return false;
  accountHealthBusy = true;
  if (!ACCOUNT_HEALTH) renderAccountHealth();
  try {
    ACCOUNT_HEALTH = await fetchJsonWithTimeout('/api/account-health' + (force ? '?force=1' : ''), force ? 9000 : ACCOUNT_HEALTH_FETCH_TIMEOUT_MS);
    renderHeader();
    renderAccountHealth();
    return true;
  } catch(e) {
    ACCOUNT_HEALTH = { ok:false, generated_at:Math.floor(Date.now()/1000), collector_error:e.message, accounts: ACCOUNT_HEALTH?.accounts || {} };
    renderAccountHealth();
    return false;
  } finally {
    accountHealthBusy = false;
  }
}

async function loadLive() {
  if (!AUTH_USER) return false;
  if (!DATA || liveBusy || statusBusy) return false;
  liveBusy = true;
  try {
    const live = await fetchJsonWithTimeout('/api/live', LIVE_FETCH_TIMEOUT_MS);
    mergeLive(live);
    renderLiveOnly();
    return true;
  } catch(e) {
    // live refresh is best-effort
    return false;
  } finally {
    liveBusy = false;
  }
}

async function loadFastTasks() {
  if (!AUTH_USER || !DATA || fastTasksBusy) return false;
  fastTasksBusy = true;
  try {
    const payload = await fetchJsonWithTimeout('/api/tasks', FAST_TASKS_TIMEOUT_MS);
    if (payload && payload.ok && payload.tasks) {
      lastFastTasksAt = Date.now();
      if (mergeTasksPayload(payload)) renderTasksOnly();
      return true;
    }
    return false;
  } catch (e) {
    // Fail open: lightweight tasks polling falls back quietly to /api/status + SSE.
    return false;
  } finally {
    fastTasksBusy = false;
  }
}

function stopFastTasksWatch(resetWindow=false) {
  if (fastTasksWatchTimer) clearTimeout(fastTasksWatchTimer);
  fastTasksWatchTimer = null;
  if (resetWindow) fastTasksWatchUntil = 0;
}

function startFastTasksWatch(initialDelay=150, extendWindow=true) {
  if (!AUTH_USER) return;
  const now = Date.now();
  if (extendWindow) fastTasksWatchUntil = Math.max(fastTasksWatchUntil, now + FAST_TASKS_WATCH_MS);
  if (document.hidden || now >= fastTasksWatchUntil) return;
  if (fastTasksWatchTimer) clearTimeout(fastTasksWatchTimer);
  fastTasksWatchTimer = setTimeout(async () => {
    fastTasksWatchTimer = null;
    if (!AUTH_USER || document.hidden || Date.now() >= fastTasksWatchUntil) return;
    if (Date.now() - lastFastTasksSseAt >= 1200) {
      await loadFastTasks();
    }
    if (AUTH_USER && !document.hidden && Date.now() < fastTasksWatchUntil) {
      startFastTasksWatch(FAST_TASKS_POLL_MS, false);
    }
  }, Math.max(0, initialDelay));
}

function stopScheduler() {
  if (schedulerTimer) clearTimeout(schedulerTimer);
  schedulerTimer = null;
  schedulerRunning = false;
}
function scheduleNext(delay=RESOURCE_TICK_MS) {
  if (!AUTH_USER || document.hidden) return;
  if (schedulerTimer) clearTimeout(schedulerTimer);
  schedulerTimer = setTimeout(scheduler, Math.max(250, delay));
}
function nextSchedulerDelay() {
  const untilStatus = Math.max(500, nextStatusAt - Date.now());
  const untilAccount = Math.max(1000, nextAccountHealthAt - Date.now());
  const backoff = Math.min(6000, schedulerErrorCount * 1000);
  return Math.min(RESOURCE_TICK_MS + backoff, untilStatus, untilAccount);
}
function finishSchedulerTick() {
  schedulerRunning = false;
  if (AUTH_USER && !statusStreamReady && !document.hidden) scheduleNext(nextSchedulerDelay());
}
async function scheduler() {
  if (!AUTH_USER) return;
  if (schedulerRunning) return;
  if (maintenanceBlocksDownloads()) {
    scheduleNext(15000);
    return;
  }
  schedulerRunning = true;
  try {
    if (!AUTH_USER || document.hidden) return;
    const dueStatus = Date.now() >= nextStatusAt;
    if (dueStatus) {
      await loadStatus(false);
      nextStatusAt = Date.now() + STATUS_REFRESH_MS;
    } else {
      await loadLive();
      if (!$('#tasks')?.classList.contains('hidden') || Date.now() < fastTasksWatchUntil) {
        await loadFastTasks();
      }
    }
    if (Date.now() >= nextAccountHealthAt) {
      await loadAccountHealth(false);
      nextAccountHealthAt = Date.now() + ACCOUNT_HEALTH_REFRESH_MS;
    }
    schedulerErrorCount = 0;
  } catch(e) {
    schedulerErrorCount += 1;
    if ($('#alert')) {
      $('#alert').classList.remove('hidden');
      $('#alert').textContent = '自动刷新短暂异常，正在重试：' + (e.message || e.name || '未知错误');
    }
  } finally {
    finishSchedulerTick();
  }
}
function route() {
  let hash = location.hash === '#admin' ? '#servers' : (location.hash || '#overview');
  if (!AUTH_USER && hash !== '#login') hash = '#login';
  if (AUTH_USER && hash === '#login') hash = '#overview';
  if (AUTH_USER && maintenanceBlocksDownloads()) hash = '#maintenance';
  $$('.page').forEach(p => p.classList.add('hidden'));
  const el = $(hash);
  if (el) el.classList.remove('hidden');
  if (AUTH_USER && hash === '#overview') {
    renderHeader();
    if (DATA) {
      renderOverviewCards();
      renderActiveTasks();
      renderServers();
      if (Date.now() - lastFastTasksAt > 2000) loadFastTasks();
    }
    if (ACCOUNT_HEALTH) renderAccountHealth();
  }
  if (AUTH_USER && hash === '#futureecho') {
    if (!NAVI) loadFutureEcho(false);
    else renderFutureEcho();
  }
  if (AUTH_USER && hash === '#discover') renderDiscover();
  if (AUTH_USER && hash === '#tasks') {
    renderTasks();
    loadFastTasks();
  }
  if (AUTH_USER && hash === '#albums') renderAlbums();
  if (AUTH_USER && hash === '#servers') {
    renderServers();
    renderProblems();
    renderMaintenance();
    if (AUTH_USER.role === 'admin' && !MUSIC_ACCOUNTS) loadMusicAccounts();
  }
  $$('.nav').forEach(a => a.classList.toggle('active', a.getAttribute('href') === hash));
  document.body.classList.toggle('auth-login', !AUTH_USER);
  document.body.classList.toggle('maintenance-user', !!AUTH_USER && maintenanceBlocksDownloads());
  $('#beszelBtn')?.classList.toggle('hidden', !AUTH_USER || AUTH_USER.role !== 'admin');
}
window.addEventListener('hashchange', route);
window.addEventListener('focus', () => { if (AUTH_USER && !document.hidden && !statusStreamReady) { nextStatusAt = 0; scheduleNext(250); } });
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    stopScheduler();
    stopFastTasksWatch(false);
    closeStatusStream(true);
  } else if (AUTH_USER) {
    openStatusStream();
    if (Date.now() < fastTasksWatchUntil) startFastTasksWatch(200, false);
    if (!statusStreamReady) { nextStatusAt = 0; scheduleNext(250); }
  }
});
if ($('#loginForm')) $('#loginForm').addEventListener('submit', submitLogin);
if ($('#logoutBtn')) $('#logoutBtn').onclick = () => logout();
if ($('#maintenanceToggle')) $('#maintenanceToggle').onclick = toggleMaintenance;
if ($('#maintenanceRefresh')) $('#maintenanceRefresh').onclick = async (e) => {
  const btn = e?.currentTarget || $('#maintenanceRefresh');
  if (btn?.disabled) return;
  if (btn) btn.disabled = true;
  const prevText = btn ? btn.textContent : '';
  if (btn) btn.textContent = '刷新中…';
  try {
    await loadMaintenance();
    route();
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = prevText || '刷新状态';
    }
  }
};
if ($('#refreshBtn')) $('#refreshBtn').onclick = async () => {
  if (!AUTH_USER || $('#refreshBtn')?.disabled) return;
  loadFastTasks();
  const ok = await loadStatus(true);
  if (ok) nextStatusAt = Date.now() + STATUS_REFRESH_MS;
};
if ($('#taskSearch')) $('#taskSearch').oninput = debounce(renderTasks, 150);
if ($('#albumSearch')) {
  $('#albumSearch').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.isComposing) renderAlbums(); });
  $('#albumSearch').oninput = debounce(renderAlbums, 200);
}
if ($('#albumSearchBtn')) $('#albumSearchBtn').onclick = () => renderAlbums();
if ($('#navSearch')) $('#navSearch').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.isComposing) loadFutureEcho(true); });
if ($('#navSearchBtn')) $('#navSearchBtn').onclick = () => loadFutureEcho(true);
setupSuggestInput();
if ($('#discoverSearchBtn')) $('#discoverSearchBtn').onclick = () => loadDiscover();
if ($('#discoverExact')) $('#discoverExact').onchange = () => { discoverExact = !!$('#discoverExact')?.checked; };
$$('[data-nav-tab]').forEach(btn => btn.onclick = () => { navTab = btn.dataset.navTab || 'artists'; navView = 'search'; navDetail = null; renderFutureEcho(); });
loadAuthUser().then(user => {
  route();
  if (!user) return;
  if (!MAINTENANCE) loadMaintenance().then(() => { if (maintenanceBlocksDownloads()) route(); });
  loadAccountHealth(false).then(() => { nextAccountHealthAt = Date.now() + ACCOUNT_HEALTH_REFRESH_MS; });
  loadStatus(false).then(() => {
    nextStatusAt = Date.now() + STATUS_REFRESH_MS;
    if (!document.hidden) openStatusStream();
  }).finally(() => {
    if (!statusStreamReady && !document.hidden) scheduleNext(RESOURCE_TICK_MS);
  });
});
