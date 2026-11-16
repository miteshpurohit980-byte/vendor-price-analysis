/* ---------------- vendor price analysis - fullstack frontend ----------------
   Presentation only. The Flask backend owns login, validation, Excel parsing,
   all calculations and the Excel export (see backend/app.py + transform.py). */
var state = { rows: [], stats: null, filter: 'all', search: '', sortCol: -1, sortDir: 1, sourceName: '', vcrit: 'spend', records: [], mode: 'legacy', username: '', role: '', csrf: '' };

/* Every mutation goes through api(): the server requires the custom-header
   marker on all writes and the session-bound CSRF token on authed writes. */
function api(url, opts) {
  opts = opts || {};
  var headers = opts.headers || {};
  headers['X-Requested-With'] = 'XMLHttpRequest';
  if (state.csrf) headers['X-CSRF-Token'] = state.csrf;
  if (opts.body && !(opts.body instanceof FormData) && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
  opts.headers = headers;
  return fetch(url, opts);
}

var GRID_COLS = [
  { key: 'account', label: 'Vendor Account' },
  { key: 'vendor', label: 'Vendor Name' },
  { key: 'item', label: 'Item number' },
  { key: 'product', label: 'Product name', cls: 'product' },
  { key: 'qty', label: 'Quantity', num: true },
  { key: 'unit', label: 'Unit' },
  { key: 'purchase', label: 'Purchase (₹)', num: true },
  { key: 'price2', label: 'Price in Aug 2026 (₹)', num: true },
  { key: 'price1', label: 'Price in 2025 (₹)', num: true },
  { key: 'diff', label: 'Difference (₹)', num: true },
  { key: 'pl', label: 'Profit/Loss (₹)', num: true },
  { key: 'pct', label: 'Percentage', num: true },
  { key: 'remarks', label: 'Remarks' }
];

function inr(v, dec) {
  if (v == null) return '—';
  return Number(v).toLocaleString('en-IN', { minimumFractionDigits: dec == null ? 2 : dec, maximumFractionDigits: dec == null ? 2 : dec });
}
function inrShort(v) {
  var a = Math.abs(v);
  if (a >= 1e7) return '₹' + (v / 1e7).toFixed(2) + ' Cr';
  if (a >= 1e5) return '₹' + (v / 1e5).toFixed(2) + ' L';
  return '₹' + inr(v, 0);
}
function pctFmt(v) { return v == null ? '—' : (v * 100).toFixed(1) + '%'; }
function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
/* ---------- login (server-verified) ---------- */
function showApp() {
  document.getElementById('loginView').style.display = 'none';
  document.getElementById('appView').style.display = 'block';
}
document.getElementById('loginForm').addEventListener('submit', function (e) {
  e.preventDefault();
  var u = document.getElementById('username').value.trim();
  var p = document.getElementById('password').value;
  fetch('api/login', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify({ username: u, password: p }) })
    .then(function (r) {
      if (r.ok) location.reload();
      else document.getElementById('loginError').style.display = 'block';
    })
    .catch(function () { document.getElementById('loginError').style.display = 'block'; });
});
document.getElementById('logoutBtn').addEventListener('click', function () {
  fetch('api/logout').then(function () { location.reload(); });
});

