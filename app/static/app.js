/* 侨安已售公司信息管理系统 —— 前端公共脚本 */
(function () {
  'use strict';

  function esc(s) {
    if (s === null || s === undefined) return '';
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  async function api(url, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', headers: Object.assign({}, opts.headers || {}), credentials: 'same-origin' };
    if (opts.body !== undefined) {
      if (opts.raw) {
        init.body = opts.body;
        if (!init.headers['Content-Type']) init.headers['Content-Type'] = 'application/octet-stream';
      } else {
        init.body = JSON.stringify(opts.body);
        init.headers['Content-Type'] = 'application/json';
      }
    }
    var resp;
    try {
      resp = await fetch(url, init);
    } catch (e) {
      throw new Error('网络错误：' + e.message);
    }
    if (resp.status === 401) {
      location.href = '/login';
      throw new Error('登录已失效，请重新登录');
    }
    var data = null;
    var text = await resp.text();
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = { message: text }; }
    if (!resp.ok) {
      var m = data && (data.message || data.detail);
      if (typeof m !== 'string') m = m ? JSON.stringify(m) : ('请求失败（HTTP ' + resp.status + '）');
      var err = new Error(m);
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function toast(msg, type, ms) {
    var box = document.getElementById('toast-box');
    if (!box) { box = document.createElement('div'); box.id = 'toast-box'; document.body.appendChild(box); }
    var el = document.createElement('div');
    el.className = 'toast ' + (type || 'info');
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(function () { el.remove(); }, ms || 3600);
  }

  var _modalStack = [];
  function modal(opts) {
    var mask = document.createElement('div');
    mask.className = 'modal-mask';
    var box = document.createElement('div');
    box.className = 'modal ' + (opts.size || '');
    box.innerHTML = '<div class="mhead"><span class="mtitle"></span><button class="x" type="button">×</button></div>' +
      '<div class="mbody"></div><div class="mfoot"></div>';
    box.querySelector('.mtitle').textContent = opts.title || '';
    var body = box.querySelector('.mbody');
    if (typeof opts.body === 'string') body.innerHTML = opts.body; else if (opts.body) body.appendChild(opts.body);
    var foot = box.querySelector('.mfoot');
    if (opts.footer) { if (typeof opts.footer === 'string') foot.innerHTML = opts.footer; else foot.appendChild(opts.footer); }
    else foot.style.display = 'none';
    mask.appendChild(box);
    document.body.appendChild(mask);
    function close() {
      mask.remove();
      var i = _modalStack.indexOf(handle); if (i >= 0) _modalStack.splice(i, 1);
      if (opts.onClose) { try { opts.onClose(); } catch (e) {} }
    }
    var handle = { el: box, body: body, foot: foot, close: close, mask: mask,
      setTitle: function (t) { box.querySelector('.mtitle').textContent = t; } };
    box.querySelector('.x').addEventListener('click', close);
    mask.addEventListener('mousedown', function (e) { if (e.target === mask && opts.maskClose !== false) close(); });
    _modalStack.push(handle);
    return handle;
  }
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && _modalStack.length) _modalStack[_modalStack.length - 1].close();
  });

  function confirmBox(msg, title) {
    return new Promise(function (resolve) {
      var done = false;
      var m = modal({
        title: title || '请确认',
        size: 'mid-narrow',
        body: '<div style="font-size:14px;line-height:1.7;white-space:pre-wrap">' + esc(msg) + '</div>',
        footer: '<button class="btn" data-act="no">取消</button><button class="btn primary" data-act="yes">确定</button>',
        onClose: function () { if (!done) resolve(false); }
      });
      m.foot.querySelector('[data-act=no]').onclick = function () { done = true; m.close(); resolve(false); };
      m.foot.querySelector('[data-act=yes]').onclick = function () { done = true; m.close(); resolve(true); };
    });
  }

  function fmtTime(s) { return s ? String(s).replace('T', ' ').slice(0, 19) : ''; }

  function alertPill(alert) {
    if (!alert || !alert.level) return '';
    var cls = { 1: 'amber', 2: 'orange', 3: 'red', 4: 'red' }[alert.level] || 'amber';
    return ' <span class="pill ' + cls + '">' + esc(alert.text || '') + '</span>';
  }

  var STATUS_MAP = {
    pending: ['待查询', 'gray'], ok: ['正常', 'green'], partial: ['部分成功', 'amber'],
    error: ['查询失败', 'red'], notfound: ['平台未查到', 'purple']
  };
  var JOB_STATUS_MAP = {
    queued: ['排队中', 'gray'], running: ['运行中', 'blue'], paused: ['已暂停', 'amber'],
    done: ['已完成', 'green'], failed: ['失败', 'red'], cancelled: ['已取消', 'gray']
  };

  function cell(col, row, rowMeta) {
    var v = row[col];
    if (v === null || v === undefined) v = '';
    var meta = rowMeta || {};
    switch (col) {
      case 'credit_code': return '<span style="font-family:Consolas,monospace">' + esc(v) + '</span>';
      case 'name': {
        var vipTag = row.vip ? ' <span class="pill purple">VIP</span>' : '';
        return (v ? '<b>' + esc(v) + '</b>' : '<span class="muted">（待查询 / 未命名）</span>') + vipTag;
      }
      case 'vip':
        return v ? '<span class="pill purple">VIP客户组</span>' : '<span class="muted">—</span>';
      case 'is_abnormal':
        return v ? '<span class="pill red">异常公司</span>' : '<span class="pill green">正常</span>';
      case 'abnormal_reason':
        return v !== '' ? esc(v) : '<span class="muted">—</span>';
      case 'safety_valid_until': return (v ? esc(v) : '<span class="muted">—</span>') + alertPill(row.safety_alert);
      case 'qual_valid_until': return (v ? esc(v) : '<span class="muted">—</span>') + alertPill(row.qual_alert);
      case 'safety_days_left':
      case 'qual_days_left': {
        if (v === '' || v === null) return '<span class="muted">—</span>';
        var a = col === 'safety_days_left' ? row.safety_alert : row.qual_alert;
        var cls = a && a.level >= 4 ? 'red' : (a && a.level >= 3 ? 'red' : (a && a.level >= 1 ? 'amber' : 'green'));
        return '<span class="pill ' + cls + '">' + esc(v) + ' 天</span>';
      }
      case 'personnel_sufficient': {
        var map = { '充足': 'green', '不足': 'red', '未知': 'gray' };
        return '<span class="pill ' + (map[v] || 'gray') + '">' + esc(v || '未知') + '</span>';
      }
      case 'qual_status': {
        if (!v) return '<span class="muted">—</span>';
        return '<span class="pill ' + (v === '正常' ? 'green' : 'red') + '">' + esc(v) + '</span>';
      }
      case 'fetch_status': {
        var s = STATUS_MAP[v] || [v || '—', 'gray'];
        return '<span class="pill ' + s[1] + '">' + esc(s[0]) + '</span>';
      }
      case 'phone':
        return v ? '<span class="phone-text">' + esc(v) + '</span> <button class="btn small ghost" onclick="QA.copyText(\'' + esc(v).replace(/'/g, '') + '\')">复制</button>'
          : '<span class="muted">—</span>';
      case 'phones':
      case 'qual_cert_nos':
      case 'qual_issue_dates':
      case 'note':
      case 'last_error':
      case 'address':
        return v ? '<span class="ellipsis" title="' + esc(v) + '">' + esc(v) + '</span>' : '<span class="muted">—</span>';
      case 'safety_status':
        return v ? '<span class="pill ' + (/有效|正常/.test(v) ? 'green' : 'gray') + '">' + esc(v) + '</span>' : '<span class="muted">—</span>';
      default:
        return v !== '' ? esc(v) : '<span class="muted">—</span>';
    }
  }

  function copyText(text) {
    if (!text) return;
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast('已复制：' + text, 'success', 1600); },
        function () { fallbackCopy(text); });
    } else fallbackCopy(text);
  }
  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    window.__qaAllowCopyFlag = true;
    try { document.execCommand('copy'); toast('已复制：' + text, 'success', 1600); } catch (e) { toast('复制失败，请手动复制', 'error'); }
    window.__qaAllowCopyFlag = false;
    ta.remove();
  }

  function pollJob(jobId, onTick, intervalMs) {
    var stopped = false;
    var timer = null;
    async function tickOnce() {
      if (stopped) return;
      try {
        var job = await api('/api/admin/jobs/' + jobId);
        onTick(job);
        if (['done', 'failed', 'cancelled'].indexOf(job.status) >= 0) { stopped = true; return; }
      } catch (e) { /* 忽略瞬时错误 */ }
      timer = setTimeout(tickOnce, intervalMs || 1500);
    }
    tickOnce();
    return function () { stopped = true; if (timer) clearTimeout(timer); };
  }

  function progressHtml(job) {
    var total = job.total || 0;
    var done = job.done || 0;
    var pct = total > 0 ? Math.min(100, Math.round(done * 100 / total)) : (job.status === 'done' ? 100 : 5);
    var s = JOB_STATUS_MAP[job.status] || [job.status, 'gray'];
    var html = '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">' +
      '<span><span class="pill ' + s[1] + '">' + esc(s[0]) + '</span> ' + esc(job.title || '') + '</span>' +
      '<span class="muted small">' + (total ? (done + ' / ' + total) : '') + '</span></div>' +
      '<div class="progress"><div style="width:' + pct + '%"></div></div>' +
      '<div class="small muted mt8" style="white-space:pre-wrap">' + esc(job.message || '') + (job.current ? '　当前：' + esc(job.current) : '') + '</div>';
    return html;
  }

  function openColumnSettings(opts) {
    opts = opts || {};
    var all = opts.allColumns || [];
    if (!all.length) { toast('暂无可配置的列', 'warn'); return; }
    var cur = {};
    (opts.columns || []).forEach(function (c) { cur[c.key || c] = true; });
    var groups = {}, order = [];
    all.forEach(function (c) {
      var g = c.group || '其他';
      if (!groups[g]) { groups[g] = []; order.push(g); }
      groups[g].push(c);
    });
    var hint = opts.hint || '勾选列表中要显示的列（顺序固定）；保存后只影响当前账号角色的该模块列表。';
    var html = '<div class="small muted mb8">' + esc(hint) + '</div>';
    order.forEach(function (g) {
      html += '<div class="group-title">' + esc(g) + '</div><div class="checks">';
      groups[g].forEach(function (c) {
        html += '<label><input type="checkbox" class="col-chk" value="' + esc(c.key) + '"' +
          (cur[c.key] ? ' checked' : '') + '> ' + esc(c.label) + '</label>';
      });
      html += '</div>';
    });
    var m = modal({
      title: opts.title || '显示列设置', size: 'mid', body: html,
      footer: '<button class="btn" data-act="all">全选</button><button class="btn" data-act="none">清空</button>' +
        '<button class="btn" data-act="cancel">取消</button><button class="btn primary" data-act="ok">保存</button>'
    });
    m.foot.querySelector('[data-act=cancel]').onclick = m.close;
    m.foot.querySelector('[data-act=all]').onclick = function () {
      m.body.querySelectorAll('.col-chk').forEach(function (c) { c.checked = true; });
    };
    m.foot.querySelector('[data-act=none]').onclick = function () {
      m.body.querySelectorAll('.col-chk').forEach(function (c) { c.checked = false; });
    };
    m.foot.querySelector('[data-act=ok]').onclick = async function () {
      var chosen = {};
      m.body.querySelectorAll('.col-chk:checked').forEach(function (c) { chosen[c.value] = true; });
      var ordered = all.map(function (c) { return c.key; }).filter(function (k) { return chosen[k]; });
      if (!ordered.length) { toast('至少保留一列', 'warn'); return; }
      try {
        var r = await api('/api/account/columns', {
          method: 'POST', body: { module: opts.module, columns: ordered }
        });
        var savedKeys = (r && r.columns) || ordered;
        var saved = all.filter(function (c) { return savedKeys.indexOf(c.key) >= 0; })
          .map(function (c) { return { key: c.key, label: c.label, group: c.group }; });
        toast((r && r.message) || '显示列已保存', 'success');
        m.close();
        if (opts.onSave) opts.onSave(saved);
      } catch (e) { toast(e.message, 'error'); }
    };
  }

  async function openChangePassword() {
    var m = modal({
      title: '修改登录密码', size: 'mid-narrow',
      body: '<div class="form-row" style="margin-bottom:10px"><label>原密码</label><input type="password" id="cp-old"></div>' +
        '<div class="form-row" style="margin-bottom:10px"><label>新密码（至少 6 位）</label><input type="password" id="cp-new"></div>' +
        '<div class="form-row"><label>确认新密码</label><input type="password" id="cp-new2"></div>',
      footer: '<button class="btn" data-act="cancel">取消</button><button class="btn primary" data-act="ok">保存</button>'
    });
    m.foot.querySelector('[data-act=cancel]').onclick = m.close;
    m.foot.querySelector('[data-act=ok]').onclick = async function () {
      var o = document.getElementById('cp-old').value, n = document.getElementById('cp-new').value, n2 = document.getElementById('cp-new2').value;
      if (n !== n2) { toast('两次输入的新密码不一致', 'error'); return; }
      try {
        var r = await api('/api/account/password', { method: 'POST', body: { old_password: o, new_password: n } });
        toast(r.message || '密码已修改', 'success'); m.close();
      } catch (e) { toast(e.message, 'error'); }
    };
  }

  async function logout() {
    try { await api('/api/logout', { method: 'POST', body: {} }); } catch (e) {}
    location.href = '/login';
  }

  window.QA = {
    esc: esc, api: api, toast: toast, modal: modal, confirmBox: confirmBox, fmtTime: fmtTime, cell: cell,
    alertPill: alertPill, copyText: copyText, pollJob: pollJob, progressHtml: progressHtml,
    openColumnSettings: openColumnSettings,
    openChangePassword: openChangePassword, logout: logout,
    STATUS_MAP: STATUS_MAP, JOB_STATUS_MAP: JOB_STATUS_MAP
  };
})();