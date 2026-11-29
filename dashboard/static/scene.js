/* scene.js — 昼夜自动换幕 + 延迟视频加载 + 后台暂停 + 滚动压暗 + rAF 指针视差
   只负责场景与动效，不碰任何业务逻辑与 API 渲染。 */
(function(){
  document.documentElement.classList.add('anim');
  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var saveData = !!(navigator.connection && navigator.connection.saveData);
  var isCoarseMobile = window.matchMedia && window.matchMedia('(pointer: coarse)').matches && window.innerWidth <= 720;
  var skipVideoStream = reduced || saveData || isCoarseMobile;
  var root = document.documentElement;

  var dayVids = document.querySelectorAll('video.day-v');
  var nightVids = document.querySelectorAll('video.night-v');
  var videoReadyToLoad = false;

  function ensurePoster(v){
    if (v && !v.getAttribute('poster') && v.dataset.poster){
      v.setAttribute('poster', v.dataset.poster);
    }
  }

  function ensureVideoSrc(v){
    if (!v || skipVideoStream) return false;
    if (!v.getAttribute('src') && v.dataset.src){
      v.src = v.dataset.src;
      v.preload = 'metadata';
    }
    return !!v.getAttribute('src');
  }

  function syncVideos(scene){
    var i, v;
    for (i = 0; i < dayVids.length; i++){
      v = dayVids[i];
      if (scene === 'day'){
        ensurePoster(v);
        if (!skipVideoStream && !document.hidden && videoReadyToLoad && ensureVideoSrc(v)){
          var p = v.play();
          if (p && p.catch) p.catch(function(){});
        }
      } else {
        v.pause();
      }
    }
    for (i = 0; i < nightVids.length; i++){
      v = nightVids[i];
      if (scene === 'night'){
        ensurePoster(v);
        if (!skipVideoStream && !document.hidden && videoReadyToLoad && ensureVideoSrc(v)){
          var q = v.play();
          if (q && q.catch) q.catch(function(){});
        }
      } else {
        v.pause();
      }
    }
  }

  function currentActiveVideos(){
    return (root.getAttribute('data-scene') === 'night') ? nightVids : dayVids;
  }

  var SUN_ICON = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
  var MOON_ICON = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z"/></svg>';
  var themeBtn = document.getElementById('themeBtn');
  var scenePill = document.getElementById('scenePill');
  var override = null;
  var clockTimer = null;
  function autoScene(){ var h = new Date().getHours(); return (h >= 6 && h < 18) ? 'day' : 'night'; }
  function pad(n){ return (n < 10 ? '0' : '') + n; }
  function clockText(){
    var now = new Date();
    var c = document.getElementById('clock');
    if (c) c.textContent = pad(now.getHours()) + ':' + pad(now.getMinutes());
  }
  function applyScene(scene){
    root.setAttribute('data-scene', scene);
    var isDay = scene === 'day';
    if (scenePill) scenePill.textContent = (isDay ? '☀ 白天 · 清风海浪' : '☾ 夜晚 · 星夜') + (override ? ' · 预览中' : '');
    if (themeBtn){
      themeBtn.innerHTML = isDay ? MOON_ICON : SUN_ICON;
      themeBtn.setAttribute('aria-label', override ? '回到自动昼夜模式' : '临时预览另一幕');
      themeBtn.title = override ? '回到自动模式' : '临时预览另一幕（再点回到自动）';
    }
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', isDay ? '#EAF4F6' : '#070B1A');
    syncVideos(scene);
  }
  function tickClock(){ clockText(); if (!override) applyScene(autoScene()); }
  function startClockTimer(){
    if (clockTimer) return;
    clockTimer = setInterval(tickClock, 30000);
  }
  function stopClockTimer(){
    if (clockTimer){ clearInterval(clockTimer); clockTimer = null; }
  }
  function togglePreview(){
    videoReadyToLoad = true;
    if (override){ override = null; applyScene(autoScene()); }
    else { override = root.getAttribute('data-scene') === 'day' ? 'night' : 'day'; applyScene(override); }
    clockText();
  }
  if (themeBtn) themeBtn.addEventListener('click', togglePreview);
  tickClock();
  if (!document.hidden) startClockTimer();

  function enableIdleVideo(){
    if (videoReadyToLoad) return;
    videoReadyToLoad = true;
    syncVideos(root.getAttribute('data-scene') || autoScene());
  }
  if (!skipVideoStream){
    var scheduleVideo = function(){
      if ('requestIdleCallback' in window){
        window.requestIdleCallback(enableIdleVideo, { timeout: 1500 });
      } else {
        setTimeout(enableIdleVideo, 350);
      }
    };
    if (document.readyState === 'complete'){ setTimeout(scheduleVideo, 200); }
    else { window.addEventListener('load', scheduleVideo, { once: true }); }
  }

  document.addEventListener('visibilitychange', function(){
    if (document.hidden){
      stopClockTimer();
      var all = document.querySelectorAll('.scene-video');
      for (var i = 0; i < all.length; i++) all[i].pause();
    } else {
      tickClock();
      startClockTimer();
      syncVideos(root.getAttribute('data-scene') || autoScene());
    }
  });

  /* scrim deepens as you scroll — content zones return to near-solid */
  var shade = document.getElementById('stageShade');
  var ticking = false;
  window.addEventListener('scroll', function(){
    if (ticking || reduced || !shade) return; ticking = true;
    requestAnimationFrame(function(){
      var p = Math.min(window.scrollY / 700, 1);
      shade.style.setProperty('--deepen', (p * 0.55).toFixed(3));
      ticking = false;
    });
  }, { passive: true });

  /* pointer parallax on the active stage video (rAF-throttled, fine pointers only) */
  if (!reduced && window.matchMedia('(pointer: fine)').matches){
    var moveRaf = 0;
    var lastX = 0, lastY = 0;
    document.addEventListener('pointermove', function(e){
      lastX = e.clientX;
      lastY = e.clientY;
      if (moveRaf || document.hidden) return;
      moveRaf = requestAnimationFrame(function(){
        moveRaf = 0;
        var dx = lastX / window.innerWidth - 0.5;
        var dy = lastY / window.innerHeight - 0.5;
        var active = currentActiveVideos();
        for (var i = 0; i < active.length; i++){
          active[i].style.transform = 'translate3d(' + (-dx * 12).toFixed(1) + 'px,' + (-dy * 8).toFixed(1) + 'px,0)';
        }
      });
    }, { passive: true });
    document.documentElement.addEventListener('mouseleave', function(){
      var vids = document.querySelectorAll('.scene-video');
      for (var j = 0; j < vids.length; j++) vids[j].style.transform = '';
    });
  }

  /* hero title: per-character entrance (70ms steps) */
  var h1 = document.querySelector('.hero h1');
  if (h1 && !h1.querySelector('.w')){
    var text = h1.textContent;
    h1.textContent = '';
    for (var k = 0; k < text.length; k++){
      var s = document.createElement('span');
      s.className = 'w';
      s.style.setProperty('--i', k);
      s.textContent = text[k];
      h1.appendChild(s);
    }
  }
})();
