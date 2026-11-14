"""R&S vendor price analysis - hosted fullstack backend.

The server owns everything the demo needs to explain: session login,
input validation, Excel parsing, all output calculations and the Excel
export. The frontend only renders what GET /api/analysis returns.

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

from flask import Flask, jsonify, request, send_file, send_from_directory, session

from transform import (build_xlsx, compute_rows, compute_stats, parse_input_aoa,
                       validate_record, vendor_summary)

BASE = os.path.dirname(os.path.abspath(__file__))
FRONTEND = os.path.normpath(os.path.join(BASE, '..', 'frontend'))
DATA_FILE = os.path.join(BASE, 'data', 'items.json')
RECORDS_FILE = os.path.join(BASE, 'data', 'records.json')

app = Flask(__name__, static_folder=FRONTEND, static_url_path='')
app.secret_key = os.environ.get('SECRET_KEY', 'dev-only-change-me')
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1',
    PERMANENT_SESSION_LIFETIME=28800,
)
APP_USER = os.environ.get('APP_USER', 'admin')
APP_PASS = os.environ.get('APP_PASS', 'admin123')

PERIOD1 = '2025'
PERIOD2 = 'Aug 2026'


def authed():
    return bool(session.get('auth'))


def require_auth():
    if not authed():
        return jsonify({'error': 'authentication required'}), 401
    return None


def load_dataset():
    if not os.path.exists(DATA_FILE):
        return None
    with open(DATA_FILE) as f:
        return json.load(f)


def save_dataset(ds):
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, 'w') as f:
        json.dump(ds, f)


def load_records():
    if os.path.exists(RECORDS_FILE):
        with open(RECORDS_FILE) as f:
            return json.load(f)
    return []


def save_records(recs):
    os.makedirs(os.path.dirname(RECORDS_FILE), exist_ok=True)
    with open(RECORDS_FILE, 'w') as f:
        json.dump(recs, f)


def current_rows():
    ds = load_dataset()
    items = ds['items'] if ds else []
    rows = compute_rows(items)
    for rec in load_records():
        row, err = validate_record(rec)
        if row:
            rows.append(row)
    return rows, ds


def analysis_payload():
    rows, ds = current_rows()
    items = ds['items'] if ds else []
    stats = compute_stats(rows)
    summary = vendor_summary(items, rows)
    stats['vendorsTotal'] = len(summary)
    stats['vendorsActive'] = sum(1 for v in summary.values() if v['items'] > 0)
    return {
        'source': ds['source'] if ds else None,
        'period1': ds.get('period1', PERIOD1) if ds else PERIOD1,
        'period2': ds.get('period2', PERIOD2) if ds else PERIOD2,
        'rows': rows,
        'stats': stats,
        'vendorSummary': summary,
        'records': load_records(),
    }


@app.route('/')
def index():
    return send_from_directory(FRONTEND, 'index.html')


@app.route('/api/ping')
def ping():
    return jsonify({'backend': True, 'authed': authed()})


@app.route('/api/login', methods=['POST'])
def login():
    body = request.get_json(silent=True) or {}
    if body.get('username') == APP_USER and body.get('password') == APP_PASS:
        session['auth'] = True
        return jsonify({'ok': True})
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
    return jsonify(analysis_payload())


@app.route('/api/upload', methods=['POST'])
def upload():
    denied = require_auth()
    if denied:
        return denied
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({'error': 'no file uploaded'}), 400
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(f.read()), data_only=True)
        sheet = wb['Input'] if 'Input' in wb.sheetnames else wb[wb.sheetnames[0]]
        aoa = [list(r) for r in sheet.iter_rows(values_only=True)]
        items = parse_input_aoa(aoa)
    except Exception:
        return jsonify({'error': 'could not read that file - upload the "Vendor/Item statistics" workbook'}) , 400
    if not items:
        return jsonify({'error': 'no item rows found in that file'}), 400
    save_dataset({'source': f.filename, 'period1': PERIOD1, 'period2': PERIOD2, 'items': items})
    return jsonify(analysis_payload())


@app.route('/api/records', methods=['POST'])
def add_record():
    denied = require_auth()
    if denied:
        return denied
    rec = request.get_json(silent=True) or {}
    row, err = validate_record(rec)
    if err:
        return jsonify({'error': err}), 400
    recs = load_records()
    recs.append({k: rec.get(k) for k in ('vendor', 'account', 'item', 'product', 'unit', 'qty', 'purchase', 'price1')})
    save_records(recs)
    return jsonify(analysis_payload())


@app.route('/api/records/<int:i>', methods=['DELETE'])
def delete_record(i):
    denied = require_auth()
    if denied:
        return denied
    recs = load_records()
    if 0 <= i < len(recs):
        recs.pop(i)
        save_records(recs)
    return jsonify(analysis_payload())


@app.route('/api/records', methods=['DELETE'])
def clear_records():
    denied = require_auth()
    if denied:
        return denied
    save_records([])
    return jsonify(analysis_payload())


@app.route('/api/download')
def download():
    denied = require_auth()
    if denied:
        return denied
    rows, ds = current_rows()
    if not rows:
        return jsonify({'error': 'nothing to export yet'}), 400
    tmp = os.path.join(BASE, 'data', 'export.xlsx')
    items = ds['items'] if ds else []
    build_xlsx(rows, tmp, summary=vendor_summary(items, rows))
    return send_file(tmp, as_attachment=True,
                     download_name='Vendor_Price_Analysis_Aug2026_vs_2025.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
