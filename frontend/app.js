/* ------------- Purchase Price Analysis - fullstack frontend -------------
   Presentation only. The Flask backend owns login, validation, workbook
   parsing, all comparison math and the Excel export (backend/app.py +
   transform.py). The user picks periods and an anchor; the server compares. */
var state = {
  payload: null, mode: 'legacy', username: '', role: '', csrf: '',
  count: 2, years: [], anchor: null,       // local selection being built
  search: '', filter: 'all', page: 'dash'
};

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

function inr(v, dec) {
  if (v == null) return '—';
  return Number(v).toLocaleString('en-IN', { minimumFractionDigits: dec == null ? 2 : dec, maximumFractionDigits: dec == null ? 2 : dec });
}
function inrShort(v) {
  if (v == null) return '—';
  var a = Math.abs(v);
  if (a >= 1e7) return '₹' + (v / 1e7).toFixed(2) + ' Cr';
  if (a >= 1e5) return '₹' + (v / 1e5).toFixed(2) + ' L';
  return '₹' + inr(v, 0);
}
function pctFmt(v) { return v == null ? '—' : (v > 0 ? '+' : '') + (v * 100).toFixed(1) + '%'; }
function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
function plabel(pid) {
  var p = (state.payload.periods || []).filter(function (q) { return q.id === pid; })[0];
  return p ? p.label : pid;
}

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

/* ---------- data ---------- */
function loadAnalysis(payload) {
  state.payload = payload;
  var sel = payload.selection || { years: [], anchor: null };
  state.count = sel.years.length || Math.min(2, (payload.periods || []).length) || 1;
  state.years = sel.years.slice();
  state.anchor = sel.anchor;
  state.applied = { years: sel.years.slice(), anchor: sel.anchor };
  state.search = ''; state.filter = 'all';
  var sb = document.getElementById('searchBox'); if (sb) sb.value = '';
  renderAll();
}
function fetchAnalysis() {
  return fetch('api/analysis').then(function (r) { return r.ok ? r.json() : null; }).then(function (p) {
    if (p) loadAnalysis(p);
  });
}

/* ---------- upload ---------- */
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

/* ---------- download ---------- */
document.getElementById('downloadBtn').addEventListener('click', function () {
  window.location = 'api/download';
});
document.getElementById('pdfBtn').addEventListener('click', function () {
  window.location = 'api/export/report.pdf';
});
/* per-card downloads: tables -> Excel (server), charts -> PNG (drawn from the on-screen SVG) */
var PNG_COLORS = { 'var(--bad)': '#b91c1c', 'var(--good)': '#15803d' };
function downloadChartPng(btn) {
  var host = document.getElementById(btn.getAttribute('data-png'));
  var svg = host && host.querySelector('svg');
  if (!svg) { alert('Nothing to download yet.'); return; }
  var legendEl = document.getElementById(btn.getAttribute('data-legend'));
  var W = parseInt(svg.getAttribute('width'), 10), H = parseInt(svg.getAttribute('height'), 10);
  var src = new XMLSerializer().serializeToString(svg)
    .replace(/var\(--(bad|good)\)/g, function (m) { return PNG_COLORS[m]; });
  if (src.indexOf('xmlns=') < 0) src = src.replace('<svg', '<svg xmlns="http://www.w3.org/2000/svg"');
  src = src.replace('<svg', '<svg font-family="Arial, Helvetica, sans-serif"');
  var legend = [];
  if (legendEl) Array.prototype.forEach.call(legendEl.children, function (sp) {
    var sw = sp.querySelector('.sw');
    var col = sw ? sw.style.background : '#999';
    legend.push({ color: PNG_COLORS[col] || col, text: sp.textContent });
  });
  var p = state.payload;
  var sub = document.getElementById('periodLine').textContent;
  var partials = (p.periods || []).filter(function (q) { return q.partial && q.range && p.selection.years.indexOf(q.id) >= 0; })
    .map(function (q) { return q.label + ' covers ' + q.range + ' only'; }).join(' · ');
  var S = 2, pad = 24, top = 78;
  var img = new Image();
  img.onload = function () {
    var cw = Math.max(W, 640) + pad * 2, ch = top + H + 44 + (partials ? 16 : 0);
    var cv = document.createElement('canvas');
    cv.width = cw * S; cv.height = ch * S;
    var c = cv.getContext('2d');
    c.scale(S, S);
    c.fillStyle = '#ffffff'; c.fillRect(0, 0, cw, ch);
    c.fillStyle = '#0f172a'; c.font = 'bold 17px Arial, Helvetica, sans-serif';
    c.fillText(btn.getAttribute('data-title'), pad, 30);
    c.fillStyle = '#64748b'; c.font = '12px Arial, Helvetica, sans-serif';
    c.fillText(sub, pad, 48);
    var x = pad;
    legend.forEach(function (l) {
      c.fillStyle = l.color; c.fillRect(x, 60, 10, 10);
      c.fillStyle = '#334155'; c.font = '11px Arial, Helvetica, sans-serif';
      c.fillText(l.text, x + 15, 69);
      x += 15 + c.measureText(l.text).width + 16;
    });
    c.drawImage(img, pad, top, W, H);
    c.fillStyle = '#64748b'; c.font = '11px Arial, Helvetica, sans-serif';
    c.fillText('Green bar above the line = savings vs anchor prices; red below = extra cost. Values in INR.', pad, top + H + 20);
    if (partials) c.fillText(partials, pad, top + H + 36);
    cv.toBlob(function (blob) {
      var a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = btn.getAttribute('data-name') + '.png';
      document.body.appendChild(a); a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
    }, 'image/png');
  };
  img.onerror = function () { alert('Could not create the image.'); };
  img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(src);
}
Array.prototype.forEach.call(document.querySelectorAll('.dlbtn'), function (b) {
  b.addEventListener('click', function () {
    if (b.getAttribute('data-png')) downloadChartPng(b);
    else if (b.getAttribute('data-xlsx') === 'detail') window.location = 'api/export/detail.xlsx?filter=' + encodeURIComponent(state.filter) + '&q=' + encodeURIComponent(state.search);
    else if (b.getAttribute('data-xlsx')) window.location = 'api/export/' + b.getAttribute('data-xlsx') + '.xlsx';
    else if (b.getAttribute('data-url')) window.location = b.getAttribute('data-url');
  });
});

