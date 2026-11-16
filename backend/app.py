"""R&S vendor price analysis - hosted fullstack backend.

The server owns everything the demo needs to explain: session login,
input validation, Excel parsing, all output calculations and the Excel
export. The frontend only renders what GET /api/analysis returns.

Two storage modes:
- Legacy mode (no DATABASE_URL): one shared login from APP_USER/APP_PASS,
  dataset and records in backend/data/*.json (unchanged original behavior).
- Account mode (DATABASE_URL set): per-user accounts in the database, each
  with its own dataset, manual records, snapshots and synced history. The
  admin is seeded from APP_USER/APP_PASS only when the users table is empty.

Run locally:
    pip install -r requirements.txt
    APP_USER=admin APP_PASS=admin123 SECRET_KEY=change-me python backend/app.py
    -> http://localhost:5000

The app starts empty. Upload the workbook through the UI (it is parsed
server-side and stored as backend/data/items.json) or seed it with:
    python scripts/embed_data.py path/to/workbook.xlsx backend/data/items.json
Neither file is committed to git.
"""
import io
import json
import os
import secrets
import time
from urllib.parse import urlparse

from flask import Flask, jsonify, request, send_file, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

import reports
from transform import (aggregate, build_multi_xlsx, build_single_xlsx,
                       build_xlsx, compute_multi, compute_rows, compute_stats,
                       flat_to_pdata, multi_to_flat_rows, parse_input_aoa,
                       parse_workbook, period_end_key, single_view_rows,
                       validate_record, vendor_aggregate, vendor_summary)

BASE = os.path.dirname(os.path.abspath(__file__))
FRONTEND = os.path.normpath(os.path.join(BASE, '..', 'frontend'))
DATA_FILE = os.path.join(BASE, 'data', 'items.json')
RECORDS_FILE = os.path.join(BASE, 'data', 'records.json')

ACCOUNT_MODE = bool(os.environ.get('DATABASE_URL'))

app = Flask(__name__, static_folder=FRONTEND, static_url_path='')
app.secret_key = os.environ.get('SECRET_KEY', 'dev-only-change-me')
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1',
    PERMANENT_SESSION_LIFETIME=28800,
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,  # uploads are small workbooks; reject junk early
)
APP_USER = os.environ.get('APP_USER', 'admin')
APP_PASS = os.environ.get('APP_PASS', 'admin123')

PERIOD1 = '2025'
PERIOD2 = 'Aug 2026'

if ACCOUNT_MODE:
    import db as store
    store.init_db()
    store.bootstrap_admin(APP_USER, generate_password_hash(APP_PASS))

# Login throttle: 5 failures on a username locks it for 60 seconds.
# In-memory is fine for a single-instance free deployment.
_login_fails = {}
_THROTTLE_AFTER = 5
_THROTTLE_SECONDS = 60


def _throttled(username):
    fails, until = _login_fails.get(username, (0, 0))
    return time.time() < until


def _note_login_fail(username):
    fails, _ = _login_fails.get(username, (0, 0))
    fails += 1
    until = time.time() + _THROTTLE_SECONDS if fails >= _THROTTLE_AFTER else 0
    _login_fails[username] = (fails, until)


def _note_login_ok(username):
    _login_fails.pop(username, None)


# ---------- auth / CSRF ----------

def current_user():
    """Account mode: the re-read user row (revocation-safe). Legacy mode: a
    shim when the shared session is authenticated. None when signed out."""
    if not ACCOUNT_MODE:
        if session.get('auth'):
            return {'id': None, 'username': APP_USER, 'role': 'admin', 'legacy': True}
        return None
    uid = session.get('uid')
    if not uid:
        return None
    with store.session_scope() as s:
        user = store.get_user(s, uid)
        # Re-read per request: disabling or a password change (pw_version bump)
        # revokes live sessions immediately.
        if not user or user.disabled or user.pw_version != session.get('pwv'):
            session.clear()
            return None
        return {'id': user.id, 'username': user.username, 'role': user.role,
                'legacy': False}


