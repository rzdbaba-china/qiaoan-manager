/* 侨安管理系统 —— 页面配色切换（localStorage 持久化，尽早应用到 <html data-theme>） */
(function () {
  'use strict';
  var KEY = 'qa_theme';
  var DEFAULT = 'soft';
  var THEMES = [
    { id: 'soft', name: '柔和灰蓝', short: '柔和', desc: '低亮度，默认更护眼', colors: ['#e7ecf4', '#3567c9'] },
    { id: 'light', name: '清爽明亮', short: '明亮', desc: '白底高对比', colors: ['#ffffff', '#2563eb'] },
    { id: 'dark', name: '深色夜间', short: '夜间', desc: '暗色界面，适合夜间', colors: ['#0f1522', '#60a5fa'] },
    { id: 'warm', name: '暖纸色', short: '暖纸', desc: '暖黄纸张，柔和不刺眼', colors: ['#ebe1d2', '#94541a'] },
    { id: 'green', name: '护眼绿', short: '护眼绿', desc: '柔和豆沙绿', colors: ['#e3ece5', '#2f7a57'] },
    { id: 'violet', name: '紫罗兰', short: '紫罗兰', desc: '淡紫配色，清爽柔和', colors: ['#e9e5f3', '#6241b8'] },
    { id: 'obsidian', name: '墨金奢华', short: '墨金', desc: '深墨底色 + 香槟金，尊享质感', colors: ['#0a0b0f', '#d4b47a'] }
  ];
  var ids = THEMES.map(function (t) { return t.id; });

  function readTheme() {
    try {
      var v = localStorage.getItem(KEY);
      if (v && ids.indexOf(v) >= 0) return v;
    } catch (e) {}
    return DEFAULT;
  }

  function applyTheme(id, persist) {
    if (ids.indexOf(id) < 0) id = DEFAULT;
    document.documentElement.setAttribute('data-theme', id);
    if (persist) { try { localStorage.setItem(KEY, id); } catch (e) {} }
    var cur = themeById(id);
    var label = document.querySelector('.theme-btn-text');
    var dot = document.querySelector('.theme-btn-dot');
    if (label) label.textContent = cur.short;
    if (dot) dot.style.background = cur.colors[1];
    document.querySelectorAll('.theme-option').forEach(function (b) {
      var on = b.getAttribute('data-theme') === id;
      b.classList.toggle('active', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    });
  }

  function themeById(id) {
    for (var i = 0; i < THEMES.length; i++) if (THEMES[i].id === id) return THEMES[i];
    return THEMES[0];
  }

  // 尽量早设置属性，避免刷新时先闪一下亮色
  applyTheme(readTheme(), false);

  function buildMenu(host) {
    if (!host || host.getAttribute('data-theme-ready')) return;
    host.setAttribute('data-theme-ready', '1');
    var cur = themeById(readTheme());
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'theme-btn';
    btn.id = 'theme-btn';
    btn.setAttribute('aria-haspopup', 'true');
    btn.setAttribute('aria-expanded', 'false');
    btn.title = '切换页面配色';
    btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="8" cy="9.5" r="1" fill="currentColor" stroke="none"/><circle cx="12" cy="7.5" r="1" fill="currentColor" stroke="none"/><circle cx="16" cy="9.5" r="1" fill="currentColor" stroke="none"/><path d="M12 21a3 3 0 0 1 0-6c1.2 0 1.8-.8 1.8-1.7 0-1 .8-1.8 1.8-1.8"/></svg>' +
      '<span class="theme-btn-text">' + cur.short + '</span><i class="theme-btn-dot" style="background:' + cur.colors[1] + '"></i>';
    var drop = document.createElement('div');
    drop.className = 'theme-dropdown';
    drop.setAttribute('role', 'menu');
    var head = document.createElement('div');
    head.className = 'theme-dropdown-head';
    head.innerHTML = '<span>页面配色</span><small>自动记住选择</small>';
    drop.appendChild(head);
    THEMES.forEach(function (t) {
      var opt = document.createElement('button');
      opt.type = 'button';
      opt.className = 'theme-option' + (t.id === cur.id ? ' active' : '');
      opt.setAttribute('role', 'menuitemradio');
      opt.setAttribute('aria-checked', t.id === cur.id ? 'true' : 'false');
      opt.setAttribute('data-theme', t.id);
      opt.innerHTML = '<span class="theme-preview" style="background:' + t.colors[0] + '"><i style="background:' + t.colors[1] + '"></i></span>' +
        '<span class="theme-opt-text"><b>' + t.name + '</b><small>' + t.desc + '</small></span>' +
        '<span class="theme-check" aria-hidden="true">✓</span>';
      opt.addEventListener('click', function (e) {
        e.stopPropagation();
        applyTheme(t.id, true);
        host.classList.remove('open');
        btn.setAttribute('aria-expanded', 'false');
      });
      drop.appendChild(opt);
    });
    host.appendChild(btn);
    host.appendChild(drop);
    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      var open = host.classList.toggle('open');
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    document.addEventListener('click', function (e) {
      if (!host.contains(e.target)) { host.classList.remove('open'); btn.setAttribute('aria-expanded', 'false'); }
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { host.classList.remove('open'); btn.setAttribute('aria-expanded', 'false'); }
    });
  }

  function init() {
    document.querySelectorAll('#theme-menu, .theme-menu').forEach(buildMenu);
    applyTheme(readTheme(), false);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();

  window.QATheme = { apply: function (id) { applyTheme(id, true); }, current: readTheme, list: THEMES };
})();