/* ---------- selection: count -> periods (LIFO) -> anchor -> compare ---------- */
function toggleYear(pid) {
  var i = state.years.indexOf(pid);
  if (i >= 0) {
    state.years.splice(i, 1);
    if (state.anchor === pid) state.anchor = null;   // anchor left the selection: must be picked again
  } else if (state.years.length < state.count) {
    state.years.push(pid);
  } else {
    state.years[state.years.length - 1] = pid;        // LIFO: replace the most recently picked period
    if (state.anchor === pid) { /* still selected */ }
    else if (state.anchor && state.years.indexOf(state.anchor) < 0) state.anchor = null;
  }
  renderSelection();
}
function renderSelection() {
  var p = state.payload;
  var periods = p.periods || [];
  var card = document.getElementById('selCard');
  card.style.display = periods.length ? '' : 'none';
  if (!periods.length) return;

  var countSel = document.getElementById('selCount');
  countSel.innerHTML = periods.map(function (_, i) {
    var n = i + 1;
    return '<option value="' + n + '"' + (n === state.count ? ' selected' : '') + '>' + n + '</option>';
  }).join('');

  document.getElementById('selProgress').textContent =
    ' - ' + state.years.length + ' of ' + state.count + ' chosen' +
    (state.years.length >= state.count && state.count > 1 ? ' · picking another replaces your most recent pick' : '');

  document.getElementById('yearChips').innerHTML = periods.map(function (per) {
    var idx = state.years.indexOf(per.id);
    var sel = idx >= 0;
    return '<button type="button" class="ychip' + (sel ? ' sel' : '') + (state.anchor === per.id ? ' anchored' : '') +
      '" data-pid="' + esc(per.id) + '">' +
      (sel ? '<span class="yord">' + (idx + 1) + '</span>' : '') +
      '<span class="yl">' + esc(per.label) + '</span>' +
      (state.anchor === per.id ? ' <span style="font-size:11px;font-weight:700">· anchor</span>' : '') +
      '</button>';
  }).join('');
  Array.prototype.forEach.call(document.querySelectorAll('#yearChips .ychip'), function (b) {
    b.addEventListener('click', function () { toggleYear(b.getAttribute('data-pid')); });
  });

  var needAnchor = state.count >= 2 && state.years.length === state.count;
  document.getElementById('anchorRow').style.display = needAnchor ? '' : 'none';
  if (needAnchor) {
    document.getElementById('anchorChips').innerHTML = state.years.map(function (pid) {
      return '<button type="button" class="achip' + (state.anchor === pid ? ' active' : '') +
        '" data-pid="' + esc(pid) + '">' + esc(plabel(pid)) + '</button>';
    }).join('');
    Array.prototype.forEach.call(document.querySelectorAll('#anchorChips .achip'), function (b) {
      b.addEventListener('click', function () {
        state.anchor = b.getAttribute('data-pid');
        renderSelection();
      });
    });
  }

  var ready = state.years.length === state.count && (state.count === 1 || !!state.anchor);
  var btn = document.getElementById('compareBtn');
  btn.disabled = !ready;   // gray until the exact count (and an anchor) are chosen, then blue
  btn.textContent = state.count === 1 ? 'Show Period' : 'Give Comparison';
  var note = '';
  if (state.years.length < state.count) note = 'Pick ' + (state.count - state.years.length) + ' more period' + (state.count - state.years.length > 1 ? 's' : '') + '.';
  else if (state.count >= 2 && !state.anchor) note = 'Now pick the anchor period.';
  var an = document.getElementById('appliedNote');
  if (an) {
    var ap = state.applied || { years: [], anchor: null };
    var same = ap.years.length === state.count && ap.years.every(function (pid, i) { return pid === state.years[i]; }) &&
      (state.count === 1 || ap.anchor === state.anchor);
    var msg;
    if (ap.years.length) {
      msg = 'Showing results for: ' + ap.years.map(plabel).join(', ') + (ap.years.length > 1 ? ' (anchor: ' + plabel(ap.anchor) + ')' : '') + '.';
      if (!same) msg += ' The picks above are a draft - click the button below to apply them.';
    } else {
      msg = 'Nothing applied yet - your picks above are a draft until you click the button.';
    }
    an.textContent = msg;
  }
  document.getElementById('selNote').textContent = note;
  document.getElementById('selNote').style.marginLeft = '10px';
  document.getElementById('selNote').style.fontSize = '12px';
  document.getElementById('selNote').style.color = 'var(--muted)';
}
document.getElementById('selCount').addEventListener('change', function (e) {
  state.count = +e.target.value;
  while (state.years.length > state.count) state.years.shift();  // keep the most recent picks
  if (state.anchor && state.years.indexOf(state.anchor) < 0) state.anchor = null;
  if (state.count === 1) state.anchor = null;
  renderSelection();
});
document.getElementById('compareBtn').addEventListener('click', function () {
  var body = { years: state.years.slice(), anchor: state.count === 1 ? null : state.anchor };
  api('api/selection', { method: 'PUT', body: JSON.stringify(body) })
    .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
    .then(function (res) {
      if (!res.ok) { alert(res.j.error || 'Could not save that selection.'); return; }
      loadAnalysis(res.j);
    })
    .catch(function () { alert('Could not reach the server.'); });
});