def require_auth():
    if not current_user():
        return jsonify({'error': 'authentication required'}), 401
    return None


def require_admin(user):
    if user['role'] != 'admin':
        return jsonify({'error': 'admin only'}), 403
    return None


def _origin_ok():
    origin = request.headers.get('Origin') or request.headers.get('Referer')
    if not origin:
        return True  # non-browser clients; the session-bound token still gates
    return urlparse(origin).netloc == request.host


def csrf_protect():
    """Mutating routes: custom-header marker + Origin/Referer host match.
    Authenticated mutations additionally need the session-bound token that
    /api/ping hands out (login itself has no session yet)."""
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return jsonify({'error': 'forbidden'}), 403
    if not _origin_ok():
        return jsonify({'error': 'forbidden'}), 403
    if request.endpoint not in ('login',):
        if request.headers.get('X-CSRF-Token') != session.get('csrf'):
            return jsonify({'error': 'forbidden'}), 403
    return None


# ---------- storage dispatch (files in legacy mode, DB rows in account mode) ----------

def load_dataset(user):
    if ACCOUNT_MODE:
        return store.load_dataset(user['id'])
    if not os.path.exists(DATA_FILE):
        return None
    with open(DATA_FILE) as f:
        return json.load(f)


def save_dataset(user, ds):
    if ACCOUNT_MODE:
        store.save_dataset(user['id'], ds)
        return
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, 'w') as f:
        json.dump(ds, f)


def load_records(user):
    if ACCOUNT_MODE:
        return store.load_records(user['id'])
    if os.path.exists(RECORDS_FILE):
        with open(RECORDS_FILE) as f:
            return json.load(f)
    return []


def save_records(user, recs):
    # Only legacy mode rewrites the whole list; account mode mutates per row.
    os.makedirs(os.path.dirname(RECORDS_FILE), exist_ok=True)
    with open(RECORDS_FILE, 'w') as f:
        json.dump(recs, f)


def log_history(user, action, detail=''):
    if ACCOUNT_MODE and not user['legacy']:
        store.add_history(user['id'], action, detail)


def _period_order(periods):
    """Periods sorted by their RECORDED date ranges (then declared order)."""
    return sorted(periods, key=lambda p: (period_end_key(p), p.get('n', 0)))


def _stamp_provenance(rec, periods, selection):
    """Stamp a manual record with the period labels+ranges it was entered
    against, so later files can never invent a mapping for it. Baseline =
    the selection's anchor when one is set, else the earliest period by
    recorded date range; comparison = the latest period by date range."""
    ordered = _period_order(periods)
    if not ordered:
        return rec
    cmp_p = ordered[-1]
    base_p = None
    anchor = (selection or {}).get('anchor')
    if anchor:
        base_p = next((p for p in periods if p['id'] == anchor), None)
    if base_p is None and len(ordered) > 1:
        base_p = ordered[0]
    prov = {'cmp_label': cmp_p['label'], 'cmp_range': cmp_p.get('range') or ''}
    if base_p is not None and base_p['id'] != cmp_p['id']:
        prov['base_label'] = base_p['label']
        prov['base_range'] = base_p.get('range') or ''
    rec = dict(rec)
    rec['prov'] = prov
    return rec


def _find_period(periods, label, rng):
    """Match a recorded label against current periods; when both sides carry
    a date range they must agree. No match -> None (never a guess)."""
    if not label:
        return None
    for i, p in enumerate(periods):
        if p['label'] != label:
            continue
        if rng and p.get('range') and p['range'] != rng:
            continue
        return i
    return None