/* ---------- data: everything comes from the server ---------- */
function loadAnalysis(payload) {
  state.rows = payload.rows || [];
  state.stats = payload.stats;
  state.records = payload.records || [];
  state.sourceName = payload.source;
  state.vendorSummary = payload.vendorSummary || {};
  state.period1 = payload.period1;
  state.period2 = payload.period2;
  state.sortCol = -1; state.sortDir = 1;
  fillVendorSelect();
  renderAll();
}
function fetchAnalysis() {
  return fetch('api/analysis').then(function (r) { return r.ok ? r.json() : null; }).then(function (p) {
    if (p) loadAnalysis(p);
  });
}
function fillVendorSelect() {
  var sel = document.getElementById('afVendor');
  var seen = {};
  var opts = [];
  state.rows.forEach(function (r) {
    if (r._added) return;
    if (!seen[r.vendor]) { seen[r.vendor] = 1; opts.push({ name: r.vendor, account: r.account }); }
  });
  opts.sort(function (a, b) { return a.name.localeCompare(b.name); });
  sel.innerHTML = opts.map(function (o) { return '<option value="' + esc(o.name) + '" data-acct="' + esc(o.account) + '">' + esc(o.name) + '</option>'; }).join('') +
    '<option value="__new">+ New vendor</option>';
  document.getElementById('afAccount').value = opts.length ? opts[0].account : '';
  document.getElementById('afVendorNew').style.display = sel.value === '__new' ? 'block' : 'none';
}
document.getElementById('afVendor').addEventListener('change', function (e) {
  var opt = e.target.options[e.target.selectedIndex];
  var isNew = e.target.value === '__new';
  document.getElementById('afVendorNew').style.display = isNew ? 'block' : 'none';
  if (isNew) { document.getElementById('afAccount').value = ''; document.getElementById('afVendorNew').focus(); }
  else document.getElementById('afAccount').value = opt.getAttribute('data-acct') || '';
});
document.getElementById('addForm').addEventListener('submit', function (e) {
  e.preventDefault();
  var vendor = document.getElementById('afVendor').value;
  if (vendor === '__new') vendor = document.getElementById('afVendorNew').value.trim();
  var body = {
    vendor: vendor,
    account: document.getElementById('afAccount').value.trim(),
    item: document.getElementById('afItem').value.trim(),
    product: document.getElementById('afProduct').value.trim(),
    unit: document.getElementById('afUnit').value.trim(),
    qty: document.getElementById('afQty').value,
    purchase: document.getElementById('afPurchase').value,
    price1: document.getElementById('afPrice1').value
  };
  api('api/records', { method: 'POST', body: JSON.stringify(body) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (res) {
      if (!res.ok) { alert(res.j.error || 'Could not add that record.'); return; }
      loadAnalysis(res.j);
      e.target.reset();
      document.getElementById('afVendorNew').style.display = 'none';
      fillVendorSelect();
      document.getElementById('addedNote').textContent = 'Added item ' + body.item + ' for ' + body.vendor + '.';
    })
    .catch(function () { alert('Could not reach the server.'); });
});
function renderAddedList() {
  var box = document.getElementById('addedList');
  if (!state.records.length) { box.innerHTML = ''; return; }
  box.innerHTML = state.records.map(function (r, i) {
    return '<div class="added-item"><span class="dot"></span><span><b>' + esc(r.item) + '</b> · ' + esc(r.product) +
      ' · ' + esc(r.vendor) + ' · ₹' + inr(parseFloat(r.purchase)) + '</span>' +
      '<button class="del" data-i="' + i + '" type="button">Remove</button></div>';
  }).join('') + '<button class="btn" id="clearAdded" type="button" style="margin-top:4px">Clear all added records</button>';
  Array.prototype.forEach.call(box.querySelectorAll('.del'), function (b) {
    b.addEventListener('click', function () {
      api('api/records/' + b.getAttribute('data-i'), { method: 'DELETE' })
        .then(function (r) { return r.json(); }).then(loadAnalysis);
    });
  });
  document.getElementById('clearAdded').addEventListener('click', function () {
    api('api/records', { method: 'DELETE' })
      .then(function (r) { return r.json(); }).then(loadAnalysis);
  });
}

/* ---------- upload: the server parses the workbook ---------- */
document.getElementById('fileInput').addEventListener('change', function (e) {
  var f = e.target.files[0];
  if (!f) return;
  var fd = new FormData();
  fd.append('file', f);
  api('api/upload', { method: 'POST', body: fd })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (res) {
      if (!res.ok) { alert(res.j.error || 'Could not read that file.'); return; }
      loadAnalysis(res.j);
      var note = document.getElementById('loadNote');
      if (!note) {
        note = document.createElement('span'); note.id = 'loadNote';
        document.querySelector('.topbar .title').appendChild(note);
      }
      note.textContent = 'Loaded ' + f.name;
    })
    .catch(function () { alert('Could not reach the server.'); });
  e.target.value = '';
});