/* ---------- rendering ---------- */
function renderAll() {
  var p = state.payload;
  var hasFile = (p.periods || []).length > 0;
  var view = p.view || 'setup';
  document.getElementById('emptyState').style.display = hasFile ? 'none' : '';
  document.getElementById('compareView').style.display = view === 'compare' ? '' : 'none';
  document.getElementById('singleView').style.display = view === 'single' ? '' : 'none';
  document.getElementById('calcCard').style.display = hasFile ? '' : 'none';
  document.getElementById('downloadBtn').disabled = view === 'setup';
  document.getElementById('pdfBtn').disabled = view === 'setup';
  renderSelection();
  renderRecords();
  renderPeriodLine();
  if (view === 'compare') renderCompare();
  if (view === 'single') renderSingle();
  renderSourceNote();
}

function renderPeriodLine() {
  var p = state.payload;
  var t = 'Choose the periods to compare';
  if (p.view === 'compare') {
    t = 'Comparing ' + p.cmpYears.map(plabel).join(', ') + ' against ' + plabel(p.selection.anchor) + ' (anchor)';
  } else if (p.view === 'single') {
    t = plabel(p.selection.years[0]) + ' purchases - no comparison selected';
  }
  document.getElementById('periodLine').textContent = t;
}

function renderSourceNote() {
  var p = state.payload;
  var partials = (p.periods || []).filter(function (q) { return q.partial && q.range; })
    .map(function (q) { return q.label + ' covers ' + q.range + ' only'; }).join(' · ');
  document.getElementById('sourceNote').textContent =
    (p.source ? 'Source: ' + p.source + ' · ' : '') + (partials ? partials + ' · ' : '') + 'Values in INR.';
}