def _record_periods(rec, periods):
    """(baseline index, comparison index) for a manual record, or Nones.
    Stamped records use their stamp. UNSTAMPED records only map in legacy
    mode, where the old fixed two-period system is their recorded origin;
    in account mode they stay unmapped rather than inventing a baseline."""
    prov = rec.get('prov')
    if not prov:
        if ACCOUNT_MODE:
            return None, None
        prov = {'base_label': PERIOD1, 'cmp_label': PERIOD2}
    bi = _find_period(periods, prov.get('base_label'), prov.get('base_range') or '')
    ci = _find_period(periods, prov.get('cmp_label'), prov.get('cmp_range') or '')
    return bi, ci


def _manual_as_items(recs, periods):
    """Historic manual records (read-only legacy; no add path) join the
    comparison ONLY through their recorded period provenance. Records whose
    comparison period is not present in the loaded file are left out of the
    math entirely and reported as unmapped; a record with a comparison
    period but no recoverable baseline shows with a no-anchor flag."""
    n = len(periods)
    out = []
    unmapped = 0
    if n == 0:
        return out, len(recs)
    for rec in recs:
        row, err = validate_record(rec)
        if not row:
            continue
        bi, ci = _record_periods(rec, periods)
        if ci is None:
            unmapped += 1
            continue
        pdata = [{'qty': 0, 'unit': row['unit'], 'purchase': 0} for _ in range(n)]
        pdata[ci] = {'qty': row['qty'], 'unit': row['unit'], 'purchase': row['purchase']}
        if row['price1'] and bi is not None and bi != ci:
            # the record's own baseline-period unit price; _carrier marks it as
            # a price carrier ONLY - never a purchase in listings/comparisons
            pdata[bi] = {'qty': 1, 'unit': row['unit'], 'purchase': row['price1'],
                         '_carrier': True}
        out.append({'account': row['account'], 'vendor': row['vendor'] + ' (manual)',
                    'item': row['item'], 'product': row['product'], 'pdata': pdata,
                    '_manual': True})
    return out, unmapped


def _comparison(user):
    """Shared multi-period comparison state for analysis/export."""
    ds = load_dataset(user)
    periods, items = flat_to_pdata(ds)
    sel = (ds.get('selection') if ds else None) or {'years': [], 'anchor': None}
    years = [y for y in sel.get('years', []) if y in {p['id'] for p in periods}]
    anchor = sel.get('anchor') if sel.get('anchor') in {p['id'] for p in periods} else None
    manual, unmapped = _manual_as_items(load_records(user), periods)
    items = items + manual
    if not years:
        return ds, periods, years, anchor, [], {}, [], unmapped, {}, {}
    if len(years) == 1:
        # single-period view: purchase listing only, no comparison at all
        listing = single_view_rows(items, periods, years[0])
        return ds, periods, years, None, listing, {}, [], unmapped, {}, {}
    rows, meta = compute_multi(items, periods, years, anchor)
    cmp_ids = [pid for pid in years if pid != anchor]
    cmp_ids.sort(key=lambda pid: period_end_key(next(p for p in periods if p['id'] == pid)))
    per_year = {pid: aggregate(rows, pid) for pid in cmp_ids}
    # purchase totals for EVERY selected period, anchor included
    idx = {p['id']: i for i, p in enumerate(periods)}
    spend_by_year = {}
    vendor_spend = {}
    for pid in years:
        i = idx[pid]
        total = 0.0
        vs = {}
        for it in items:
            d = it['pdata'][i] if i < len(it.get('pdata') or []) else None
            if d and not d.get('_carrier') and (d.get('qty') or 0) > 0:
                total += d['purchase']
                vs[it['vendor']] = vs.get(it['vendor'], 0.0) + d['purchase']
        spend_by_year[pid] = total
        vendor_spend[pid] = vs
    return ds, periods, years, anchor, rows, per_year, cmp_ids, unmapped, spend_by_year, vendor_spend


def current_rows(user):
    ds = load_dataset(user)
    items = ds['items'] if ds else []
    rows = compute_rows(items)
    for rec in load_records(user):
        row, err = validate_record(rec)
        if row:
            rows.append(row)
    return rows, ds