/* ---------- download: the server builds the workbook ---------- */
document.getElementById('downloadBtn').addEventListener('click', function () {
  window.location = 'api/download';
});

/* ---------- rendering ---------- */
function renderAll() {
  var has = state.rows.length > 0;
  document.getElementById('emptyState').style.display = has ? 'none' : '';
  document.getElementById('dataView').style.display = has ? '' : 'none';
  document.getElementById('dataView2').style.display = has ? '' : 'none';
  document.getElementById('downloadBtn').disabled = !has;
  renderAddedList();
  if (!has) { document.getElementById('sourceNote').textContent = ''; return; }
  renderKpis(); renderTakeaways(); renderVendors(); renderMovement(); renderTop(); renderGrid();
  document.getElementById('sourceNote').textContent =
    (state.sourceName ? 'Source: ' + state.sourceName + ' · ' : '') +
    'Period 1: ' + state.period1 +
    ' · Period 2: ' + state.period2 + ' · Values in INR.';
}

document.getElementById('emptyAddBtn').addEventListener('click', function () {
  document.getElementById('addCard').scrollIntoView({ behavior: 'smooth' });
});

function renderKpis() {
  var s = state.stats;
  var vendorCount = Object.keys(s.vendors).length;
  var vendorNote = s.vendorsTotal && s.vendorsTotal !== vendorCount
    ? s.itemCount + ' items · ' + s.vendorsActive + ' of ' + s.vendorsTotal + ' vendors bought in Aug'
    : s.itemCount + ' items · ' + vendorCount + ' vendors';
  var cards = [
    { label: 'August 2026 spend', value: inrShort(s.totalSpend),
      note: vendorNote },
    { label: 'Extra cost from price increases', value: inrShort(s.extraCost), neg: true,
      note: 'vs the same quantities at 2025 prices' },
    { label: 'Items that cost more', value: s.upCount + ' of ' + s.comparableCount,
      note: s.flatCount + ' unchanged · ' + s.downCount + ' cheaper' },
    { label: 'Spend without 2025 baseline', value: inrShort(s.newSpend),
      note: s.newCount + ' items with no 2025 record · ' + Math.round(s.newSpend / s.totalSpend * 100) + '% of spend' }
  ];
  document.getElementById('kpis').innerHTML = cards.map(function (c) {
    return '<div class="kpi"><div class="label">' + c.label + '</div>' +
      '<div class="value' + (c.neg ? ' neg' : '') + '">' + c.value + '</div>' +
      '<div class="note">' + c.note + '</div></div>';
  }).join('');
}

function renderTakeaways() {
  var s = state.stats;
  var vs = Object.keys(s.vendors).map(function (k) { return s.vendors[k]; });
  vs.sort(function (a, b) { return b.extra - a.extra; });
  var topV = vs[0];
  var topName = Object.keys(s.vendors).filter(function (k) { return s.vendors[k] === topV; })[0];
  var pctOfImpact = s.extraCost ? Math.round(topV.extra / s.extraCost * 100) : 0;
  var basketPct = s.baselineSpend ? Math.round(s.extraCost / s.baselineSpend * 100) : 0;
  var newShare = Math.round(s.newSpend / s.totalSpend * 100);
  document.getElementById('takeaways').innerHTML =
    '<li>In August 2026 the company spent <strong>' + inrShort(s.totalSpend) + '</strong> across <strong>' +
      s.itemCount + ' items</strong> from <strong>' + vs.length + ' vendors</strong>.</li>' +
    '<li>Of the <strong>' + s.comparableCount + '</strong> items also bought in 2025, <strong>' + s.upCount +
      ' cost more per unit and ' + s.downCount + ' cost less</strong>. At 2025 prices the same August quantities would have cost about <strong>' +
      inrShort(s.extraCost) + '</strong> less - roughly ' + basketPct + '% of that basket.</li>' +
    '<li><strong>' + esc(topName) + '</strong> alone accounts for <strong>' + inrShort(topV.extra) + '</strong> (' +
      pctOfImpact + '%) of the increase - the first vendor whose pricing is worth reviewing.</li>' +
    '<li><strong>' + inrShort(s.newSpend) + ' (' + newShare + '% of spend)</strong> went to ' + s.newCount +
      ' items with no 2025 purchase record in this data, so their prices cannot be compared against a baseline yet.</li>';
}