/* ---------- compare view ---------- */
function renderCompare() {
  var p = state.payload;
  var latest = p.latest, h = p.headline || {};
  var alab = plabel(p.selection.anchor), llab = plabel(latest);
  var rows = p.rows || [];

  // spend per comparison year + movement counts for the latest year
  var spend = {};
  var up = 0, down = 0, flat = 0, flagged = 0;
  rows.forEach(function (r) {
    (p.cmpYears || []).forEach(function (pid) {
      var y = r.years[pid];
      if (y && y.qty > 0) spend[pid] = (spend[pid] || 0) + y.purchase;
    });
    var ly = r.years[latest];
    if (!ly || !(ly.qty > 0)) return;
    if (ly.flag) { flagged++; return; }
    if (ly.impact > 0) up++; else if (ly.impact < 0) down++; else flat++;
  });

  var sby = p.spendByYear || {};
  var selYears = (p.selection.years || []).slice().sort(function (a, b) {
    return (a === p.selection.anchor ? -1 : 0) - (b === p.selection.anchor ? -1 : 0);
  });
  document.getElementById('purchStrip').innerHTML = selYears.map(function (pid) {
    var isA = pid === p.selection.anchor;
    var per = (p.periods || []).filter(function (q) { return q.id === pid; })[0];
    return '<div class="kpi"' + (isA ? ' style="border:2px solid var(--accent)"' : '') + '><div class="label">' +
      esc(plabel(pid)) + (isA ? ' (anchor)' : '') + ' purchases</div><div class="value">' + inrShort(sby[pid] || 0) +
      '</div><div class="note">' + esc(per && per.partial && per.range ? per.range + ' only' : '') + '</div></div>';
  }).join('');

  var cov = h.coverage != null ? Math.round(h.coverage * 100) : null;
  document.getElementById('kpis').innerHTML = [
    { label: llab + ' spend', value: inrShort(spend[latest] || 0),
      note: rows.length + ' items bought across the selected periods' },
    { label: 'Price impact in ' + llab + ' vs ' + alab,
      value: (h.impact != null && h.impact !== 0 ? (h.impact > 0 ? '+' : '') : '') + inrShort(h.impact),
      cls: h.impact > 0 ? 'neg' : (h.impact < 0 ? 'pos' : ''),
      note: h.impact > 0 ? 'extra cost at ' + llab + ' quantities' : (h.impact < 0 ? 'savings at ' + llab + ' quantities' : 'no net movement') },
    { label: 'Price change, ' + llab + ' vs ' + alab,
      value: pctFmt(h.pct),
      cls: h.pct > 0 ? 'neg' : (h.pct < 0 ? 'pos' : ''),
      note: cov != null ? 'covers ' + cov + '% of ' + llab + ' spend (items with an anchor price)' : 'no comparable spend in ' + llab },
    { label: 'Items in ' + llab, value: up + ' up · ' + down + ' down',
      note: flat + ' unchanged · ' + flagged + ' flagged (no anchor price or unit changed)' }
  ].map(function (c) {
    return '<div class="kpi"><div class="label">' + c.label + '</div>' +
      '<div class="value' + (c.cls ? ' ' + c.cls : '') + '">' + c.value + '</div>' +
      '<div class="note">' + c.note + '</div></div>';
  }).join('');

  // takeaways
  var tv = ['<li>In <strong>' + esc(llab) + '</strong> the loaded items cost <strong>' + inrShort(spend[latest] || 0) + '</strong> across <strong>' + rows.length + ' items</strong>.</li>'];
  if (h.impact != null) {
    tv.push('<li>At <strong>' + esc(alab) + '</strong> (anchor) prices, the same ' + esc(llab) + ' quantities would have cost <strong>' +
      inrShort(Math.abs(h.impact)) + (h.impact >= 0 ? ' less' : ' more') + '</strong> - a ' + pctFmt(h.pct) +
      ' price change' + (cov != null ? ', covering ' + cov + '% of ' + esc(llab) + ' spend' : '') + '.</li>');
  }
  (p.cmpYears || []).slice(0, -1).forEach(function (pid) {
    var a = p.perYear[pid];
    if (a && a.impact != null) {
      tv.push('<li>' + esc(plabel(pid)) + ' vs anchor: <strong>' + (a.impact >= 0 ? '+' : '') + inrShort(a.impact) +
        '</strong> (' + pctFmt(a.pct) + (a.coverage != null ? ', ' + Math.round(a.coverage * 100) + '% coverage' : '') + ').</li>');
    }
  });
  if (flagged) tv.push('<li><strong>' + flagged + ' items</strong> in ' + esc(llab) + ' cannot be compared (no anchor price or a changed unit) and are excluded from the percentages.</li>');
  document.getElementById('takeaways').innerHTML = tv.join('');

  renderCharts(rows);
  renderTopTables(rows);
  renderGrid(rows);
}

