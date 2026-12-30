(function () {
  var CFG = window.QA_COMPANIES_CONFIG || {};
  var RO = !!CFG.readonly;
  var KIND_META = CFG.kinds;
  function normalizePs(v) {
    v = String(v == null ? '' : v).trim().toLowerCase();
    if (v === 'all' || v === '全部') return 'all';
    var n = parseInt(v, 10);
    if (!isNaN(n) && n >= 10 && n <= 500) return String(n);
    return '';
  }
  // 同步顶部「每页显示」下拉框；当保存了 10~500 的非预设值（如 300）时自动补一个选项并选中
  function syncPsSelect() {
    var sel = document.getElementById('f-pagesize');
    if (!sel) return;
    var v = S.ps || (S.pageSize ? String(S.pageSize) : '50');
    if (v !== 'all' && !Array.prototype.some.call(sel.options, function (o) { return o.value === v; })) {
      var o = document.createElement('option');
      o.value = v; o.textContent = v;
      var allOpt = sel.querySelector('option[value="all"]');
      if (allOpt) sel.insertBefore(o, allOpt); else sel.appendChild(o);
    }
    sel.value = v;
  }
  var S = { page: 1, q: '', status: '', alarm: '', stale_days: '', missing: false, sort: '', vip: '', group: '', owner: '', focus: 0, ps: normalizePs(localStorage.getItem('qa_page_size') || '') };
  var selected = new Set();
  var rowsById = {};
  var jobStop = null, curJob = null;

  // ---------- URL 参数带入 ----------
  (function () {
    var u = new URLSearchParams(location.search);
    S.q = u.get('q') || ''; S.status = u.get('status') || ''; S.alarm = u.get('alarm') || '';
    S.stale_days = u.get('stale_days') || ''; S.sort = u.get('sort') || '';
    S.vip = u.get('vip') || '';
    S.group = u.get('group_name') || '';
    S.owner = u.get('owner') || '';
    S.focus = Number(u.get('focus')) || 0;
    S.missing = u.get('missing') === '1';
    var up = normalizePs(u.get('page_size'));
    if (up) S.ps = up;
    document.getElementById('f-q').value = S.q;
    document.getElementById('f-status').value = S.status;
    document.getElementById('f-alarm').value = S.alarm;
    document.getElementById('f-vip').value = S.vip;
    document.getElementById('f-group').value = S.group;
    document.getElementById('f-owner').value = S.owner;
    document.getElementById('f-stale').value = S.stale_days;
    document.getElementById('f-missing').checked = S.missing;
    document.getElementById('f-sort').value = S.sort;
    syncPsSelect();
  })();

  function readFilters() {
    S.q = document.getElementById('f-q').value.trim();
    S.status = document.getElementById('f-status').value;
    S.alarm = document.getElementById('f-alarm').value;
    S.stale_days = document.getElementById('f-stale').value.trim();
    S.missing = document.getElementById('f-missing').checked;
    S.sort = document.getElementById('f-sort').value;
    S.vip = document.getElementById('f-vip').value;
    S.group = document.getElementById('f-group').value.trim();
    S.owner = document.getElementById('f-owner').value.trim();
  }
  function queryObj() {
    var o = {};
    if (S.q) o.q = S.q;
    if (S.status) o.status = S.status;
    if (S.alarm) o.alarm = S.alarm;
    if (S.stale_days !== '') o.stale_days = S.stale_days;
    if (S.missing) o.missing = '1';
    if (S.sort) o.sort = S.sort;
    if (S.vip) o.vip = S.vip;
    if (S.group) o.group_name = S.group;
    if (S.owner) o.owner = S.owner;
    if (S.ps) o.page_size = S.ps;
    return o;
  }
  function qs(o) {
    var p = new URLSearchParams();
    Object.keys(o).forEach(function (k) { if (o[k] !== '' && o[k] !== undefined && o[k] !== null) p.set(k, o[k]); });
    return p.toString();
  }

  function updateSelCount() {
    var el = document.getElementById('sel-count');
    if (el) el.textContent = selected.size;
  }

  // ---------- 加载列表 ----------
  async function load(page) {
    if (page) S.page = page;
    var p = Object.assign(queryObj(), { page: S.page });
    var summary = document.getElementById('summary');
    summary.textContent = '加载中…';
    var data;
    try { data = await QA.api('/api/admin/companies?' + qs(p)); }
    catch (e) { summary.textContent = '加载失败：' + e.message; QA.toast(e.message, 'error'); return; }
    S.page = data.page; S.pages = data.pages; S.total = data.total; S.pageSize = data.page_size;
    // 首次进入未指定 page_size 时沿用服务端保存的 admin_page_size（10~500），并同步回下拉框
    if (!S.ps) S.ps = data.all ? 'all' : String(data.page_size);
    syncPsSelect();
    S.columns = data.columns; S.allColumns = data.all_columns;
    rowsById = {};
    (data.items || []).forEach(function (r) { rowsById[r.id] = r; });
    renderHead(data.columns);
    renderRows(data.items || [], data.columns);
    if (S.focus) {
      var ftr = document.querySelector('#tbl-body tr[data-id="' + S.focus + '"]');
      if (ftr) {
        ftr.classList.add('row-focus');
        setTimeout(function () { ftr.scrollIntoView({ behavior: 'smooth', block: 'center' }); }, 80);
      }
    }
    renderPager(data);
    var ca = document.getElementById('chk-all'); if (ca) ca.checked = false;
    summary.innerHTML = '共 <b>' + data.total + '</b> 家（筛选结果），第 ' + data.page + ' / ' + data.pages + ' 页，每页 ' + (S.ps === 'all' ? '全部（' + data.total + ' 条）' : data.page_size + ' 条');
  }

  function renderHead(cols) {
    var html = '<tr><th style="width:34px"><input type="checkbox" id="chk-all-head" title="全选本页"></th>';
    cols.forEach(function (c) { html += '<th data-col="' + QA.esc(c.key) + '">' + QA.esc(c.label) + '</th>'; });
    html += '<th style="min-width:' + (RO ? '90px' : '210px') + '">操作</th></tr>';
    document.getElementById('tbl-head').innerHTML = html;
    var h = document.getElementById('chk-all-head');
    if (h) h.onchange = function () {
      var checked = this.checked;
      var ca = document.getElementById('chk-all'); if (ca) ca.checked = checked;
      document.querySelectorAll('#tbl-body .row-chk').forEach(function (cb) {
        cb.checked = checked;
        var id = Number(cb.getAttribute('data-id'));
        if (checked) selected.add(id); else selected.delete(id);
      });
      updateSelCount();
    };
  }

  function renderRows(items, cols) {
    var tb = document.getElementById('tbl-body');
    if (!items.length) {
      tb.innerHTML = '<tr><td colspan="' + (cols.length + 2) + '" class="empty">' + (RO ? '暂无数据' : '暂无数据。可以点击「录入信用代码」添加已售公司，再点击「查询选中」获取信息。') + '</td></tr>';
      return;
    }
    var html = '';
    items.forEach(function (r) {
      var cls = '';
      var sl = r.safety_alert ? r.safety_alert.level : 0, ql = r.qual_alert ? r.qual_alert.level : 0;
      if (sl >= 4 || ql >= 4) cls = 'row-danger'; else if (sl >= 1 || ql >= 1) cls = 'row-warn';
      html += '<tr class="' + cls + '" data-id="' + r.id + '">';
      html += '<td><input type="checkbox" class="row-chk" data-id="' + r.id + '"' + (selected.has(r.id) ? ' checked' : '') + '></td>';
      cols.forEach(function (c) { html += '<td data-col="' + QA.esc(c.key) + '">' + QA.cell(c.key, r) + '</td>'; });
      if (RO) {
        html += '<td class="nowrap"><button class="btn small blue" data-act="detail" data-id="' + r.id + '">详尽信息</button></td></tr>';
      } else {
        html += '<td class="nowrap">' +
          '<button class="btn small blue" data-act="detail" data-id="' + r.id + '">详尽信息</button> ' +
          '<button class="btn small' + (r.vip ? '' : ' ') + '" data-act="vip" data-id="' + r.id + '" title="VIP 客户组每天自动更新四库信息，异常名单命中与到期前半年会在主页提醒">' + (r.vip ? '取消VIP' : '设为VIP') + '</button> ' +
          '<button class="btn small" data-act="phone" data-id="' + r.id + '">查电话</button> ' +
          '<button class="btn small" data-act="edit" data-id="' + r.id + '">编辑</button> ' +
          '<button class="btn small danger" data-act="del" data-id="' + r.id + '">删除</button>' +
          '</td></tr>';
      }
    });
    tb.innerHTML = html;
  }

  function renderPager(d) {
    var html = '<span class="total">共 ' + d.total + ' 家</span>';
    html += '<button class="btn small" data-p="1"' + (d.page <= 1 ? ' disabled' : '') + '>首页</button>';
    html += '<button class="btn small" data-p="' + (d.page - 1) + '"' + (d.page <= 1 ? ' disabled' : '') + '>上一页</button>';
    html += '<span>第 <input type="number" id="page-jump" value="' + d.page + '" min="1" max="' + d.pages + '" style="width:64px;padding:3px 6px"> / ' + d.pages + ' 页</span>';
    html += '<button class="btn small" data-p="' + (d.page + 1) + '"' + (d.page >= d.pages ? ' disabled' : '') + '>下一页</button>';
    html += '<button class="btn small" data-p="' + d.pages + '"' + (d.page >= d.pages ? ' disabled' : '') + '>末页</button>';
    var pg = document.getElementById('pager');
    pg.innerHTML = html;
    pg.querySelectorAll('button[data-p]').forEach(function (b) {
      b.onclick = function () { load(Number(b.getAttribute('data-p'))); window.scrollTo({ top: 0, behavior: 'smooth' }); };
    });
    document.getElementById('page-jump').onchange = function () {
      var v = Math.max(1, Math.min(d.pages, Number(this.value) || 1));
      load(v);
    };
  }

  // ---------- 事件绑定：表格内 ----------
  document.getElementById('tbl-body').addEventListener('change', function (e) {
    var cb = e.target.closest('.row-chk');
    if (!cb) return;
    var id = Number(cb.getAttribute('data-id'));
    if (cb.checked) selected.add(id); else selected.delete(id);
    updateSelCount();
  });
  document.getElementById('tbl-body').addEventListener('click', function (e) {
    var btn = e.target.closest('button[data-act]');
    if (!btn) return;
    var id = Number(btn.getAttribute('data-id'));
    var row = rowsById[id];
    if (!row) return;
    var act = btn.getAttribute('data-act');
    if (act === 'detail') openDetail(row, true);
    else if (RO) return;
    else if (act === 'vip') toggleVip(row);
    else if (act === 'phone') startPhoneOne(row);
    else if (act === 'edit') openEdit(row);
    else if (act === 'del') removeRow(row);
  });

  var chkAllEl = document.getElementById('chk-all');
  if (chkAllEl) chkAllEl.addEventListener('change', function () {
    var checked = this.checked;
    var h = document.getElementById('chk-all-head'); if (h) h.checked = checked;
    document.querySelectorAll('#tbl-body .row-chk').forEach(function (cb) {
      cb.checked = checked;
      var id = Number(cb.getAttribute('data-id'));
      if (checked) selected.add(id); else selected.delete(id);
    });
    updateSelCount();
  });

  // ---------- 筛选 / 重置 ----------
  document.getElementById('btn-search').onclick = function () { readFilters(); load(1); };
  document.getElementById('f-q').addEventListener('keydown', function (e) { if (e.key === 'Enter') { readFilters(); load(1); } });
  document.getElementById('f-status').onchange = function () { readFilters(); load(1); };
  document.getElementById('f-alarm').onchange = function () { readFilters(); load(1); };
  document.getElementById('f-vip').onchange = function () { readFilters(); load(1); };
  document.getElementById('f-sort').onchange = function () { readFilters(); load(1); };
  document.getElementById('f-pagesize').onchange = function () {
    S.ps = normalizePs(this.value) || '50';
    localStorage.setItem('qa_page_size', S.ps);
    syncPsSelect();
    load(1);
  };
  document.getElementById('f-missing').onchange = function () { readFilters(); load(1); };
  document.getElementById('btn-reset').onclick = function () {
    ['f-q', 'f-stale', 'f-group', 'f-owner'].forEach(function (id) { document.getElementById(id).value = ''; });
    S.focus = 0;
    ['f-status', 'f-alarm', 'f-sort', 'f-vip'].forEach(function (id) { document.getElementById(id).value = ''; });
    document.getElementById('f-missing').checked = false;
    readFilters(); load(1);
  };

  // ---------- 任务条 ----------
  function showJob(job) {
    curJob = job;
    var bar = document.getElementById('job-bar');
    if (!bar) return;
    if (!job) { bar.style.display = 'none'; return; }
    bar.style.display = 'block';
    document.getElementById('job-progress').innerHTML = QA.progressHtml(job);
    document.getElementById('job-link').href = '/admin/jobs?job=' + job.id;
    var running = ['running', 'queued', 'paused'].indexOf(job.status) >= 0;
    var ja = document.getElementById('job-actions');
    if (ja) ja.style.display = running ? 'flex' : 'none';
    var pb = bar.querySelector('[data-jact=pause]'), rb = bar.querySelector('[data-jact=resume]');
    if (pb && rb) {
      if (curJob && curJob.status === 'paused') { pb.style.display = 'none'; rb.style.display = ''; }
      else { pb.style.display = ''; rb.style.display = 'none'; }
    }
  }
  var jobActionsEl = document.getElementById('job-actions');
  if (jobActionsEl) jobActionsEl.addEventListener('click', async function (e) {
    var b = e.target.closest('button[data-jact]');
    if (!b || !curJob) return;
    var a = b.getAttribute('data-jact');
    if (a === 'hide') { showJob(null); return; }
    try {
      var r = await QA.api('/api/admin/jobs/' + curJob.id + '/' + a, { method: 'POST', body: {} });
      QA.toast(r.message || '已发送指令', 'success');
      showJob(r.job || curJob);
    } catch (ex) { QA.toast(ex.message, 'error'); }
  });

  function watchJob(jobId, toastOnDone) {
    if (jobStop) { jobStop(); jobStop = null; }
    jobStop = QA.pollJob(jobId, function (job) {
      showJob(job);
      if (job.status === 'done') {
        if (toastOnDone) QA.toast(job.message || '任务完成', 'success', 5000);
        load(S.page);
      } else if (job.status === 'failed') {
        QA.toast(job.message || '任务失败', 'error', 6000);
        load(S.page);
      }
    }, 1500);
  }

  async function checkActiveJob() {
    try {
      var r = await QA.api('/api/admin/jobs?limit=10');
      var j = (r.items || []).find(function (x) { return ['refresh', 'phone', 'detail'].indexOf(x.kind) >= 0 && ['running', 'queued', 'paused'].indexOf(x.status) >= 0; });
      if (j) watchJob(j.id, true);
    } catch (e) {}
  }

  async function startJobReq(url, body, okPrefix) {
    try {
      var r = await QA.api(url, { method: 'POST', body: body || {} });
      QA.toast(r.message || (okPrefix || '任务已创建'), 'success');
      if (r.job_id) watchJob(r.job_id, true);
      return r;
    } catch (e) {
      if (e.status === 409) {
        QA.toast(e.message, 'warn');
        if (e.data && e.data.active_job_id) watchJob(e.data.active_job_id, true);
      } else QA.toast(e.message, 'error');
      return null;
    }
  }

  function selIds() { return Array.from(selected); }

  if (!RO) {
  document.getElementById('btn-refresh-sel').onclick = function () {
    if (!selected.size) { QA.toast('请先勾选公司', 'warn'); return; }
    startJobReq('/api/admin/companies/refresh', { ids: selIds() });
  };
  document.getElementById('btn-refresh-all').onclick = async function () {
    if (!(await QA.confirmBox('将对「全部公司」发起四库平台查询，数量大时耗时较长（受平台限流影响）。\n可在「系统设置 → 定时查询」里调整每家公司间隔、批次、每日上限等参数。\n\n确认现在开始？'))) return;
    startJobReq('/api/admin/companies/refresh', { scope: 'all' });
  };
  document.getElementById('btn-refresh-stale').onclick = function () {
    var d = document.getElementById('f-stale').value.trim() || '30';
    startJobReq('/api/admin/companies/refresh', { scope: 'stale', override: { stale_days: Number(d) } });
  };
  document.getElementById('btn-refresh-missing').onclick = function () {
    startJobReq('/api/admin/companies/refresh', { scope: 'missing' });
  };
  document.getElementById('btn-refresh-failed').onclick = function () {
    startJobReq('/api/admin/companies/refresh', { scope: 'failed' });
  };
  document.getElementById('btn-refresh-vip').onclick = function () {
    startJobReq('/api/admin/companies/refresh', { scope: 'vip' });
  };
  document.getElementById('btn-phone-sel').onclick = function () {
    if (!selected.size) { QA.toast('请先勾选公司', 'warn'); return; }
    startJobReq('/api/admin/company-phone/refresh-batch', { ids: selIds() });
  };
  document.getElementById('btn-export-xlsx').onclick = function () {
    var ids = selIds();
    var o = Object.assign(queryObj(), { format: 'xlsx' });
    if (ids.length) o.ids = ids.join(',');
    location.href = '/api/admin/companies/export?' + qs(o);
  };
  document.getElementById('btn-export-csv').onclick = function () {
    var ids = selIds();
    var o = Object.assign(queryObj(), { format: 'csv' });
    if (ids.length) o.ids = ids.join(',');
    location.href = '/api/admin/companies/export?' + qs(o);
  };
  document.getElementById('btn-del-sel').onclick = async function () {
    if (!selected.size) { QA.toast('请先勾选公司', 'warn'); return; }
    if (!(await QA.confirmBox('确定删除选中的 ' + selected.size + ' 家公司吗？删除后其详尽信息也会一并删除（可先做备份）。'))) return;
    try {
      var r = await QA.api('/api/admin/companies/delete', { method: 'POST', body: { ids: selIds() } });
      QA.toast(r.message, 'success'); selected.clear(); updateSelCount(); load(S.page);
    } catch (e) { QA.toast(e.message, 'error'); }
  };
  document.getElementById('btn-add').onclick = openAdd;
  document.getElementById('btn-account-import').onclick = openAccountImport;
  }

  document.getElementById('btn-detail-sel').onclick = function () {
    if (!selected.size) { QA.toast('请先勾选一家或多家公司', 'warn'); return; }
    var ids = selIds();
    if (ids.length === 1) {
      var row = rowsById[ids[0]];
      if (row) openDetail(row, true);
      return;
    }
    startDetailBatch(ids);
  };
  document.getElementById('btn-columns').onclick = openColumns;


  // ---------- 录入 ----------
  function openAdd() {
    var m = QA.modal({
      title: '录入已售公司（统一社会信用代码）', size: 'mid',
      body: '<div class="small muted mb8">每行一个统一社会信用代码（18 位，字母大写/小写均可）；也支持用空格、逗号、分号分隔或直接粘贴 Excel 一列。</div>' +
        '<textarea id="add-codes" rows="9" placeholder="例如：\n91411500MA3X9RPP9R\n91410100XXXXXXXXXX"></textarea>' +
        '<div class="form-row mt12" style="max-width:420px"><label>备注（可选，写入每条记录的「备注」列）</label><input type="text" id="add-note" placeholder="如：2026-12 已售"></div>' +
        '<label class="inline mt12"><input type="checkbox" id="add-refresh" checked> 录入后立即发起平台查询（新增的公司）</label>' +
        '<div class="small muted mt8">查重说明：库中已存在或本次输入重复的统一社会信用代码会直接跳过，不会重复录入；查询后四库平台没有任何信息的公司会自动纳入「异常公司」，由管理员人工处理。</div>' +
        '<div id="add-result" class="mt12"></div>',
      footer: '<button class="btn" data-act="cancel">关闭</button><button class="btn primary" data-act="ok">录入</button>'
    });
    m.foot.querySelector('[data-act=cancel]').onclick = m.close;
    m.foot.querySelector('[data-act=ok]').onclick = async function () {
      var codes = document.getElementById('add-codes').value;
      var note = document.getElementById('add-note').value.trim();
      var resBox = document.getElementById('add-result');
      if (!codes.trim()) { QA.toast('请输入统一社会信用代码', 'warn'); return; }
      try {
        var r = await QA.api('/api/admin/companies', { method: 'POST', body: { codes: codes, note: note } });
        var h = '<div class="banner ' + (r.added.length ? 'success' : 'warn') + '" style="margin-bottom:6px">' + QA.esc(r.message) + '</div>';
        if (r.exists && r.exists.length) h += '<div class="small muted">已存在（已跳过）：' + QA.esc(r.exists.join('、')) + '</div>';
        if (r.duplicates && r.duplicates.length) h += '<div class="small muted">本次输入重复（已跳过）：' + QA.esc(r.duplicates.join('、')) + '</div>';
        if (r.invalid && r.invalid.length) h += '<div class="small" style="color:#b45309">格式无效（已忽略）：' + QA.esc(r.invalid.join('、')) + '</div>';
        resBox.innerHTML = h;
        QA.toast(r.message, r.added.length ? 'success' : 'warn');
        if (r.added && r.added.length) {
          document.getElementById('add-codes').value = '';
          load(S.page);
          if (document.getElementById('add-refresh').checked) {
            var base = (r.added || []).slice(0, 50);
            if (base.length) {
              await startJobReq('/api/admin/companies/refresh', { codes: base });
              m.close();
            }
          }
        }
      } catch (e) { QA.toast(e.message, 'error'); }
    };
  }

  // ---------- 编辑 ----------
  function openEdit(row) {
    var m = QA.modal({
      title: '编辑公司信息 · ' + (row.name || row.credit_code), size: 'mid',
      body: '<div class="form-grid">' +
        '<div class="form-row"><label>统一社会信用代码</label><input type="text" value="' + QA.esc(row.credit_code) + '" disabled></div>' +
        '<div class="form-row"><label>公司名称</label><input type="text" id="e-name" value="' + QA.esc(row.name || '') + '"></div>' +
        '<div class="form-row"><label>法定代表人</label><input type="text" id="e-legal" value="' + QA.esc(row.legal_rep || '') + '"></div>' +
        '<div class="form-row"><label>电话（手动填写/修正）</label><input type="text" id="e-phone" value="' + QA.esc(row.phone || '') + '"></div>' +
        '<div class="form-row"><label>售出日期</label><input type="date" id="e-sold" value="' + QA.esc((row.sold_at || '').slice(0, 10)) + '"></div>' +
        '<div class="form-row"><label>备注</label><input type="text" id="e-note" value="' + QA.esc(row.note || '') + '"></div>' +
        '<div class="form-row"><label>客户分组</label><input type="text" id="e-group" value="' + QA.esc(row.group_name || '') + '" placeholder="例如：河南一组 / 重点客户"></div>' +
        '<div class="form-row"><label>负责人</label><input type="text" id="e-owner" value="' + QA.esc(row.owner || '') + '" placeholder="填写负责跟进的同事姓名"></div>' +
        '</div>' +
        '<div class="subhead">公司账号信息（仅管理端可见，不下发给客户端）</div>' +
        '<div class="form-grid">' +
        '<div class="form-row"><label>政务网账号</label><input type="text" id="e-gov-account" value="' + QA.esc(row.gov_account || '') + '" autocomplete="off"></div>' +
        '<div class="form-row"><label>政务网密码</label><input type="text" id="e-gov-password" value="' + QA.esc(row.gov_password || '') + '" autocomplete="off"></div>' +
        '<div class="form-row"><label>三类人员延期账号</label><input type="text" id="e-delay-account" value="' + QA.esc(row.delay_account || '') + '" autocomplete="off"></div>' +
        '<div class="form-row"><label>三类人员延期密码</label><input type="text" id="e-delay-password" value="' + QA.esc(row.delay_password || '') + '" autocomplete="off"></div>' +
        '</div><div class="form-row check mt8"><input type="checkbox" id="e-vip"' + (row.vip ? ' checked' : '') + '><label for="e-vip">加入 VIP 客户组（每天自动更新四库信息；异常名单命中、人员证书到期与安许/资质到期前半年会在主页提示）</label></div>' +
        '<div class="small muted mt8">提示：平台字段（资质、安许、人员等）以四库平台查询结果为准，这里仅用于手工维护的名称/法人/电话/备注/分组/账号等信息。</div>',
      footer: '<button class="btn" data-act="cancel">取消</button><button class="btn primary" data-act="ok">保存</button>'
    });
    m.foot.querySelector('[data-act=cancel]').onclick = m.close;
    m.foot.querySelector('[data-act=ok]').onclick = async function () {
      var body = {
        name: document.getElementById('e-name').value.trim(),
        legal_rep: document.getElementById('e-legal').value.trim(),
        note: document.getElementById('e-note').value.trim(),
        sold_at: document.getElementById('e-sold').value.trim(),
        group_name: document.getElementById('e-group').value.trim(),
        owner: document.getElementById('e-owner').value.trim(),
        gov_account: document.getElementById('e-gov-account').value.trim(),
        gov_password: document.getElementById('e-gov-password').value,
        delay_account: document.getElementById('e-delay-account').value.trim(),
        delay_password: document.getElementById('e-delay-password').value
      };
      var ph = document.getElementById('e-phone').value.trim();
      if (ph !== (row.phone || '')) body.phone = ph;
      try {
        var r = await QA.api('/api/admin/companies/' + row.id, { method: 'PATCH', body: body });
        var wantVip = document.getElementById('e-vip').checked;
        if (!!row.vip !== wantVip) {
          await QA.api('/api/admin/companies/' + row.id + '/vip', { method: 'POST', body: { vip: wantVip } });
        }
        QA.toast(r.message || '已保存', 'success'); m.close(); load(S.page);
      } catch (e) { QA.toast(e.message, 'error'); }
    };
  }

  async function removeRow(row) {
    if (!(await QA.confirmBox('确定删除「' + (row.name || row.credit_code) + '」吗？其详尽信息也会一并删除（可先做备份）。'))) return;
    try {
      var r = await QA.api('/api/admin/companies/delete', { method: 'POST', body: { ids: [row.id] } });
      selected.delete(row.id); updateSelCount();
      QA.toast(r.message, 'success'); load(S.page);
    } catch (e) { QA.toast(e.message, 'error'); }
  }

  // ---------- VIP 客户组 ----------
  async function toggleVip(row) {
    var next = !row.vip;
    var msg = next ? '将「' + (row.name || row.credit_code) + '」加入 VIP 客户组？\n加入后：每天按设置自动更新四库信息；异常名单命中、安许/资质到期前半年会在主页提示。'
                   : '将「' + (row.name || row.credit_code) + '」移出 VIP 客户组？';
    if (!(await QA.confirmBox(msg))) return;
    try {
      var r = await QA.api('/api/admin/companies/' + row.id + '/vip', { method: 'POST', body: { vip: next } });
      QA.toast(r.message || '已更新', 'success'); load(S.page);
    } catch (e) { QA.toast(e.message, 'error'); }
  }

  // ---------- 电话 ----------
  function startPhoneOne(row) {
    startJobReq('/api/admin/company-phone/refresh', { id: row.id });
  }

  // ---------- 批量导入公司账号密码 ----------
  function openAccountImport() {
    var m = QA.modal({
      title: '批量导入公司账号密码', size: 'mid',
      body: '<div class="small muted mb8">支持 Excel（.xlsx）或 CSV 文件；优先按「统一社会信用代码」匹配公司库，未填信用代码或未匹配到时按「公司名称」匹配（支持全称或常用简称，自动补全公司全称）。只有唯一匹配到公司才导入，匹配不到或匹配到多家直接不导入；只更新填写了内容的账号/密码列，空白列不覆盖原内容。</div>' +
        '<div class="toolbar mb8">' +
        '<a class="btn blue" href="/api/admin/companies/account-import/template">下载导入模板（已预填现有公司）</a>' +
        '<span class="small muted">模板已带系统内公司的信用代码和名称，填好账号密码后直接上传即可。</span></div>' +
        '<div class="form-row"><label>选择填写好的模板文件</label><input type="file" id="acc-import-file" accept=".xlsx,.csv"></div>' +
        '<div class="small muted mt8">包含列：统一社会信用代码、公司名称（可选，可填简称）、政务网账号、政务网密码、三类人员延期账号、三类人员延期密码。单次最多 5000 行，文件不超过 10MB；未匹配到的公司不会自动新增，会列入失败明细。</div>' +
        '<div id="acc-import-result" class="mt12"></div>',
      footer: '<button class="btn" data-act="cancel">关闭</button><button class="btn primary" data-act="ok">开始导入</button>'
    });
    m.foot.querySelector('[data-act=cancel]').onclick = m.close;
    var okBtn = m.foot.querySelector('[data-act=ok]');
    okBtn.onclick = function () {
      var input = m.body.querySelector('#acc-import-file');
      var file = input && input.files && input.files[0];
      if (!file) { QA.toast('请先选择填写好的模板文件', 'warn'); return; }
      if (file.size > 10 * 1024 * 1024) { QA.toast('文件不能超过 10MB', 'warn'); return; }
      var box = m.body.querySelector('#acc-import-result');
      box.innerHTML = '<div class="small muted">正在读取并导入，请稍候…</div>';
      okBtn.disabled = true;
      var reader = new FileReader();
      reader.onerror = function () { okBtn.disabled = false; box.innerHTML = ''; QA.toast('读取文件失败，请重新选择', 'error'); };
      reader.onload = async function () {
        var b64 = String(reader.result || '');
        var idx = b64.indexOf(',');
        if (idx >= 0) b64 = b64.slice(idx + 1);
        try {
          var r = await QA.api('/api/admin/companies/account-import', {
            method: 'POST', body: { filename: file.name, data_base64: b64 }
          });
          var html = '<div class="pill ' + ((r.error_count || r.failed) ? 'amber' : 'green') + '">' + QA.esc(r.message || '导入完成') + '</div>';
          if (r.name_matches && r.name_matches.length) {
            html += '<div class="small muted mt8">按公司名称匹配并补全公司名称（最多显示前 200 条，共 ' + (r.name_match_count || r.matched_by_name || r.name_matches.length) + ' 条）：</div>' +
              '<div class="table-wrap mt8" style="max-height:200px;overflow:auto"><table class="data"><thead><tr>' +
              '<th>行号</th><th>填写的公司名称</th><th>匹配到的公司全称</th><th>统一社会信用代码</th></tr></thead><tbody>';
            r.name_matches.forEach(function (m) {
              html += '<tr><td>' + QA.esc(m.row || '') + '</td><td>' + QA.esc(m.input_name || '') + '</td><td>' +
                QA.esc(m.company_name || '') + '</td><td>' + QA.esc(m.credit_code || '') + '</td></tr>';
            });
            html += '</tbody></table></div>';
          }
          if (r.errors && r.errors.length) {
            html += '<div class="small muted mt8">失败明细（最多显示前 200 条，共 ' + (r.error_count || r.failed || 0) + ' 条）：</div>' +
              '<div class="table-wrap mt8" style="max-height:240px;overflow:auto"><table class="data"><thead><tr>' +
              '<th>行号</th><th>统一社会信用代码</th><th>公司名称</th><th>失败原因</th></tr></thead><tbody>';
            r.errors.forEach(function (e) {
              html += '<tr><td>' + QA.esc(e.row || '') + '</td><td>' + QA.esc(e.credit_code || '') + '</td><td>' +
                QA.esc(e.company_name || '') + '</td><td>' + QA.esc(e.error || '') + '</td></tr>';
            });
            html += '</tbody></table></div>';
          }
          box.innerHTML = html;
          QA.toast(r.message || '导入完成', (r.error_count || r.failed) ? 'warn' : 'success', 5000);
          load(S.page);
        } catch (e) {
          box.innerHTML = '';
          QA.toast(e.message || '导入失败', 'error', 5000);
        } finally {
          okBtn.disabled = false;
        }
      };
      reader.readAsDataURL(file);
    };
  }

  // ---------- 显示列设置 ----------
  function openColumns() {
    if (!S.allColumns) { QA.toast('数据尚未加载', 'warn'); return; }
    var cur = new Set((S.columns || []).map(function (c) { return c.key; }));
    var groups = {};
    var order = [];
    S.allColumns.forEach(function (c) {
      var g = c.group || '其他';
      if (!groups[g]) { groups[g] = []; order.push(g); }
      groups[g].push(c);
    });
    var html = '<div class="small muted mb8">勾选列表中要显示的列（顺序固定）。' + (RO ? '当前为客户端只读账号，保存后只影响客户端列表。' : '当前为管理端账号，保存后只影响管理端列表。') + '</div>';
    order.forEach(function (g) {
      html += '<div class="group-title">' + QA.esc(g) + '</div><div class="checks">';
      groups[g].forEach(function (c) {
        html += '<label><input type="checkbox" class="col-chk" data-g="' + QA.esc(g) + '" value="' + QA.esc(c.key) + '"' + (cur.has(c.key) ? ' checked' : '') + '> ' + QA.esc(c.label) + '</label>';
      });
      html += '</div>';
    });
    var psInit = (S.ps && S.ps !== 'all') ? S.ps : (S.pageSize || 50);
    html += '<div class="form-row mt12" style="max-width:240px"><label>每页显示条数（10 ~ 500）</label><input type="number" id="col-pagesize" min="10" max="500" value="' + psInit + '"><div class="desc">保存后会同时应用到顶部「每页显示」下拉框并记住该选择</div></div>';
    var m = QA.modal({
      title: (RO ? '客户端' : '管理端') + '自定义显示列', size: 'mid', body: html,
      footer: '<button class="btn" data-act="all">全选</button><button class="btn" data-act="none">清空</button><button class="btn" data-act="cancel">取消</button><button class="btn primary" data-act="ok">保存</button>'
    });
    m.foot.querySelector('[data-act=cancel]').onclick = m.close;
    m.foot.querySelector('[data-act=all]').onclick = function () { m.body.querySelectorAll('.col-chk').forEach(function (c) { c.checked = true; }); };
    m.foot.querySelector('[data-act=none]').onclick = function () { m.body.querySelectorAll('.col-chk').forEach(function (c) { c.checked = false; }); };
    m.foot.querySelector('[data-act=ok]').onclick = async function () {
      var chosen = [];
      m.body.querySelectorAll('.col-chk:checked').forEach(function (c) { chosen.push(c.value); });
      if (!chosen.length) { QA.toast('至少保留一列', 'warn'); return; }
      // 按 ALL_COLUMNS 原顺序排列
      var ordered = S.allColumns.map(function (c) { return c.key; }).filter(function (k) { return chosen.indexOf(k) >= 0; });
      var psVal = Number(document.getElementById('col-pagesize').value);
      if (!isFinite(psVal) || psVal < 10 || psVal > 500 || Math.floor(psVal) !== psVal) {
        QA.toast('每页显示条数请输入 10 ~ 500 的整数', 'warn'); return;
      }
      var pageSize = psVal;
      try {
        var r = await QA.api('/api/account/columns', { method: 'POST', body: { columns: ordered, page_size: pageSize } });
        S.pageSize = pageSize;
        S.ps = String(pageSize);
        localStorage.setItem('qa_page_size', S.ps);
        syncPsSelect();
        QA.toast(r.message || '已保存', 'success'); m.close(); load(1);
      } catch (e) { QA.toast(e.message, 'error'); }
    };
  }

  // ---------- 详尽信息 ----------
  function kindLabel(k) { var m = KIND_META.find(function (x) { return x.key === k; }); return m ? m.label : k; }

  async function openDetail(row, autoFetch, forceFetch) {
    var m = QA.modal({ title: '详尽信息 · ' + (row.name || row.credit_code), size: 'wide', body: '<div class="empty">加载中…</div>' });
    await renderDetail(m, row.id, !!autoFetch, !!forceFetch);
  }

  function kvRow(k, v) {
    return '<div class="k">' + QA.esc(k) + '</div><div>' + (v ? QA.esc(v) : '<span class="muted">—</span>') + '</div>';
  }

  function qualHtml(q) {
    var certs = (q && q.certs) || [];
    if (!certs.length) return '<div class="muted small">暂无资质证书信息</div>';
    var h = '';
    certs.forEach(function (c) {
      h += '<div class="card" style="padding:10px 12px;margin-bottom:10px">';
      h += '<div class="small" style="margin-bottom:6px"><b>' + QA.esc(c.cert_no || '（无编号）') + '</b>　发证机关：' + QA.esc(c.organ || '—') +
        '　发证日期：' + QA.esc(c.issue_date || '—') + '　有效期至：' + QA.esc(c.valid_until || '—') + '</div>';
      var items = c.items || [];
      if (items.length) {
        h += '<div class="table-wrap"><table class="data"><thead><tr><th>#</th><th>资质名称</th><th>等级</th><th>类别</th><th>状态</th></tr></thead><tbody>';
        items.forEach(function (it, i) {
          h += '<tr><td>' + (i + 1) + '</td><td class="wrap">' + QA.esc(it.name || '') + '</td><td>' + QA.esc(it.level || '') + '</td><td>' + QA.esc(it.category || '') + '</td><td>' +
            (it.abnormal ? '<span class="pill red">' + QA.esc(it.status || '异常') + '</span>' : '<span class="pill green">' + QA.esc(it.status || '正常') + '</span>') + '</td></tr>';
        });
        h += '</tbody></table></div>';
      }
      h += '</div>';
    });
    return h;
  }

  async function renderDetail(m, cid, autoFetch, forceFetch) {
    var d;
    try { d = await QA.api('/api/admin/companies/' + cid + '/detail'); }
    catch (e) { m.body.innerHTML = '<div class="empty">加载失败：' + QA.esc(e.message) + '</div>'; return; }
    var has = !!d.has_detail;
    var c = d.company || {};
    var html;
    html = '<div class="toolbar mb8">' +
      '<button class="btn primary small" id="dt-fetch">' + (has ? '重新获取详尽信息' : '获取详尽信息') + '</button>' +
      (has ? '<a class="btn blue small" target="_blank" href="/api/admin/companies/' + cid + '/detail.html">企业信息页（四库模板）</a>' : '') +
      (has && !RO ? '<a class="btn blue small" href="/api/admin/companies/' + cid + '/detail.html?download=1">下载企业信息页 HTML</a>' : '') +
      (has && !RO ? '<a class="btn blue small" href="/api/admin/companies/' + cid + '/detail.xlsx">导出 Excel（分表）</a>' : '') +
      '<span class="muted small" id="dt-msg">' + (has ? ('上次获取：' + QA.fmtTime(d.fetched_at)) : '尚未获取详尽信息，点击左侧按钮从四库平台抓取（注册人员 / 三类人员 / 特种工人 / 技术工人 / 职称人员）') + '</span>' +
      '</div><div id="dt-job"></div>';
    if (has) {
      var counts = d.counts || {};
      var q = d.qualifications || {};
      var stats = [
        ['资质项数', q.total || 0], ['异常标注（注册人员不足）', q.abnormal_count || 0],
        ['注册人员', counts.registered || 0], ['三类人员', counts.three_types || 0],
        ['特种工人', counts.special_workers || 0], ['技术工人', counts.technical_workers || 0],
        ['职称人员', counts.titles || 0],
      ];
      html += '<div class="stat-grid" style="margin-top:10px">';
      stats.forEach(function (it) {
        html += '<div class="stat" style="cursor:default"><div class="num">' + it[1] + '</div><div class="lbl">' + QA.esc(it[0]) + '</div></div>';
      });
      html += '</div>';
      html += '<div class="kv mb8" style="grid-template-columns:110px 1fr 110px 1fr">' +
        kvRow('公司名称', c.name) + kvRow('统一信用代码', c.credit_code) +
        kvRow('法定代表人', c.legal_rep) + kvRow('所在城市', c.city) +
        kvRow('地址', c.address) + kvRow('人员是否充足', c.personnel_sufficient) +
        kvRow('安许编号', c.safety_cert_no) + kvRow('安许有效期至', c.safety_valid_until) +
        kvRow('安许状态', c.safety_status) +
        kvRow('资质证书编号', c.qual_cert_nos) + kvRow('资质有效期至', c.qual_valid_until) +
        kvRow('电话', c.phone) + kvRow('资质状态', c.qual_status) + '</div>';

      // 资质
      html += '<div class="subhead" style="margin-top:6px">企业资质资格</div>' + qualHtml(d.qualifications);

      // 人员 tabs（注册人员 / 三类人员 / 特种工人 / 技术工人 / 职称人员）
      html += '<div class="subhead" style="margin-top:6px">人员明细（表格）</div>';
      html += '<div class="tabs" id="dt-tabs">';
      ['registered', 'three_types', 'special_workers', 'technical_workers', 'titles'].forEach(function (k, i) {
        html += '<button type="button" data-tab="' + k + '" class="' + (i === 0 ? 'active' : '') + '">' + QA.esc(kindLabel(k)) + '（' + (counts[k] || 0) + '）</button>';
      });
      html += '</div><div id="dt-panes">';
      ['registered', 'three_types', 'special_workers', 'technical_workers', 'titles'].forEach(function (k, i) {
        var meta = KIND_META.find(function (x) { return x.key === k; }) || { columns: [] };
        var cols = meta.columns.map(function (cc) { return { key: cc[0], label: cc[1] }; });
        var rows = (d.persons && d.persons[k]) || [];
        html += '<div class="tab-pane ' + (i === 0 ? 'active' : '') + '" data-pane="' + k + '">';
        if (!rows.length) html += '<div class="empty">暂无' + QA.esc(kindLabel(k)) + '数据</div>';
        else {
          html += '<div class="table-wrap" style="max-height:420px"><table class="data"><thead><tr><th>#</th>';
          cols.forEach(function (cc) { html += '<th>' + QA.esc(cc.label) + '</th>'; });
          html += '</tr></thead><tbody>';
          rows.forEach(function (p, idx) {
            html += '<tr><td>' + (idx + 1) + '</td>';
            cols.forEach(function (cc) {
              var v = cc.key === 'extra' ? (p.extra_text || '') : (p[cc.key] || '');
              html += '<td>' + (v !== '' ? QA.esc(v) : '<span class="muted">—</span>') + '</td>';
            });
            html += '</tr>';
          });
          html += '</tbody></table></div>';
        }
        html += '</div>';
      });
      html += '</div>';
    }
    if (!RO) html += '<div id="dt-ops"><div class="subhead">处置 / 附件 / 变更记录</div><div class="empty">加载中…</div></div>';
    m.body.innerHTML = html;
    if (!RO) renderCompanyOps(m, cid, d);

    var fetchBtn = m.body.querySelector('#dt-fetch');
    if (fetchBtn) fetchBtn.onclick = function () { startDetailJob(m, cid, fetchBtn); };
    var tabs = m.body.querySelector('#dt-tabs');
    if (tabs) tabs.addEventListener('click', function (e) {
      var b = e.target.closest('button[data-tab]'); if (!b) return;
      m.body.querySelectorAll('#dt-tabs button').forEach(function (x) { x.classList.toggle('active', x === b); });
      m.body.querySelectorAll('#dt-panes .tab-pane').forEach(function (p) { p.classList.toggle('active', p.getAttribute('data-pane') === b.getAttribute('data-tab')); });
    });
    if ((!has && autoFetch) || forceFetch) { if (fetchBtn) startDetailJob(m, cid, fetchBtn); }
  }

  async function renderCompanyOps(m, cid, detailData) {
    var box = m.body.querySelector('#dt-ops');
    if (!box) return;
    var o;
    try { o = await QA.api('/api/admin/companies/' + cid + '/ops'); }
    catch (e) { box.innerHTML = '<div class="subhead">处置 / 附件 / 变更记录</div><div class="empty">加载失败：' + QA.esc(e.message) + '</div>'; return; }
    if (!m.el.isConnected) return;
    var c = o.company || {}, act = o.action || {};
    var atts = o.attachments || [];
    var changes = o.changes || [];
    var cats = o.categories || [];
    var ACTION_LABELS = { pending: '待处理', contacted: '已联系客户', processing: '处理中', done: '已处理', ignored: '忽略/无需处理' };
    var h = '<div class="subhead" style="margin-top:14px">预警处置 / 客户信息</div>';
    h += '<div class="kv mb8" style="grid-template-columns:110px 1fr 110px 1fr">' +
      kvRow('客户分组', c.group_name) + kvRow('负责人', c.owner) +
      kvRow('预警处置状态', ACTION_LABELS[act.status || 'pending'] || act.status || '待处理') + kvRow('处置负责人', act.owner) +
      kvRow('处置说明', act.note) + kvRow('下次提醒', act.next_remind_at) + '</div>';
    h += '<div class="kv mb8" style="grid-template-columns:110px 1fr 110px 1fr">' +
      kvRow('政务网账号', c.gov_account) + kvRow('政务网密码', c.gov_password) +
      kvRow('三类人员延期账号', c.delay_account) + kvRow('三类人员延期密码', c.delay_password) + '</div>';
    if (detailData && detailData.company && detailData.company.id) {
      h += '<div class="small muted mb8">账号信息可在「编辑」中修改；客户端只读账号看不到这里的内容。</div>';
    }
    h += '<div class="subhead">附件归档（' + atts.length + '）</div>';
    h += '<div class="toolbar mb8">' +
      '<select id="dt-att-cat">' + cats.map(function (x) { return '<option value="' + QA.esc(x) + '">' + QA.esc(x) + '</option>'; }).join('') + '</select>' +
      '<input type="file" id="dt-att-file" multiple style="max-width:220px">' +
      '<input type="text" id="dt-att-note" placeholder="附件说明（可选）" style="width:180px">' +
      '<button class="btn small blue" id="dt-att-upload">上传归档</button></div>';
    if (atts.length) {
      h += '<div class="table-wrap mb8"><table class="data"><thead><tr><th>类型</th><th>文件名</th><th>大小</th><th>说明</th><th>上传时间</th><th>操作</th></tr></thead><tbody>';
      atts.forEach(function (a) {
        h += '<tr><td>' + QA.esc(a.category || '') + '</td><td class="wrap">' + QA.esc(a.filename || '') + '</td><td>' + Math.max(1, Math.round((a.size || 0) / 1024)) + ' KB</td>' +
          '<td class="wrap">' + QA.esc(a.note || '') + '</td><td class="small">' + QA.esc(QA.fmtTime(a.uploaded_at)) + '</td>' +
          '<td><a class="btn small blue" href="/api/admin/companies/' + cid + '/attachments/' + a.id + '/download">下载</a> ' +
          '<button class="btn small danger" data-att-del="' + a.id + '">删除</button></td></tr>';
      });
      h += '</tbody></table></div>';
    } else h += '<div class="small muted mb8">暂无附件。附件会随完整备份包一起进入异地备份。</div>';
    h += '<div class="subhead">公司数据变更记录（' + changes.length + '）</div>';
    if (changes.length) {
      h += '<div class="table-wrap"><table class="data"><thead><tr><th>时间</th><th>来源</th><th>字段</th><th>原值</th><th>新值</th></tr></thead><tbody>';
      changes.slice(0, 30).forEach(function (ch) {
        h += '<tr><td class="small">' + QA.esc(ch.changed_at || '') + '</td><td>' + QA.esc(ch.source || '') + '</td><td>' + QA.esc(ch.field || '') + '</td>' +
          '<td class="wrap">' + QA.esc(ch.old_value || '—') + '</td><td class="wrap">' + QA.esc(ch.new_value || '—') + '</td></tr>';
      });
      h += '</tbody></table></div>';
    } else h += '<div class="small muted">暂无变更记录（后续四库查询、详尽信息获取或人工编辑有变化时会自动记录）。</div>';
    box.innerHTML = h;

    var upBtn = box.querySelector('#dt-att-upload');
    if (upBtn) upBtn.onclick = async function () {
      var files = box.querySelector('#dt-att-file').files;
      if (!files || !files.length) { QA.toast('请选择要上传的附件', 'warn'); return; }
      var cat = box.querySelector('#dt-att-cat').value;
      var note = box.querySelector('#dt-att-note').value.trim();
      upBtn.disabled = true; upBtn.textContent = '上传中…';
      var okN = 0;
      try {
        for (var i = 0; i < files.length; i++) {
          var f = files[i];
          var res = await fetch('/api/admin/companies/' + cid + '/attachments?filename=' + encodeURIComponent(f.name) +
            '&category=' + encodeURIComponent(cat) + '&note=' + encodeURIComponent(note), {
            method: 'POST', headers: { 'Content-Type': f.type || 'application/octet-stream' }, body: f
          });
          var j = await res.json().catch(function () { return {}; });
          if (!res.ok) throw new Error(j.message || ('上传失败（' + res.status + '）'));
          okN++;
        }
        QA.toast('已上传归档 ' + okN + ' 个附件', 'success');
        renderCompanyOps(m, cid, detailData);
      } catch (e) {
        QA.toast(e.message, 'error');
        upBtn.disabled = false; upBtn.textContent = '上传归档';
      }
    };
    box.querySelectorAll('[data-att-del]').forEach(function (btn) {
      btn.onclick = async function () {
        if (!(await QA.confirmBox('确定删除该附件吗？删除后不可恢复。'))) return;
        try {
          await QA.api('/api/admin/companies/' + cid + '/attachments/' + btn.getAttribute('data-att-del'), { method: 'DELETE' });
          QA.toast('附件已删除', 'success'); renderCompanyOps(m, cid, detailData);
        } catch (e) { QA.toast(e.message, 'error'); }
      };
    });
  }

  function pollDetailJob(m, cid, jobId) {
    QA.pollJob(jobId, function (job) {
      if (!m.el.isConnected) return;
      var box = m.body.querySelector('#dt-job');
      if (!box) return;
      box.innerHTML = QA.progressHtml(job);
      if (job.status === 'done') {
        QA.toast(job.message || '详尽信息获取完成', 'success', 5000);
        renderDetail(m, cid);
        load(S.page);
      } else if (job.status === 'failed') {
        QA.toast('获取失败：' + (job.message || ''), 'error', 6000);
        renderDetail(m, cid);
      }
    }, 1500);
  }

  async function startDetailJob(m, cid, btn) {
    var origText = btn.textContent;
    btn.disabled = true; btn.textContent = '正在创建任务…';
    try {
      var r = await QA.api('/api/admin/companies/' + cid + '/detail', { method: 'POST', body: {} });
      btn.textContent = '获取任务已启动'; pollDetailJob(m, cid, r.job_id);
    } catch (e) {
      if (e.status === 409 && e.data && e.data.auto_job) {
        QA.toast(e.message, 'warn', 6000);
        btn.disabled = false; btn.textContent = origText;
        return;
      }
      var jid = e.data && (e.data.job_id || e.data.active_job_id);
      if (e.status === 409 && jid) {
        QA.toast(e.message, 'warn'); btn.textContent = '已有任务在进行中…'; pollDetailJob(m, cid, jid);
      } else { QA.toast(e.message, 'error'); btn.disabled = false; btn.textContent = origText; }
    }
  }

  function watchDetailBatchQuietly(jobId) {
    if (jobStop) { jobStop(); jobStop = null; }
    jobStop = QA.pollJob(jobId, function (job) {
      if (job.status === 'done') {
        QA.toast(job.message || '详尽信息获取完成', 'success', 5000);
        load(S.page);
      } else if (job.status === 'failed' || job.status === 'cancelled') {
        QA.toast(job.message || '获取失败', 'error', 6000);
        load(S.page);
      }
    }, 1500);
  }

  async function startDetailBatch(ids) {
    try {
      var r = await QA.api('/api/admin/companies/detail-batch', { method: 'POST', body: { ids: ids } });
      QA.toast(r.message || '已开始批量获取详尽信息', 'success');
      if (RO) watchDetailBatchQuietly(r.job_id); else watchJob(r.job_id, true);
    } catch (e) {
      var jid = e.data && (e.data.job_id || e.data.active_job_id);
      if (e.status === 409 && jid) {
        QA.toast(e.message, 'warn');
        if (RO) watchDetailBatchQuietly(jid); else watchJob(jid, true);
      } else QA.toast(e.message, 'error');
    }
  }

  // ---------- 启动 ----------
  load(1).then(function () { if (!RO) checkActiveJob(); });
})();