var CRIT_LABELS = { spend: 'August 2026 spend', extra: 'cost above 2025 level', upItems: 'number of price increases', items: 'item count' };
function renderVendors() {
  var s = state.stats;
  var crit = state.vcrit;
  var summary = state.vendorSummary || s.vendors;
  var active = Object.keys(summary).filter(function (n) { return summary[n].items > 0; });
  var inactive = Object.keys(summary).filter(function (n) { return !summary[n].items; }).sort();
  var names = active.sort(function (a, b) { return summary[b][crit] - summary[a][crit]; });
  var shown = names.slice(0, 20);
  var total = names.length + inactive.length;
  document.getElementById('vendorCount').textContent = total + ' vendors in this data · ' +
    names.length + ' with Aug 2026 purchases' +
    (names.length > 20 ? ' · showing top 20 by ' + CRIT_LABELS[crit] : ' · ranked by ' + CRIT_LABELS[crit]) +
    (inactive.length ? ' · ' + inactive.length + ' with no Aug purchases' : '');
  var max = shown.length ? summary[shown[0]][crit] : 1;
  if (!(max > 0)) max = 1;
  var html = shown.map(function (n, i) {
    var v = summary[n];
    var ranked = crit === 'spend' ? '₹' + inr(v.spend, 0) : (crit === 'extra' ? (v.extra > 0 ? '₹' + inr(v.extra, 0) : '—') : v[crit]);
    return '<tr><td>' + (i + 1) + '</td><td>' + esc(n) + '<br><span style="color:var(--muted);font-size:12px">' + v.account + '</span></td>' +
      '<td class="num">₹' + inr(v.spend, 0) + '</td>' +
      '<td class="num">' + v.items + '</td>' +
      '<td class="num">' + (v.upItems || '—') + '</td>' +
      '<td class="num ' + (v.extra > 0 ? 'neg' : '') + '">' + (v.extra > 0 ? '₹' + inr(v.extra, 0) : '—') + '</td>' +
      '<td class="bar-cell"><div class="bar" style="width:' + Math.max(2, v[crit] / max * 100) + '%"></div>' +
      '<span style="font-size:12px;color:var(--muted)">' + ranked + '</span></td></tr>';
  }).join('');
  html += inactive.map(function (n) {
    var v = summary[n];
    return '<tr><td>—</td><td>' + esc(n) + '<br><span style="color:var(--muted);font-size:12px">' + v.account + '</span></td>' +
      '<td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td>' +
      '<td class="bar-cell"><span style="font-size:12px;color:var(--muted);font-style:italic">No Aug 2026 purchases' +
      (v.spend2025 > 0 ? ' · ' + '₹' + inr(v.spend2025, 0) + ' in 2025' : '') + '</span></td></tr>';
  }).join('');
  document.querySelector('#vendorTable tbody').innerHTML = html;
}
Array.prototype.forEach.call(document.querySelectorAll('.vchip'), function (chip) {
  chip.addEventListener('click', function () {
    document.querySelector('.vchip.active').classList.remove('active');
    chip.classList.add('active');
    state.vcrit = chip.getAttribute('data-crit');
    renderVendors();
  });
});