/* grouped vertical bar charts: x = item/vendor, y = rupee impact, one bar per comparison period */
var YEAR_COLORS = ['#1d4ed8', '#7c3aed', '#0d9488', '#d97706', '#db2777'];
function drawGroupedBars(elId, legendId, groups) {
  var el = document.getElementById(elId);
  var legend = document.getElementById(legendId);
  if (!groups.length) { el.innerHTML = '<p class="chart-note">Nothing to chart yet.</p>'; legend.innerHTML = ''; return; }
  var years = (state.payload.cmpYears || []);
  legend.innerHTML =
    '<span><span class="sw" style="background:var(--good)"></span>savings vs anchor (above the line)</span>' +
    '<span><span class="sw" style="background:var(--bad)"></span>extra cost vs anchor (below the line)</span>' +
    years.map(function (pid, i) {
      return '<span><span class="sw" style="background:' + YEAR_COLORS[i % YEAR_COLORS.length] + '"></span><b>' + esc(plabel(pid)) + '</b></span>';
    }).join('');

  var availW = (el.parentElement && el.parentElement.clientWidth ? el.parentElement.clientWidth : 560) - 4;
  var W = Math.max(availW, groups.length * (years.length * 24 + 60)), H = 312, padT = 26, padB = 60, padL = 74, padR = 10;
  /* plotted value d = -impact: savings rise above the zero line, extra cost drops below it */
  var lo = 0, hi = 0;
  groups.forEach(function (g) { g.vals.forEach(function (v) { if (v != null) { var d = -v; lo = Math.min(lo, d); hi = Math.max(hi, d); } }); });
  if (hi <= 0) hi = 1; if (lo >= 0) lo = 0;
  var span = hi - lo || 1;
  var y0 = padT + (hi / span) * (H - padT - padB);   // zero line
  function Y(v) { return y0 - (v / span) * (H - padT - padB); }
  function yTick(v) {
    return '<line x1="' + padL + '" y1="' + Y(v) + '" x2="' + (W - padR) + '" y2="' + Y(v) + '" stroke="#e2e8f0"/>' +
      '<text x="' + (padL - 6) + '" y="' + (Y(v) + 4) + '" text-anchor="end" font-size="10" fill="#64748b">' + inrShort(Math.abs(v)) + '</text>';
  }
  var ticks = [hi, hi / 2, 0, lo / 2, lo].filter(function (v, i, a) { return a.indexOf(v) === i; });
  var slot = (W - padL - padR) / groups.length;
  var bw = Math.min(22, (slot - 14) / Math.max(years.length, 1));
  var s = '<svg width="' + W + '" height="' + H + '" role="img">';
  s += ticks.map(yTick).join('');
  s += '<line x1="' + padL + '" y1="' + y0 + '" x2="' + (W - padR) + '" y2="' + y0 + '" stroke="#94a3b8"/>';
  groups.forEach(function (g, gi) {
    var gx = padL + gi * slot + slot / 2;
    var total = years.length * bw;
    g.vals.forEach(function (v, yi) {
      if (v == null) return;
      var d = -v;
      var x = gx - total / 2 + yi * bw;
      var y = Y(Math.max(d, 0)), hgt = Math.abs(Y(d) - y0);
      var color = v > 0 ? 'var(--bad)' : (v < 0 ? 'var(--good)' : '#94a3b8');
      var yc = YEAR_COLORS[yi % YEAR_COLORS.length];
      s += '<rect x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + (bw - 2) + '" height="' + Math.max(hgt, 1).toFixed(1) +
        '" fill="' + color + '" stroke="' + yc + '" stroke-width="1.5">' +
        '<title>' + esc(g.tip || g.name) + ' · ' + esc(plabel(years[yi])) + ': ' + (v > 0 ? 'extra cost ' + inrShort(v) : (v < 0 ? 'savings ' + inrShort(-v) : 'no change')) + '</title></rect>';
      var capH = Math.min(4, Math.max(hgt, 1));
      var capY = d >= 0 ? y : y + hgt - capH;
      s += '<rect x="' + x.toFixed(1) + '" y="' + capY.toFixed(1) + '" width="' + (bw - 2) + '" height="' + capH.toFixed(1) + '" fill="' + yc + '"/>';
    });
    var words = String(g.name).split(/\s+/), lines = [''], li = 0;
    words.forEach(function (wd) {
      var cur = lines[li];
      if ((cur + ' ' + wd).trim().length > 16 && li < 1) { li++; lines[li] = wd; }
      else lines[li] = (cur ? cur + ' ' : '') + wd;
    });
    if (lines[1] && lines[1].length > 16) lines[1] = lines[1].slice(0, 15) + '…';
    s += '<text x="' + gx + '" y="' + (H - padB + 16) + '" text-anchor="middle" font-size="10" fill="#334155">' + esc(lines[0]) + '</text>';
    if (lines[1]) s += '<text x="' + gx + '" y="' + (H - padB + 28) + '" text-anchor="middle" font-size="10" fill="#334155">' + esc(lines[1]) + '</text>';
    s += '<text x="' + gx + '" y="' + (H - padB + 44) + '" text-anchor="middle" font-size="9" fill="#94a3b8">' + esc(g.sub ? (g.sub.length > 16 ? g.sub.slice(0, 15) + '…' : g.sub) : '') + '</text>';
  });
  s += '</svg>';
  el.innerHTML = s;
}