def analysis_payload(user):
    ds, periods, years, anchor, rows, per_year, cmp_ids, unmapped, spend_by_year, vendor_spend = _comparison(user)
    latest = cmp_ids[-1] if cmp_ids else None  # latest comparison year; anchor can be latest selected, never self-compared
    vendors = {pid: vendor_aggregate(rows, pid) for pid in cmp_ids}
    return {
        'source': ds['source'] if ds else None,
        'periods': [{'id': p['id'], 'label': p['label'], 'range': p['range'],
                     'partial': bool(p.get('partial'))} for p in periods],
        'selection': {'years': years, 'anchor': anchor},
        'view': ('setup' if not years else ('single' if not cmp_ids else 'compare')),
        'cmpYears': cmp_ids,
        'latest': latest,
        'headline': per_year.get(latest) if latest else None,
        'perYear': per_year,
        'vendors': vendors,
        'rows': rows,
        'records': load_records(user),
        'unmappedRecords': unmapped,
        'spendByYear': spend_by_year,
        'vendorSpend': vendor_spend,
        'mode': 'accounts' if ACCOUNT_MODE else 'legacy',
        'username': user['username'],
        'role': user['role'],
    }


@app.route('/api/selection', methods=['PUT'])
def put_selection():
    denied = require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    ds = load_dataset(user)
    if not ds:
        return jsonify({'error': 'no workbook loaded'}), 400
    periods, _ = flat_to_pdata(ds)
    valid = {p['id'] for p in periods}
    body = request.get_json(silent=True) or {}
    years = [y for y in (body.get('years') or []) if y in valid]
    anchor = body.get('anchor')
    if anchor not in valid or anchor not in years:
        anchor = None
    if len(years) < 2:
        anchor = None  # single-period view needs no anchor
    ds['selection'] = {'years': years, 'anchor': anchor}
    save_dataset(user, ds)
    log_history(user, 'selection', '%d periods, anchor %s' % (len(years), anchor or '-'))
    return jsonify(analysis_payload(user))


@app.route('/')
def index():
    return send_from_directory(FRONTEND, 'index.html')


@app.route('/api/ping')
def ping():
    user = current_user()
    if user and not session.get('csrf'):
        session['csrf'] = secrets.token_hex(16)
    return jsonify({'backend': True, 'authed': bool(user),
                    'mode': 'accounts' if ACCOUNT_MODE else 'legacy',
                    'username': user['username'] if user else None,
                    'role': user['role'] if user else None,
                    'csrf': session.get('csrf') if user else None})


@app.route('/api/login', methods=['POST'])
def login():
    denied = csrf_protect()
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    username = str(body.get('username', '')).strip()
    password = str(body.get('password', ''))
    if not username or not password:
        return jsonify({'error': 'invalid credentials'}), 401
    if _throttled(username):
        return jsonify({'error': 'too many attempts - try again shortly'}), 429
    if ACCOUNT_MODE:
        with store.session_scope() as s:
            u = store.get_user_by_name(s, username)
            ok = u and not u.disabled and check_password_hash(u.password_hash, password)
            uid, pwv = (u.id, u.pw_version) if ok else (None, None)
        if ok:
            session.clear()
            session['uid'] = uid
            session['pwv'] = pwv
            session['csrf'] = secrets.token_hex(16)
            _note_login_ok(username)
            return jsonify({'ok': True})
        _note_login_fail(username)
        return jsonify({'error': 'invalid credentials'}), 401
    else:
        ok = username == APP_USER and password == APP_PASS
        if ok:
            session.clear()
            session['auth'] = True
            session['csrf'] = secrets.token_hex(16)
            _note_login_ok(username)
            return jsonify({'ok': True})
    _note_login_fail(username)
    return jsonify({'error': 'invalid credentials'}), 401


@app.route('/api/logout')
def logout():
    session.clear()
    return jsonify({'ok': True})