function renderMovement() {
  var s = state.stats;
  var t = s.upCount + s.flatCount + s.downCount || 1;
  var segs = [
    { n: s.upCount, label: 'Price increased', color: '#b91c1c' },
    { n: s.flatCount, label: 'No change', color: '#94a3b8' },
    { n: s.downCount, label: 'Price decreased', color: '#15803d' }
  ];
  document.getElementById('movebar').innerHTML = segs.map(function (g) {
    var w = g.n / t * 100;
    return w ? '<div style="width:' + w + '%;background:' + g.color + '">' + g.n + '</div>' : '';
  }).join('');
  document.getElementById('moveLegend').innerHTML =
    '<span>Items also bought in 2025: <b>' + t + '</b></span>' + segs.map(function (g) {
      return '<span><b style="color:' + g.color + '">' + g.n + '</b> ' + g.label.toLowerCase() + '</span>';
    }).join('');
}

function renderTop() {
  var rows = state.rows.filter(function (r) { return r.remarks === 'Loss'; })
    .sort(function (a, b) { return a.pl - b.pl; }).slice(0, 5);
  document.querySelector('#topTable tbody').innerHTML = rows.map(function (r) {
    return '<tr><td>' + esc(r.item) + '</td><td class="product">' + esc(r.product) + '</td>' +
      '<td>' + esc(r.vendor) + '</td>' +
      '<td class="num">₹' + inr(r.price1) + '</td><td class="num">₹' + inr(r.price2) + '</td>' +
      '<td class="num neg">' + pctFmt(r.pct) + '</td><td class="num neg">₹' + inr(-r.pl, 0) + '</td></tr>';
  }).join('');
}

function pillFor(rem) {
  if (rem === 'Loss') return '<span class="pill loss">Price up</span>';
  if (rem === 'Profit') return '<span class="pill profit">Price down</span>';
  if (rem === 'No change') return '<span class="pill flat">No change</span>';
  return '<span class="pill new">No 2025 baseline</span>';
}

function renderGrid() {
  var head = document.getElementById('gridHead');
  head.innerHTML = GRID_COLS.map(function (c, i) {
    var arrow = state.sortCol === i ? (state.sortDir === 1 ? ' ▲' : ' ▼') : '';
    return '<th class="sortable' + (c.num ? ' num' : '') + '" data-col="' + i + '">' + c.label + arrow + '</th>';
  }).join('');
  Array.prototype.forEach.call(head.children, function (th) {
    th.addEventListener('click', function () {
      var i = +th.getAttribute('data-col');
      if (state.sortCol === i) state.sortDir *= -1; else { state.sortCol = i; state.sortDir = 1; }
      renderGrid();
    });
  });

  var q = state.search.toLowerCase();
  var rows = state.rows.filter(function (r) {
    if (state.filter === 'loss' && r.remarks !== 'Loss') return false;
    if (state.filter === 'flat' && r.remarks !== 'No change') return false;
    if (state.filter === 'new' && r.remarks !== 'No 2025 comparison') return false;
    if (q && (r.item + ' ' + r.product + ' ' + r.vendor).toLowerCase().indexOf(q) < 0) return false;
    return true;
  });
  if (state.sortCol >= 0) {
    var key = GRID_COLS[state.sortCol].key;
    rows = rows.slice().sort(function (a, b) {
      var x = a[key], y = b[key];
      if (x == null) return 1; if (y == null) return -1;
      return (typeof x === 'number' ? x - y : String(x).localeCompare(String(y))) * state.sortDir;
    });
  }
  document.getElementById('rowCount').textContent = rows.length + ' of ' + state.rows.length + ' rows';
  document.getElementById('gridBody').innerHTML = rows.map(function (r) {
    return '<tr><td>' + esc(r.account) + '</td><td>' + esc(r.vendor) + '</td><td>' +
      (r._added ? '<span class="dot" title="Added record"></span>' : '') + esc(r.item) + '</td>' +
      '<td class="product">' + esc(r.product) + '</td>' +
      '<td class="num">' + inr(r.qty, r.qty % 1 ? 2 : 0) + '</td><td>' + esc(r.unit) + '</td>' +
      '<td class="num">' + inr(r.purchase) + '</td>' +
      '<td class="num">' + inr(r.price2) + '</td><td class="num">' + inr(r.price1) + '</td>' +
      '<td class="num ' + (r.diff < 0 ? 'neg' : (r.diff > 0 ? 'pos' : '')) + '">' + (r.diff == null ? '—' : inr(r.diff)) + '</td>' +
      '<td class="num ' + (r.pl < 0 ? 'neg' : (r.pl > 0 ? 'pos' : '')) + '">' + (r.pl == null ? '—' : inr(r.pl)) + '</td>' +
      '<td class="num">' + pctFmt(r.pct) + '</td><td>' + pillFor(r.remarks) + '</td></tr>';
  }).join('');
}