function renderCharts(rows) {
  var p = state.payload, years = p.cmpYears || [];
  function maxAbs(vals) { return Math.max.apply(null, vals.map(function (v) { return Math.abs(v == null ? 0 : v); })); }
  var items = rows.map(function (r) {
    return { name: r.product || r.item, sub: r.vendor, tip: (r.product || r.item) + ' (' + r.item + ')', vals: years.map(function (pid) { var y = r.years[pid]; return y && y.impact != null ? y.impact : null; }) };
  }).filter(function (g) { return maxAbs(g.vals) > 0; });
  items.sort(function (a, b) { return maxAbs(b.vals) - maxAbs(a.vals); });
  drawGroupedBars('itemChart', 'itemChartLegend', items.slice(0, 10));

  var vendors = {};
  rows.forEach(function (r) {
    if (!vendors[r.vendor]) vendors[r.vendor] = { name: r.vendor, sub: '', vals: years.map(function () { return 0; }), seen: years.map(function () { return false; }) };
    years.forEach(function (pid, yi) {
      var y = r.years[pid];
      if (y && y.impact != null) { vendors[r.vendor].vals[yi] += y.impact; vendors[r.vendor].seen[yi] = true; }
    });
  });
  var vlist = Object.keys(vendors).map(function (k) {
    var v = vendors[k];
    v.vals = v.vals.map(function (val, i) { return v.seen[i] ? val : null; });
    return v;
  }).filter(function (g) { return maxAbs(g.vals) > 0; });
  vlist.sort(function (a, b) { return maxAbs(b.vals) - maxAbs(a.vals); });
  drawGroupedBars('vendorChart', 'vendorChartLegend', vlist.slice(0, 10));
}

/* top-20 tables with a % column per comparison year */
function renderTopTables(rows) {
  var p = state.payload, years = p.cmpYears || [], latest = p.latest;
  function yearCols() {
    return years.map(function (pid) {
      return '<th class="num">' + esc(plabel(pid)) + ' impact (₹)</th><th class="num">' + esc(plabel(pid)) + ' %</th>';
    }).join('');
  }
  function impactCell(y) {
    if (!y || !(y.qty > 0)) return '<td class="num">—</td><td class="num">—</td>';
    if (y.flag === 'unit_changed') return '<td class="num" colspan="2" style="color:var(--muted);font-style:italic">unit changed</td>';
    if (y.impact == null) return '<td class="num" colspan="2" style="color:var(--muted);font-style:italic">no anchor price</td>';
    return '<td class="num ' + (y.impact > 0 ? 'neg' : (y.impact < 0 ? 'pos' : '')) + '">' + (y.impact > 0 ? '+' : '') + inr(y.impact, 0) + '</td>' +
      '<td class="num ' + (y.pct > 0 ? 'neg' : (y.pct < 0 ? 'pos' : '')) + '">' + pctFmt(y.pct) + '</td>';
  }
  var byLatest = rows.slice().sort(function (a, b) {
    var av = a.years[latest] && a.years[latest].impact != null ? Math.abs(a.years[latest].impact) : -1;
    var bv = b.years[latest] && b.years[latest].impact != null ? Math.abs(b.years[latest].impact) : -1;
    return bv - av;
  }).slice(0, 20);
  var ti = document.getElementById('topItemsTable');
  ti.querySelector('thead').innerHTML = '<tr><th>Item</th><th>Product</th><th>Vendor</th><th class="num">' + esc(plabel(p.selection.anchor)) + ' price (₹)</th>' + yearCols() + '</tr>';
  ti.querySelector('tbody').innerHTML = byLatest.map(function (r) {
    return '<tr><td>' + esc(r.item) + '</td><td class="product">' + esc(r.product) + '</td><td>' + esc(r.vendor) + '</td>' +
      '<td class="num">' + inr(r.anchor_price) + '</td>' + years.map(function (pid) { return impactCell(r.years[pid]); }).join('') + '</tr>';
  }).join('');

  var tv = document.getElementById('topVendorsTable');
  var vagg = p.vendors || {};
  var vnames = {};
  years.forEach(function (pid) {
    Object.keys(vagg[pid] || {}).forEach(function (name) {
      if (!vnames[name]) vnames[name] = {};
      vnames[name][pid] = vagg[pid][name];
    });
  });
  var vlist = Object.keys(vnames).sort(function (a, b) {
    var av = vnames[a][latest] && vnames[a][latest].impact != null ? Math.abs(vnames[a][latest].impact) : -1;
    var bv = vnames[b][latest] && vnames[b][latest].impact != null ? Math.abs(vnames[b][latest].impact) : -1;
    return bv - av;
  }).slice(0, 20);
  var vsp = p.vendorSpend || {};
  var spendCols = (p.selection.years || []).map(function (pid) {
    return '<th class="num">' + esc(plabel(pid)) + (pid === p.selection.anchor ? ' (anchor)' : '') + ' purchases (₹)</th>';
  }).join('');
  tv.querySelector('thead').innerHTML = '<tr><th>Vendor</th>' + spendCols + yearCols() + '</tr>';
  tv.querySelector('tbody').innerHTML = vlist.map(function (name) {
    var cells = years.map(function (pid) {
      var v = vnames[name][pid];
      if (!v) return '<td class="num">—</td><td class="num">—</td>';
      var imp = v.impact != null ? (v.impact > 0 ? '+' : '') + inr(v.impact, 0) : '—';
      var pct = v.pct != null ? pctFmt(v.pct) + (v.coverage != null ? ' ·' : '') : '—';
      var note = v.coverage != null && v.pct != null ? ' <span style="color:var(--muted);font-size:11px">(' + Math.round(v.coverage * 100) + '% cov)</span>' : '';
      return '<td class="num ' + (v.impact > 0 ? 'neg' : (v.impact < 0 ? 'pos' : '')) + '">' + imp + '</td>' +
        '<td class="num ' + (v.pct > 0 ? 'neg' : (v.pct < 0 ? 'pos' : '')) + '">' + pct + note + '</td>';
    }).join('');
    var spendCells = (p.selection.years || []).map(function (pid) {
      var s = vsp[pid] && vsp[pid][name];
      return '<td class="num">' + (s != null ? inr(s, 0) : '—') + '</td>';
    }).join('');
    return '<tr><td>' + esc(name) + '</td>' + spendCells + cells + '</tr>';
  }).join('');
}