@app.route('/api/analysis')
def analysis():
    denied = require_auth()
    if denied:
        return denied
    return jsonify(analysis_payload(current_user()))


@app.route('/api/upload', methods=['POST'])
def upload():
    denied = require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({'error': 'no file uploaded'}), 400
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(f.read()), data_only=True)
        sheet = wb['Input'] if 'Input' in wb.sheetnames else wb[wb.sheetnames[0]]
        aoa = [list(r) for r in sheet.iter_rows(values_only=True)]
        periods, items = parse_workbook(aoa)
    except Exception:
        return jsonify({'error': 'could not read that file - upload the "Vendor/Item statistics" workbook'}), 400
    if not items:
        return jsonify({'error': 'no item rows found in that file'}), 400
    ds = {'source': f.filename, 'periods': periods, 'items': items,
          'selection': {'years': [], 'anchor': None}}
    save_dataset(user, ds)
    if ACCOUNT_MODE:
        store.add_snapshot(user['id'], f.filename,
                           {'source': f.filename, 'periods': periods, 'items': items,
                            'records': load_records(user)})
        log_history(user, 'upload', f.filename)
    return jsonify(analysis_payload(user))


@app.route('/api/records', methods=['POST'])
def add_record():
    denied = require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    rec = request.get_json(silent=True) or {}
    row, err = validate_record(rec)
    if err:
        return jsonify({'error': err}), 400
    clean = {k: rec.get(k) for k in ('vendor', 'account', 'item', 'product',
                                     'unit', 'qty', 'purchase', 'price1')}
    ds = load_dataset(user)
    periods, _ = flat_to_pdata(ds)
    clean = _stamp_provenance(clean, periods, (ds or {}).get('selection'))
    if ACCOUNT_MODE:
        store.add_record(user['id'], clean)
        log_history(user, 'record-add', '%s - %s' % (rec.get('vendor'), rec.get('item')))
    else:
        recs = load_records(user)
        recs.append(clean)
        save_records(user, recs)
    return jsonify(analysis_payload(user))


@app.route('/api/records/<int:i>', methods=['DELETE'])
def delete_record(i):
    denied = require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    if ACCOUNT_MODE:
        store.delete_record(user['id'], i)
        log_history(user, 'record-delete', '#%d' % (i + 1))
    else:
        recs = load_records(user)
        if 0 <= i < len(recs):
            recs.pop(i)
            save_records(user, recs)
    return jsonify(analysis_payload(user))


@app.route('/api/records', methods=['DELETE'])
def clear_records():
    denied = require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    if ACCOUNT_MODE:
        store.clear_records(user['id'])
        log_history(user, 'records-clear', '')
    else:
        save_records(user, [])
    return jsonify(analysis_payload(user))