document.getElementById('searchBox').addEventListener('input', function (e) {
  state.search = e.target.value; renderGrid();
});


/* ---------- account & history panels (account mode only) ---------- */
function fmtTs(ms) {
  if (!ms) return '';
  return new Date(ms).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
function toggleCard(id, btn) {
  var el = document.getElementById(id);
  var show = el.style.display === 'none';
  el.style.display = show ? '' : 'none';
  if (show) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  if (show && id === 'historyCard') loadHistory();
  if (show && id === 'accountCard') loadUsers();
}
function loadHistory() {
  api('api/history').then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
    if (!j) return;
    var snaps = j.snapshots || [];
    document.getElementById('snapshotList').innerHTML = snaps.length ? snaps.map(function (s) {
      return '<div class="added-item"><span class="dot"></span><span><b>' + esc(s.label || 'file session') + '</b> · ' + fmtTs(s.created_at) + '</span>' +
        '<button class="del restore" data-id="' + s.id + '" type="button">Restore</button></div>';
    }).join('') : '<p class="panelnote">No saved file sessions yet - upload a workbook and it appears here.</p>';
    Array.prototype.forEach.call(document.querySelectorAll('.restore'), function (b) {
      b.addEventListener('click', function () {
        if (!confirm('Restore this file session? It replaces the currently loaded workbook and manual records in your account.')) return;
        api('api/snapshots/' + b.getAttribute('data-id') + '/restore', { method: 'POST' })
          .then(function (r) { return r.json().then(function (jj) { return { ok: r.ok, j: jj }; }); })
          .then(function (res) {
            if (!res.ok) { alert(res.j.error || 'Could not restore that session.'); return; }
            loadAnalysis(res.j); loadHistory();
          });
      });
    });
    var entries = j.entries || [];
    document.getElementById('historyList').innerHTML = entries.length ? entries.map(function (h) {
      return '<div class="added-item"><span class="dot"></span><span><b>' + esc(h.action) + '</b>' +
        (h.detail ? ' · ' + esc(h.detail) : '') + ' · ' + fmtTs(h.ts) + '</span></div>';
    }).join('') : '<p class="panelnote">No activity yet.</p>';
  });
}
document.getElementById('pwForm').addEventListener('submit', function (e) {
  e.preventDefault();
  var note = document.getElementById('pwNote');
  note.textContent = '';
  api('api/account/password', { method: 'POST', body: JSON.stringify({
    current: document.getElementById('pwCurrent').value,
    new: document.getElementById('pwNew').value }) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (res) {
      if (!res.ok) { note.textContent = res.j.error || 'Could not change the password.'; return; }
      note.textContent = 'Password changed. Other sessions on this account were signed out.';
      e.target.reset();
    });
});
function loadUsers() {
  if (state.role !== 'admin') return;
  api('api/admin/users').then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
    if (!j) return;
    document.getElementById('usersBody').innerHTML = (j.users || []).map(function (u) {
      var self = u.username === state.username;
      return '<tr><td>' + esc(u.username) + (self ? ' (you)' : '') + '</td><td>' + esc(u.role) + '</td>' +
        '<td>' + (u.disabled ? 'disabled' : 'active') + '</td><td>' +
        (self ? '' : '<button class="del toggle-dis" data-id="' + u.id + '" data-dis="' + (u.disabled ? 0 : 1) + '" type="button">' + (u.disabled ? 'Enable' : 'Disable') + '</button> ' +
        '<button class="del reset-pw" data-id="' + u.id + '" data-name="' + esc(u.username) + '" type="button">Reset password</button>') +
        '</td></tr>';
    }).join('');
    Array.prototype.forEach.call(document.querySelectorAll('.toggle-dis'), function (b) {
      b.addEventListener('click', function () {
        var dis = b.getAttribute('data-dis') === '1';
        if (dis && !confirm('Disable this user? Their sessions are signed out immediately and they cannot sign in again until enabled.')) return;
        api('api/admin/users/' + b.getAttribute('data-id') + '/' + (dis ? 'disable' : 'enable'), { method: 'POST' })
          .then(function () { loadUsers(); });
      });
    });
    Array.prototype.forEach.call(document.querySelectorAll('.reset-pw'), function (b) {
      b.addEventListener('click', function () {
        var pw = prompt('New password for ' + b.getAttribute('data-name') + ' (6+ characters). Their sessions will be signed out.');
        if (!pw) return;
        api('api/admin/users/' + b.getAttribute('data-id') + '/reset-password', { method: 'POST', body: JSON.stringify({ password: pw }) })
          .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
          .then(function (res) { if (!res.ok) alert(res.j.error || 'Could not reset the password.'); });
      });
    });
  });
}
document.getElementById('newUserForm').addEventListener('submit', function (e) {
  e.preventDefault();
  var note = document.getElementById('nuNote');
  note.textContent = '';
  api('api/admin/users', { method: 'POST', body: JSON.stringify({
    username: document.getElementById('nuUsername').value.trim(),
    password: document.getElementById('nuPassword').value,
    role: document.getElementById('nuRole').value }) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (res) {
      if (!res.ok) { note.textContent = res.j.error || 'Could not create the user.'; return; }
      note.textContent = 'User "' + res.j.user.username + '" created. Share the password with them directly.';
      e.target.reset();
      loadUsers();
    });
});
document.getElementById('accountBtn').addEventListener('click', function () { toggleCard('accountCard'); });
document.getElementById('historyBtn').addEventListener('click', function () { toggleCard('historyCard'); });
document.getElementById('legacyImportBtn').addEventListener('click', function () {
  if (!confirm('Import the earlier server data into your admin account? This replaces the workbook and manual records currently in your account.')) return;
  api('api/legacy/import', { method: 'POST' })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (res) {
      if (!res.ok) { alert(res.j.error || 'Import failed.'); return; }
      document.getElementById('legacyBanner').style.display = 'none';
      loadAnalysis(res.j);
    });
});
document.getElementById('legacyDismissBtn').addEventListener('click', function () {
  document.getElementById('legacyBanner').style.display = 'none';
});