/* item detail grid */
function flagPill(y) {
  if (y.flag === 'unit_changed') return '<span class="pill new">Unit changed</span>';
  return '<span class="pill new">No anchor price</span>';
}
function renderGrid(rows) {
  var p = state.payload, years = p.cmpYears || [], latest = p.latest;
  var head = ['<th>Vendor Account</th><th>Vendor Name</th><th>Item number</th><th>Product name</th>',
    '<th class="num">' + esc(plabel(p.selection.anchor)) + ' price (₹)</th><th>Unit</th>'];
  years.forEach(function (pid) {
    head.push('<th class="num">' + esc(plabel(pid)) + ' qty</th><th class="num">' + esc(plabel(pid)) + ' price (₹)</th>' +
      '<th class="num">Impact (₹)</th><th class="num">%</th><th>Note</th>');
  });
  document.getElementById('gridHead').innerHTML = head.join('');

  var q = state.search.toLowerCase();
  var shown = rows.filter(function (r) {
    var ly = r.years[latest];
    if (state.filter === 'up' && !(ly && ly.impact > 0)) return false;
    if (state.filter === 'down' && !(ly && ly.impact < 0)) return false;
    if (state.filter === 'flagged' && !(ly && ly.flag)) return false;
    if (q && (r.item + ' ' + r.product + ' ' + r.vendor).toLowerCase().indexOf(q) < 0) return false;
    return true;
  });
  document.getElementById('rowCount').textContent = shown.length + ' of ' + rows.length + ' rows';
  document.getElementById('gridBody').innerHTML = shown.map(function (r) {
    var tds = ['<td>' + esc(r.account) + '</td><td>' + esc(r.vendor) + '</td><td>' + esc(r.item) + '</td>',
      '<td class="product">' + esc(r.product) + '</td>',
      '<td class="num">' + inr(r.anchor_price) + '</td><td>' + esc(r.anchor_unit || '') + '</td>'];
    years.forEach(function (pid) {
      var y = r.years[pid];
      if (!y || !(y.qty > 0)) { tds.push('<td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td><td></td>'); return; }
      tds.push('<td class="num">' + inr(y.qty, y.qty % 1 ? 2 : 0) + '</td>',
        '<td class="num">' + inr(y.price) + '</td>',
        '<td class="num ' + (y.impact > 0 ? 'neg' : (y.impact < 0 ? 'pos' : '')) + '">' + (y.impact == null ? '—' : (y.impact > 0 ? '+' : '') + inr(y.impact, 0)) + '</td>',
        '<td class="num ' + (y.pct > 0 ? 'neg' : (y.pct < 0 ? 'pos' : '')) + '">' + pctFmt(y.pct) + '</td>',
        '<td>' + (y.flag ? flagPill(y) : (y.impact > 0 ? '<span class="pill loss">Price up</span>' : (y.impact < 0 ? '<span class="pill profit">Price down</span>' : '<span class="pill flat">No change</span>'))) + '</td>');
    });
    return '<tr>' + tds.join('') + '</tr>';
  }).join('');
}
document.getElementById('searchBox').addEventListener('input', function (e) {
  state.search = e.target.value;
  if (state.payload && state.payload.view === 'compare') renderGrid(state.payload.rows || []);
});
Array.prototype.forEach.call(document.querySelectorAll('.fchip'), function (chip) {
  chip.addEventListener('click', function () {
    document.querySelector('.fchip.active').classList.remove('active');
    chip.classList.add('active');
    state.filter = chip.getAttribute('data-filter');
    if (state.payload && state.payload.view === 'compare') renderGrid(state.payload.rows || []);
  });
});