@app.route('/api/download')
def download():
    denied = require_auth()
    if denied:
        return denied
    user = current_user()
    ds, periods, years, anchor, rows, per_year, cmp_ids, _unmapped, _sby, _vs = _comparison(user)
    if not years:
        return jsonify({'error': 'nothing to export yet - select periods first'}), 400
    plabel = {p['id']: p['label'] for p in periods}
    tmp = os.path.join(BASE, 'data', 'export.xlsx')
    # Account mode never writes local files, so on a fresh deploy the data
    # dir does not exist yet; the xlsx writers cannot create it themselves.
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    if not cmp_ids:
        # single-period view: purchase listing, no comparison
        label = plabel.get(years[0], years[0])
        if not rows:
            return jsonify({'error': 'nothing to export yet'}), 400
        build_single_xlsx(rows, tmp, label)
        log_history(user, 'export', '%d rows, %s listing' % (len(rows), label))
        return send_file(tmp, as_attachment=True,
                         download_name='Purchase_Price_Analysis_%s.xlsx' % label.replace(' ', '_'),
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    anchor_label = plabel.get(anchor, 'anchor')
    build_multi_xlsx(rows, tmp, cmp_ids, anchor_label, plabel)
    total = sum(len(multi_to_flat_rows(rows, pid, anchor_label, plabel.get(pid, pid))) for pid in cmp_ids)
    names = '_'.join(plabel.get(pid, pid).replace(' ', '') for pid in cmp_ids)
    log_history(user, 'export', '%d rows across %d comparisons vs %s' % (total, len(cmp_ids), anchor_label))
    return send_file(tmp, as_attachment=True,
                     download_name='Purchase_Price_Analysis_%s_vs_%s.xlsx' % (names, anchor_label.replace(' ', '_')),
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ---------- per-output downloads and the clean PDF report ----------

def _safe(label):
    return ''.join(ch if ch.isalnum() else '_' for ch in label).strip('_') or 'export'


def _export_context(kinds):
    """Auth + current payload, only for the views that make `kinds` exportable."""
    denied = require_auth()
    if denied:
        return None, None, denied
    user = current_user()
    p = analysis_payload(user)
    if p['view'] not in kinds:
        return user, p, (jsonify({'error': 'nothing to export for the current selection'}), 400)
    if p['view'] != 'setup' and not p.get('rows'):
        return user, p, (jsonify({'error': 'nothing to export yet'}), 400)
    return user, p, None


def _send_bytes(buf, name, mime):
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=name, mimetype=mime)


_XLSX_EXPORTS = {
    'top-items': ('compare', reports.build_top_items_xlsx, 'Top20_Products'),
    'top-vendors': ('compare', reports.build_top_vendors_xlsx, 'Top20_Vendors'),
    'detail': ('compare', None, 'Item_detail'),
    'purchases': ('single', reports.build_single_purchases_xlsx, 'Purchases'),
    'vendor-totals': ('single', reports.build_single_vendors_xlsx, 'Vendor_Totals'),
}


@app.route('/api/export/<kind>.xlsx')
def export_table(kind):
    spec = _XLSX_EXPORTS.get(kind)
    if not spec:
        return jsonify({'error': 'unknown export'}), 404
    user, p, err = _export_context((spec[0],))
    if err:
        return err
    buf = io.BytesIO()
    if kind == 'detail':
        reports.build_detail_xlsx(p, buf, request.args.get('filter', 'all'), request.args.get('q', ''))
    else:
        spec[1](p, buf)
    plabel = {q['id']: q['label'] for q in p['periods']}
    if spec[0] == 'compare':
        tag = '%s_vs_%s' % ('_'.join(_safe(plabel[x]) for x in p['cmpYears']), _safe(plabel[p['selection']['anchor']]))
    else:
        tag = _safe(plabel[p['selection']['years'][0]])
    log_history(user, 'export', '%s table' % kind)
    return _send_bytes(buf, '%s_%s.xlsx' % (spec[2], tag), reports.XLSX_MIME)


@app.route('/api/export/report.pdf')
def export_pdf():
    user, p, err = _export_context(('compare', 'single'))
    if err:
        return err
    buf = io.BytesIO()
    reports.build_pdf(p, buf)
    plabel = {q['id']: q['label'] for q in p['periods']}
    if p['view'] == 'compare':
        tag = '%s_vs_%s' % ('_'.join(_safe(plabel[x]) for x in p['cmpYears']), _safe(plabel[p['selection']['anchor']]))
    else:
        tag = _safe(plabel[p['selection']['years'][0]])
    log_history(user, 'export', 'PDF report')
    return _send_bytes(buf, 'Purchase_Price_Analysis_%s.pdf' % tag, 'application/pdf')


# ---------- account mode only: history, snapshots, account & admin ----------

def _accounts_only():
    if not ACCOUNT_MODE:
        return jsonify({'error': 'not available in legacy mode'}), 404
    return None


@app.route('/api/history')
def history():
    denied = _accounts_only() or require_auth()
    if denied:
        return denied
    user = current_user()
    return jsonify({'entries': store.list_history(user['id']),
                    'snapshots': store.list_snapshots(user['id'])})


@app.route('/api/snapshots/<int:snap_id>/restore', methods=['POST'])
def restore_snapshot(snap_id):
    denied = _accounts_only() or require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    snap = store.get_snapshot(user['id'], snap_id)
    if not snap:
        return jsonify({'error': 'snapshot not found'}), 404
    data = snap['data'] or {}
    ds = {'source': data.get('source'), 'items': data.get('items', []),
          'selection': data.get('selection') or {'years': [], 'anchor': None}}
    if data.get('periods'):
        ds['periods'] = data['periods']
    else:
        ds['period1'] = data.get('period1') or PERIOD1
        ds['period2'] = data.get('period2') or PERIOD2
    save_dataset(user, ds)
    # Restore the manual records captured with the snapshot (legacy records included).
    # Unstamped ones inherit the restored dataset's OWN recorded period labels.
    periods, _ = flat_to_pdata(ds)
    ordered = _period_order(periods)
    store.clear_records(user['id'])
    for rec in data.get('records', []):
        rec = dict(rec)
        if 'prov' not in rec and len(ordered) >= 2:
            rec['prov'] = {'base_label': ordered[0]['label'], 'base_range': ordered[0].get('range') or '',
                           'cmp_label': ordered[-1]['label'], 'cmp_range': ordered[-1].get('range') or ''}
        store.add_record(user['id'], rec)
    log_history(user, 'snapshot-restore', snap['label'] or '')
    return jsonify(analysis_payload(user))


@app.route('/api/account/password', methods=['POST'])
def change_password():
    denied = _accounts_only() or require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    body = request.get_json(silent=True) or {}
    current = str(body.get('current', ''))
    new = str(body.get('new', ''))
    if len(new) < 6:
        return jsonify({'error': 'new password must be at least 6 characters'}), 400
    with store.session_scope() as s:
        u = store.get_user(s, user['id'])
        if not check_password_hash(u.password_hash, current):
            return jsonify({'error': 'current password is wrong'}), 403
        u.password_hash = generate_password_hash(new)
        u.pw_version += 1  # revokes every OTHER session of this user
        s.flush()
        session['pwv'] = u.pw_version  # this session stays signed in
    log_history(user, 'password-change', '')
    return jsonify({'ok': True})


def _user_json(u):
    return {'id': u.id, 'username': u.username, 'role': u.role,
            'disabled': bool(u.disabled), 'created_at': u.created_at}


@app.route('/api/admin/users')
def admin_users():
    denied = _accounts_only() or require_auth()
    if denied:
        return denied
    user = current_user()
    denied = require_admin(user)
    if denied:
        return denied
    from sqlalchemy import select
    with store.session_scope() as s:
        users = s.execute(select(store.User).order_by(store.User.id)).scalars().all()
        return jsonify({'users': [_user_json(u) for u in users]})


@app.route('/api/admin/users', methods=['POST'])
def admin_create_user():
    denied = _accounts_only() or require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    denied = require_admin(user)
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    username = str(body.get('username', '')).strip()
    password = str(body.get('password', ''))
    role = 'admin' if body.get('role') == 'admin' else 'member'
    if not username or len(password) < 6:
        return jsonify({'error': 'username required and password at least 6 characters'}), 400
    with store.session_scope() as s:
        if store.get_user_by_name(s, username):
            return jsonify({'error': 'username already exists'}), 409
        u = store.User(username=username, password_hash=generate_password_hash(password),
                       role=role, pw_version=1, created_at=int(time.time() * 1000))
        s.add(u)
        s.flush()
        uj = _user_json(u)
    log_history(user, 'user-create', username)
    return jsonify({'ok': True, 'user': uj})


def _admin_target(s, user, uid):
    target = store.get_user(s, uid)
    if not target:
        return None, (jsonify({'error': 'user not found'}), 404)
    if target.id == user['id']:
        return None, (jsonify({'error': 'use the account panel for your own account'}), 400)
    return target, None


@app.route('/api/admin/users/<int:uid>/disable', methods=['POST'])
def admin_disable_user(uid):
    denied = _accounts_only() or require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    denied = require_admin(user)
    if denied:
        return denied
    with store.session_scope() as s:
        target, err = _admin_target(s, user, uid)
        if err:
            return err
        target.disabled = True  # live sessions of this user are revoked on next request
        uname = target.username
    log_history(user, 'user-disable', uname)
    return jsonify({'ok': True})


@app.route('/api/admin/users/<int:uid>/enable', methods=['POST'])
def admin_enable_user(uid):
    denied = _accounts_only() or require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    denied = require_admin(user)
    if denied:
        return denied
    with store.session_scope() as s:
        target, err = _admin_target(s, user, uid)
        if err:
            return err
        target.disabled = False
        uname = target.username
    log_history(user, 'user-enable', uname)
    return jsonify({'ok': True})


@app.route('/api/admin/users/<int:uid>/reset-password', methods=['POST'])
def admin_reset_password(uid):
    denied = _accounts_only() or require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    denied = require_admin(user)
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    new = str(body.get('password', ''))
    if len(new) < 6:
        return jsonify({'error': 'password must be at least 6 characters'}), 400
    with store.session_scope() as s:
        target, err = _admin_target(s, user, uid)
        if err:
            return err
        target.password_hash = generate_password_hash(new)
        target.pw_version += 1  # revokes that user's live sessions
        uname = target.username
    log_history(user, 'user-reset-password', uname)
    return jsonify({'ok': True})


# Legacy one-way import: adopt the server's old file-based data into the
# signed-in ADMIN's account. Admin-only; the frontend requires an explicit
# confirmation, and the banner is only offered to admins.
@app.route('/api/legacy/status')
def legacy_status():
    denied = _accounts_only() or require_auth()
    if denied:
        return denied
    user = current_user()
    available = (user['role'] == 'admin'
                 and os.path.exists(DATA_FILE))
    return jsonify({'available': bool(available)})


@app.route('/api/legacy/import', methods=['POST'])
def legacy_import():
    denied = _accounts_only() or require_auth() or csrf_protect()
    if denied:
        return denied
    user = current_user()
    denied = require_admin(user)
    if denied:
        return denied
    if not os.path.exists(DATA_FILE):
        return jsonify({'error': 'no legacy data on the server'}), 404
    with open(DATA_FILE) as f:
        ds = json.load(f)
    save_dataset(user, ds)
    recs = []
    if os.path.exists(RECORDS_FILE):
        with open(RECORDS_FILE) as f:
            recs = json.load(f)
    # stamp imported records with their recorded origin: the old fixed
    # two-period system (or the period labels the legacy dataset itself stored)
    base_label = ds.get('period1') or PERIOD1
    cmp_label = ds.get('period2') or PERIOD2
    stamped = []
    for rec in recs:
        rec = dict(rec)
        if 'prov' not in rec:
            rec['prov'] = {'base_label': base_label, 'base_range': '',
                           'cmp_label': cmp_label, 'cmp_range': ''}
        stamped.append(rec)
    store.clear_records(user['id'])
    for rec in stamped:
        store.add_record(user['id'], rec)
    store.add_snapshot(user['id'], 'legacy import: %s' % (ds.get('source') or 'server data'),
                       {'source': ds.get('source'), 'periods': ds.get('periods'),
                        'period1': base_label, 'period2': cmp_label,
                        'items': ds.get('items', []),
                        'records': stamped})
    log_history(user, 'legacy-import', ds.get('source') or '')
    return jsonify(analysis_payload(user))


@app.errorhandler(413)
def too_large(_e):
    return jsonify({'error': 'file too large (16 MB max)'}), 413


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