/* ---------- boot ---------- */
fetch('api/ping', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
  if (j && j.authed) {
    state.mode = j.mode || 'legacy';
    state.username = j.username || '';
    state.role = j.role || '';
    state.csrf = j.csrf || '';
    showApp();
    var who = document.getElementById('whoami');
    who.textContent = 'Signed in as ' + state.username + (state.role ? ' (' + state.role + ')' : '');
    who.style.display = '';
    if (state.mode === 'accounts') {
      document.getElementById('accountBtn').style.display = '';
      document.getElementById('historyBtn').style.display = '';
      document.getElementById('accountSub').textContent = 'Signed in as ' + state.username + '. Changing your password signs out other sessions on this account.';
      if (state.role === 'admin') {
        document.getElementById('adminArea').style.display = '';
        api('api/legacy/status').then(function (r) { return r.ok ? r.json() : null; }).then(function (s) {
          if (s && s.available) document.getElementById('legacyBanner').style.display = '';
        });
      }
    }
    fetchAnalysis();
  }
}).catch(function () {});
Array.prototype.forEach.call(document.querySelectorAll('.fchip'), function (chip) {
  chip.addEventListener('click', function () {
    document.querySelector('.fchip.active').classList.remove('active');
    chip.classList.add('active');
    state.filter = chip.getAttribute('data-filter');
    renderGrid();
  });
});