/* ---------- single-period view ---------- */
function renderSingle() {
  var p = state.payload, rows = p.rows || [];
  var label = plabel(p.selection.years[0]);
  var spend = rows.reduce(function (a, r) { return a + r.purchase; }, 0);
  var vendors = {};
  rows.forEach(function (r) {
    if (!vendors[r.vendor]) vendors[r.vendor] = { items: 0, spend: 0 };
    vendors[r.vendor].items++; vendors[r.vendor].spend += r.purchase;
  });
  document.getElementById('singleKpis').innerHTML = [
    { label: label + ' spend', value: inrShort(spend), note: rows.length + ' items from ' + Object.keys(vendors).length + ' vendors' },
    { label: 'Comparison', value: 'None', note: 'Select 2 or more periods and an anchor to compare prices' }
  ].map(function (c) {
    return '<div class="kpi"><div class="label">' + c.label + '</div><div class="value">' + c.value + '</div><div class="note">' + c.note + '</div></div>';
  }).join('');
  document.getElementById('singleTitle').textContent = label + ' purchases';
  document.querySelector('#singleTable tbody').innerHTML = rows.map(function (r) {
    return '<tr><td>' + esc(r.account) + '</td><td>' + esc(r.vendor) + '</td><td>' + esc(r.item) + '</td>' +
      '<td class="product">' + esc(r.product) + '</td><td class="num">' + inr(r.qty, r.qty % 1 ? 2 : 0) + '</td>' +
      '<td>' + esc(r.unit) + '</td><td class="num">' + inr(r.purchase) + '</td><td class="num">' + inr(r.price) + '</td></tr>';
  }).join('');
  var vlist = Object.keys(vendors).sort(function (a, b) { return vendors[b].spend - vendors[a].spend; });
  document.querySelector('#singleVendorTable tbody').innerHTML = vlist.map(function (n) {
    return '<tr><td>' + esc(n) + '</td><td class="num">' + vendors[n].items + '</td><td class="num">' + inr(vendors[n].spend) + '</td></tr>';
  }).join('');
}

/* ---------- manual records: read-only legacy display ---------- */
function renderRecords() {
  var p = state.payload;
  var recs = p.records || [];
  var card = document.getElementById('recordsCard');
  card.style.display = recs.length ? '' : 'none';
  if (!recs.length) return;
  var note = document.getElementById('recordsNote');
  if (p.unmappedRecords > 0) {
    note.style.display = '';
    note.textContent = p.unmappedRecords + ' of these records were entered against periods that are not in the loaded file, so they are excluded from the comparison below.';
  } else {
    note.style.display = 'none';
  }
  var box = document.getElementById('recordsList');
  box.innerHTML = recs.map(function (r, i) {
    var prov = r.prov && r.prov.cmp_label ? ' · recorded for ' + esc(r.prov.cmp_label) + (r.prov.base_label ? ' vs ' + esc(r.prov.base_label) : '') : '';
    return '<div class="added-item"><span class="dot"></span><span><b>' + esc(r.item) + '</b> · ' + esc(r.product) +
      ' · ' + esc(r.vendor) + ' · ₹' + inr(parseFloat(r.purchase)) + prov + '</span>' +
      '<button class="del" data-i="' + i + '" type="button">Remove</button></div>';
  }).join('');
  Array.prototype.forEach.call(box.querySelectorAll('.del'), function (b) {
    b.addEventListener('click', function () {
      api('api/records/' + b.getAttribute('data-i'), { method: 'DELETE' })
        .then(function (r) { return r.json(); }).then(loadAnalysis);
    });
  });
}

/* ---------- account & history panels (account mode only) ---------- */
function fmtTs(ms) {
  if (!ms) return '';
  return new Date(ms).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
/* History and Account are their own full pages; the dashboard keeps the
   file/Excel/PDF actions. Client-side state (loaded workbook, selection)
   is untouched by page switches, so coming back shows the same results. */
function showPage(view) {
  state.page = view;
  document.getElementById('dashView').style.display = view === 'dash' ? '' : 'none';
  document.getElementById('historyView').style.display = view === 'history' ? '' : 'none';
  document.getElementById('accountView').style.display = view === 'account' ? '' : 'none';
  var onDash = view === 'dash';
  document.getElementById('uploadLabel').style.display = onDash ? 'inline-block' : 'none';
  document.getElementById('downloadBtn').style.display = onDash ? '' : 'none';
  document.getElementById('pdfBtn').style.display = onDash ? '' : 'none';
  if (state.mode === 'accounts') {
    document.getElementById('historyBtn').style.display = view === 'history' ? 'none' : '';
    document.getElementById('accountBtn').style.display = view === 'account' ? 'none' : '';
  }
  if (view === 'history') loadHistory();
  if (view === 'account') loadUsers();
  window.scrollTo(0, 0);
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
            loadAnalysis(res.j); showPage('dash');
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
document.getElementById('accountBtn').addEventListener('click', function () { showPage('account'); });
document.getElementById('historyBtn').addEventListener('click', function () { showPage('history'); });
document.getElementById('historyBackBtn').addEventListener('click', function () { showPage('dash'); });
document.getElementById('accountBackBtn').addEventListener('click', function () { showPage('dash'); });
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
