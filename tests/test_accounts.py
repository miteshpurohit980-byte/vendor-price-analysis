"""Account-mode + legacy-regression tests for the vendor price analysis backend.

Usage:
  python3 test_accounts.py            # legacy mode + account mode on SQLite
  python3 run_pg.py a|b               # account suite parts against PG_TEST_URL
Run from anywhere; repo layout: tests/ next to backend/.
"""
import os
import sys
import tempfile

import os as _os
sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', 'backend'))

PASSED = []
FAILED = []


def check(name, cond, extra=''):
    (PASSED if cond else FAILED).append(name)
    print(('PASS ' if cond else 'FAIL ') + name + ((' :: ' + str(extra)) if extra and not cond else ''))


def make_client(db_url=None):
    for var in ('DATABASE_URL',):
        os.environ.pop(var, None)
    if db_url:
        os.environ['DATABASE_URL'] = db_url
    for mod in list(sys.modules):
        if mod in ('app', 'db', 'transform'):
            del sys.modules[mod]
    import app as appmod
    appmod.app.config['TESTING'] = True
    return appmod, appmod.app.test_client()


def login(c, u, p, origin=None):
    h = {'X-Requested-With': 'XMLHttpRequest'}
    if origin:
        h['Origin'] = origin
    return c.post('/api/login', json={'username': u, 'password': p}, headers=h)


def csrf(c):
    return c.get('/api/ping').get_json()['csrf']


def auth_headers(c, origin=None, token=True):
    h = {'X-Requested-With': 'XMLHttpRequest'}
    if token:
        h['X-CSRF-Token'] = csrf(c)
    if origin:
        h['Origin'] = origin
    return h


def legacy_suite():
    print('--- legacy mode (no DATABASE_URL) ---')
    appmod, c = make_client()
    check('legacy: ping reports legacy mode', c.get('/api/ping').get_json()['mode'] == 'legacy')
    check('legacy: analysis requires auth', c.get('/api/analysis').status_code == 401)
    check('legacy: bad login 401', login(c, 'admin', 'wrong').status_code == 401)
    check('legacy: login without marker 403',
          c.post('/api/login', json={'username': 'admin', 'password': 'admin123'}).status_code == 403)
    check('legacy: login works', login(c, 'admin', 'admin123').status_code == 200)
    check('legacy: analysis authed', c.get('/api/analysis').status_code == 200)
    check('legacy: foreign Origin login 403',
          login(c, 'admin', 'admin123', origin='http://evil.example').status_code == 403)
    check('legacy: mutation without CSRF token 403',
          c.post('/api/records', json={'vendor': 'V', 'item': '1', 'product': 'P', 'unit': 'Pcs', 'qty': 1, 'purchase': 10},
                 headers={'X-Requested-With': 'XMLHttpRequest'}).status_code == 403)
    check('legacy: mutation with token works',
          c.post('/api/records', json={'vendor': 'V', 'item': '78000001', 'product': 'P', 'unit': 'Pcs', 'qty': 1, 'purchase': 10},
                 headers=auth_headers(c)).status_code == 200)
    check('legacy: record visible in analysis',
          any(r.get('vendor') == 'V' for r in c.get('/api/analysis').get_json()['records']))
    check('legacy: account endpoints 404 in legacy mode',
          c.get('/api/history').status_code == 404 and c.get('/api/admin/users').status_code == 404)


def account_suite_a(db_url, label):
    print('--- account mode A (%s) ---' % label)
    appmod, admin = make_client(db_url)
    import db as store

    # bootstrap: admin exists, seeded once
    u = store.get_user_by_name(store.db(), 'admin')
    check('%s: bootstrap seeded admin' % label, u is not None and u.role == 'admin')
    store.bootstrap_admin('admin', 'x')  # must NOT reset
    u2 = store.get_user_by_name(store.db(), 'admin')
    check('%s: bootstrap never resets existing admin' % label,
          u2.password_hash == u.password_hash and u2.pw_version == u.pw_version)

    # auth basics
    check('%s: ping reports accounts mode' % label,
          admin.get('/api/ping').get_json()['mode'] == 'accounts')
    check('%s: bad login 401' % label, login(admin, 'admin', 'nope').status_code == 401)
    check('%s: admin login works' % label, login(admin, 'admin', 'admin123').status_code == 200)

    # throttle: 5 failures -> 429
    c2 = appmod.app.test_client()
    codes = [login(c2, 'admin', 'bad%d' % i).status_code for i in range(6)]
    check('%s: throttle locks after 5 failures (429)' % label, codes[-1] == 429, codes)
    import app as appm2
    appm2._login_fails.clear()
    check('%s: throttle cleared, login ok' % label, login(c2, 'admin', 'admin123').status_code == 200)

    # CSRF matrix on an authed mutation
    check('%s: no marker 403' % label,
          admin.post('/api/records', json={'vendor': 'V', 'item': '1', 'product': 'P', 'unit': 'Pcs', 'qty': 1, 'purchase': 10}).status_code == 403)
    check('%s: no token 403' % label,
          admin.post('/api/records', json={'vendor': 'V', 'item': '1', 'product': 'P', 'unit': 'Pcs', 'qty': 1, 'purchase': 10},
                     headers={'X-Requested-With': 'XMLHttpRequest'}).status_code == 403)
    check('%s: wrong token 403' % label,
          admin.post('/api/records', json={'vendor': 'V', 'item': '1', 'product': 'P', 'unit': 'Pcs', 'qty': 1, 'purchase': 10},
                     headers={'X-Requested-With': 'XMLHttpRequest', 'X-CSRF-Token': 'bogus'}).status_code == 403)
    check('%s: foreign Origin 403' % label,
          admin.post('/api/records', json={'vendor': 'V', 'item': '1', 'product': 'P', 'unit': 'Pcs', 'qty': 1, 'purchase': 10},
                     headers=auth_headers(admin, origin='http://evil.example')).status_code == 403)

    # second user via admin API
    member = appmod.app.test_client()
    check('%s: member cannot list users (403 before existing)' % label,
          member.get('/api/admin/users').status_code == 401)
    r = admin.post('/api/admin/users', json={'username': 'member1', 'password': 'member123'},
                   headers=auth_headers(admin))
    check('%s: admin creates user' % label, r.status_code == 200 and r.get_json()['user']['role'] == 'member')
    uid_member = r.get_json()['user']['id']
    check('%s: duplicate username 409' % label,
          admin.post('/api/admin/users', json={'username': 'member1', 'password': 'member123'},
                     headers=auth_headers(admin)).status_code == 409)
    check('%s: member login works' % label, login(member, 'member1', 'member123').status_code == 200)
    check('%s: member cannot list users 403' % label, member.get('/api/admin/users').status_code == 403)

    # per-user isolation
    admin.post('/api/records', json={'vendor': 'AdminV', 'item': '78000001', 'product': 'A', 'unit': 'Pcs', 'qty': 1, 'purchase': 100},
               headers=auth_headers(admin))
    member.post('/api/records', json={'vendor': 'MemberV', 'item': '78000002', 'product': 'M', 'unit': 'Pcs', 'qty': 2, 'purchase': 50},
                headers=auth_headers(member))
    arecs = [r['vendor'] for r in admin.get('/api/analysis').get_json()['records']]
    mrecs = [r['vendor'] for r in member.get('/api/analysis').get_json()['records']]
    check('%s: per-user records isolated' % label,
          arecs == ['AdminV'] and mrecs == ['MemberV'], (arecs, mrecs))

    # history per user
    ahist = admin.get('/api/history').get_json()['entries']
    mhist = member.get('/api/history').get_json()['entries']
    check('%s: history is per-user' % label,
          any(h['action'] == 'record-add' for h in ahist)
          and all('AdminV' not in (h['detail'] or '') for h in mhist))

    # session revocation on disable
    admin.post('/api/admin/users/%d/disable' % uid_member, headers=auth_headers(admin))
    check('%s: disable revokes sessions immediately' % label,
          member.get('/api/analysis').status_code == 401)
    check('%s: disabled user cannot log in' % label,
          login(member, 'member1', 'member123').status_code == 401)
    admin.post('/api/admin/users/%d/enable' % uid_member, headers=auth_headers(admin))
    check('%s: enable restores login' % label, login(member, 'member1', 'member123').status_code == 200)

    # session revocation on password change (other sessions die, own survives)
    s1, s2 = appmod.app.test_client(), appmod.app.test_client()
    login(s1, 'member1', 'member123')
    login(s2, 'member1', 'member123')
    r = s1.post('/api/account/password', json={'current': 'member123', 'new': 'member456'},
                headers=auth_headers(s1))
    check('%s: password change works' % label, r.status_code == 200)
    check('%s: own session survives password change' % label, s1.get('/api/analysis').status_code == 200)
    check('%s: other session revoked by password change' % label, s2.get('/api/analysis').status_code == 401)
    check('%s: old password rejected' % label, login(s2, 'member1', 'member123').status_code == 401)
    check('%s: new password works' % label, login(s2, 'member1', 'member456').status_code == 200)
    check('%s: wrong current password 403' % label,
          s1.post('/api/account/password', json={'current': 'nope', 'new': 'member789'},
                  headers=auth_headers(s1)).status_code == 403)

    # self-disable blocked
    me = [u for u in admin.get('/api/admin/users').get_json()['users'] if u['username'] == 'admin'][0]
    check('%s: admin cannot disable self' % label,
          admin.post('/api/admin/users/%d/disable' % me['id'], headers=auth_headers(admin)).status_code == 400)


def account_suite_b(db_url, label):
    account_suite_b1(db_url, label)
    account_suite_b2(db_url, label)


def account_suite_b1(db_url, label):
    print('--- account mode B1 (%s) ---' % label)
    appmod, admin = make_client(db_url)
    import db as store
    s1 = appmod.app.test_client()
    login(admin, 'admin', 'admin123')
    login(s1, 'member1', 'member456')
    me = [u for u in admin.get('/api/admin/users').get_json()['users'] if u['username'] == 'admin'][0]

    # legacy import is admin-only
    check('%s: member legacy import 403' % label,
          s1.post('/api/legacy/import', headers=auth_headers(s1)).status_code == 403)
    check('%s: member legacy status not available' % label,
          s1.get('/api/legacy/status').get_json()['available'] is False)

    # snapshots: add 6, capped at 4, restore works
    for i in range(6):
        store.add_snapshot(me['id'], 'snap%d' % i, {'source': 's%d.xlsx' % i, 'items': [], 'records': []})
    snaps = admin.get('/api/history').get_json()['snapshots']
    check('%s: snapshots capped at 4, newest kept' % label,
          len(snaps) == 4 and snaps[0]['label'] == 'snap5', [s['label'] for s in snaps])
    r = admin.post('/api/snapshots/%d/restore' % snaps[0]['id'], headers=auth_headers(admin))
    check('%s: snapshot restore works' % label, r.status_code == 200)
    check('%s: restore of unknown snapshot 404' % label,
          admin.post('/api/snapshots/999999/restore', headers=auth_headers(admin)).status_code == 404)
    # member cannot restore admin's snapshot (ownership scoping)
    check('%s: snapshot scoped to owner' % label,
          s1.post('/api/snapshots/%d/restore' % snaps[0]['id'], headers=auth_headers(s1)).status_code == 404)

    # history capped at 40
    for i in range(50):
        store.add_history(me['id'], 'flood', 'n%d' % i)
    entries = admin.get('/api/history').get_json()['entries']
    check('%s: history capped at 40' % label, len(entries) == 40, len(entries))

    # epoch-millis timestamps survive (BigInteger on PG)
    check('%s: epoch-millis timestamps stored' % label,
          all(e['ts'] > 10**12 for e in entries[:3]), entries[:1])


def account_suite_b2(db_url, label):
    print('--- account mode B2 (%s) ---' % label)
    appmod, admin = make_client(db_url)
    s1 = appmod.app.test_client()
    login(admin, 'admin', 'admin123')
    login(s1, 'member1', 'member456')

    # upload flow (small synthetic workbook)
    import io
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.title = 'Input'
    ws.append([None] * 10); ws.append([None] * 10)
    ws.append(['Vendor account : 00000001', 'Name : TEST TRADERS'] + [None] * 8)
    ws.append(['Item number', 'Product name', 'Quantity', 'Unit', 'Purchase', 'Quantity', 'Unit', 'Purchase'] + [None] * 2)
    ws.append(['78000001', 'WIDGET', 10, 'Pcs', 1000, 12, 'Pcs', 1320] + [None] * 2)
    ws.append(['Total'] + [None] * 9)
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    r = admin.post('/api/upload', data={'file': (buf, 'test.xlsx')},
                   content_type='multipart/form-data', headers=auth_headers(admin))
    check('%s: upload works' % label, r.status_code == 200, r.get_json())
    # multi-year flow: rows appear only after a selection is stored
    payload = admin.get('/api/analysis').get_json()
    check('%s: upload gives periods, no rows before selection' % label,
          payload['view'] == 'setup' and len(payload['periods']) == 2 and
          payload['rows'] == [], {'view': payload.get('view')})
    r = admin.put('/api/selection', json={'years': ['p1', 'p2'], 'anchor': 'p1'},
                  headers=auth_headers(admin))
    check('%s: selection PUT works' % label, r.status_code == 200, r.get_json())
    payload = r.get_json()
    check('%s: anchor price is p1 price, p2 impact correct' % label,
          payload['view'] == 'compare' and payload['latest'] == 'p2' and
          len(payload['rows']) == 1 and
          abs(payload['rows'][0]['anchor_price'] - 100.0) < 0.01 and
          abs(payload['rows'][0]['years']['p2']['impact'] - 120.0) < 0.01 and
          abs(payload['headline']['impact'] - 120.0) < 0.01,
          payload.get('rows'))
    check('%s: anchor must be in selected years' % label,
          admin.put('/api/selection', json={'years': ['p1', 'p2'], 'anchor': 'p9'},
                    headers=auth_headers(admin)).get_json()['selection']['anchor'] is None)
    check('%s: single year means single view, no anchor' % label,
          admin.put('/api/selection', json={'years': ['p2'], 'anchor': 'p2'},
                    headers=auth_headers(admin)).get_json()['view'] == 'single')
    admin.put('/api/selection', json={'years': ['p1', 'p2'], 'anchor': 'p1'},
              headers=auth_headers(admin))
    payload = admin.get('/api/analysis').get_json()
    member_rows = s1.get('/api/analysis').get_json()['rows']
    check('%s: uploaded rows scoped to uploader' % label,
          len(payload['rows']) == 1 and
          all(r['product'] != 'WIDGET' for r in member_rows), member_rows)
    check('%s: upload created snapshot + history' % label,
          any(s['label'] == 'test.xlsx' for s in admin.get('/api/history').get_json()['snapshots']))


def _make_3period_wb():
    """3 periods: 2024, 2025, 2026 (Aug only); WIDGET prices 100 -> 110 -> 120."""
    import io
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = 'Input'
    for _ in range(5):
        ws.append([None] * 11)
    hdr = [None] * 11
    hdr[2] = 'Period 1: 01-01-2024 to 31-12-2024'
    hdr[5] = 'Period 2: 01-01-2025 to 31-12-2025'
    hdr[8] = 'Period 3 : 01-08-2026 to 31-08-2026'
    ws.append(hdr)
    ws.append(['Vendor account : 00000001', 'Name : TEST TRADERS'] + [None] * 9)
    ws.append(['Item number', 'Product name', 'Quantity', 'Unit', 'Purchase',
               'Quantity', 'Unit', 'Purchase', 'Quantity', 'Unit', 'Purchase'])
    ws.append(['78000001', 'WIDGET', 10, 'Pcs', 1000, 10, 'Pcs', 1100, 10, 'Pcs', 1200])
    ws.append(['Total'] + [None] * 10)
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    return buf


def redesign_suite(db_url, label):
    print('--- redesign semantics (%s) ---' % label)
    appmod, admin = make_client(db_url)
    login(admin, 'admin', 'admin123')
    r = admin.post('/api/upload', data={'file': (_make_3period_wb(), 'three.xlsx')},
                   content_type='multipart/form-data', headers=auth_headers(admin))
    check('%s: 3-period upload works' % label, r.status_code == 200, r.get_json())
    payload = admin.get('/api/analysis').get_json()
    check('%s: 3 periods detected with year labels+ranges+partial flags' % label,
          [p['label'] for p in payload['periods']] == ['2024', '2025', '2026'] and
          all(p['range'] for p in payload['periods']) and
          [p.get('partial') for p in payload['periods']] == [False, False, True],
          payload.get('periods'))

    # anchor on the LATEST selected year: comparisons are the earlier years,
    # latest headline is the latest comparison year, never a self-comparison
    payload = admin.put('/api/selection', json={'years': ['p1', 'p2', 'p3'], 'anchor': 'p3'},
                        headers=auth_headers(admin)).get_json()
    check('%s: anchor=latest selected -> cmp years are earlier ones' % label,
          payload['view'] == 'compare' and payload['cmpYears'] == ['p1', 'p2'] and
          payload['latest'] == 'p2' and 'p3' not in payload['perYear'],
          {'cmp': payload.get('cmpYears'), 'latest': payload.get('latest')})
    row = payload['rows'][0]
    check('%s: anchor=latest -> anchor price is p3 price' % label,
          abs(row['anchor_price'] - 120.0) < 0.01 and
          abs(row['years']['p1']['impact'] - (-200.0)) < 0.01 and
          abs(row['years']['p2']['impact'] - (-100.0)) < 0.01 and
          'p3' not in row['years'], row)

    # export preserves ALL selected comparisons, one labeled sheet each
    r = admin.get('/api/download')
    check('%s: multi-year export downloads' % label, r.status_code == 200, r.status_code)
    import io as _io
    from openpyxl import load_workbook
    wb = load_workbook(_io.BytesIO(r.data))
    check('%s: export has one sheet per comparison, anchor labeled' % label,
          wb.sheetnames == ['2024 vs 2026', '2025 vs 2026'], wb.sheetnames)
    ws = wb['2025 vs 2026']
    check('%s: export sheet holds anchor+comparison prices' % label,
          abs(ws.cell(row=2, column=9).value - 120.0) < 0.01 and
          abs(ws.cell(row=2, column=8).value - 110.0) < 0.01,
          [ws.cell(row=2, column=c).value for c in (8, 9)])

    # export must work even when the local data dir does not exist yet
    # (fresh deploy in account mode never creates it) - live-found bug af~12:20
    import app as _appmod
    old_base = _appmod.BASE
    fresh = tempfile.mkdtemp()
    _appmod.BASE = fresh
    try:
        r = admin.get('/api/download')
        check('%s: export works without pre-existing data dir' % label,
              r.status_code == 200 and r.data[:2] == b'PK', r.status_code)
    finally:
        _appmod.BASE = old_base

    # single-year view: listing only, and single-year export works
    payload = admin.put('/api/selection', json={'years': ['p2']},
                        headers=auth_headers(admin)).get_json()
    check('%s: single-year view is a purchase listing' % label,
          payload['view'] == 'single' and payload['latest'] is None and
          len(payload['rows']) == 1 and
          abs(payload['rows'][0]['price'] - 110.0) < 0.01, payload.get('rows'))
    r = admin.get('/api/download')
    wb = load_workbook(_io.BytesIO(r.data))
    check('%s: single-year export works' % label,
          r.status_code == 200 and wb.sheetnames == ['2025'] and
          abs(wb['2025'].cell(row=2, column=7).value - 1100.0) < 0.01, wb.sheetnames)

    # historic manual record maps ONLY onto its own baseline/comparison
    # periods. It is entered while 2025 is the selected anchor, so its stamp
    # records base=2025/cmp=Aug 2026; other periods stay missing.
    admin.put('/api/selection', json={'years': ['p1', 'p2', 'p3'], 'anchor': 'p2'},
              headers=auth_headers(admin))
    admin.post('/api/records', json={'vendor': 'V', 'item': '78000099', 'product': 'MAN',
                                     'unit': 'Pcs', 'qty': 2, 'purchase': 500, 'price1': 200},
               headers=auth_headers(admin))
    payload = admin.get('/api/analysis').get_json()
    man = [r for r in payload['rows'] if r['item'] == '78000099']
    check('%s: manual record appears with its own baseline price' % label,
          len(man) == 1 and abs(man[0]['anchor_price'] - 200.0) < 0.01 and
          abs(man[0]['years']['p3']['impact'] - 100.0) < 0.01, man)
    payload = admin.put('/api/selection', json={'years': ['p1', 'p2'], 'anchor': 'p1'},
                        headers=auth_headers(admin)).get_json()
    man = [r for r in payload['rows'] if r['item'] == '78000099']
    check('%s: manual record not invented into unselected years' % label,
          man == [] and
          any(r.get('item') == '78000099' for r in payload['records']), man)

    # workbook item unchanged by manual mapping
    wid = [r for r in payload['rows'] if r['item'] == '78000001']
    check('%s: workbook item still anchors on selected year' % label,
          len(wid) == 1 and abs(wid[0]['anchor_price'] - 100.0) < 0.01 and
          abs(wid[0]['years']['p2']['impact'] - 100.0) < 0.01, wid)

    # generic periods (2020/2022/2024) + an UNSTAMPED legacy record: the
    # record stays visible but must NOT be mapped into any year
    import io as _io2
    from openpyxl import Workbook as _WB
    wb = _WB(); ws = wb.active; ws.title = 'Input'
    for _ in range(5):
        ws.append([None] * 11)
    hdr = [None] * 11
    hdr[2] = 'Period 1: 01-01-2020 to 31-12-2020'
    hdr[5] = 'Period 2: 01-01-2022 to 31-12-2022'
    hdr[8] = 'Period 3 : 01-01-2024 to 31-12-2024'
    ws.append(hdr)
    ws.append(['Vendor account : 00000001', 'Name : GENERIC CO'] + [None] * 9)
    ws.append(['Item number', 'Product name', 'Quantity', 'Unit', 'Purchase',
               'Quantity', 'Unit', 'Purchase', 'Quantity', 'Unit', 'Purchase'])
    ws.append(['78000001', 'GADGET', 10, 'Pcs', 500, 10, 'Pcs', 600, 10, 'Pcs', 700])
    ws.append(['Total'] + [None] * 10)
    buf = _io2.BytesIO(); wb.save(buf); buf.seek(0)
    r = admin.post('/api/upload', data={'file': (buf, 'generic.xlsx')},
                   content_type='multipart/form-data', headers=auth_headers(admin))
    check('%s: generic 3-period upload works' % label, r.status_code == 200, r.get_json())
    import db as _store
    me2 = [u for u in admin.get('/api/admin/users').get_json()['users'] if u['username'] == 'admin'][0]
    _store.add_record(me2['id'], {'vendor': 'OLD', 'account': '9', 'item': '78000077',
                                  'product': 'OLD MANUAL', 'unit': 'Pcs', 'qty': 1,
                                  'purchase': 100, 'price1': 90})  # no prov: pre-provenance era
    payload = admin.put('/api/selection', json={'years': ['p1', 'p2', 'p3'], 'anchor': 'p1'},
                        headers=auth_headers(admin)).get_json()
    check('%s: unstamped legacy record visible but unmapped' % label,
          any(r.get('item') == '78000077' for r in payload['records']) and
          all(r['item'] != '78000077' for r in payload['rows']) and
          payload['unmappedRecords'] >= 1,
          {'unmapped': payload.get('unmappedRecords'),
           'in_rows': any(r['item'] == '78000077' for r in payload['rows'])})
    check('%s: generic anchor math unaffected by legacy record' % label,
          len(payload['rows']) == 1 and
          abs(payload['rows'][0]['anchor_price'] - 50.0) < 0.01 and
          abs(payload['rows'][0]['years']['p3']['impact'] - 200.0) < 0.01,
          payload.get('rows'))
    # stamped record on a file lacking its periods: also unmapped, no fabrication
    payload2 = admin.get('/api/analysis').get_json()
    check('%s: earlier stamped record not fabricated into generic file' % label,
          all(r['item'] != '78000099' for r in payload2['rows']) and
          payload2['unmappedRecords'] >= 2, payload2.get('unmappedRecords'))



def _make_rich_wb(nvend=3, nitems=5, long_names=False):
    """3 periods, 3 vendors, 14 items so tables/charts have real content."""
    import io, random
    from openpyxl import Workbook
    random.seed(7)
    wb = Workbook(); ws = wb.active; ws.title = 'Input'
    for _ in range(5):
        ws.append([None] * 11)
    hdr = [None] * 11
    hdr[2] = 'Period 1: 01-01-2024 to 31-12-2024'
    hdr[5] = 'Period 2: 01-01-2025 to 31-12-2025'
    hdr[8] = 'Period 3 : 01-08-2026 to 31-08-2026'
    ws.append(hdr)
    n = 78000001
    names = ['ALPHA INDUSTRIAL SUPPLIES PVT LTD', 'BETA FASTENERS', 'GAMMA POLYMERS AND GASKETS']
    if nvend > 3:
        names = ['HI-TECH ENGINEERING AUTOMOTIVE COMPANY %d' % i if i % 2 else 'ANANDMAYEE FORGINGS PRIVATE LIMITED UNIT %d' % i for i in range(nvend)]
    for vi, vname in enumerate(names):
        ws.append(['Vendor account : 0000000%d' % (vi + 1), 'Name : ' + vname] + [None] * 9)
        ws.append(['Item number', 'Product name', 'Quantity', 'Unit', 'Purchase',
                   'Quantity', 'Unit', 'Purchase', 'Quantity', 'Unit', 'Purchase'])
        for k in range(nitems):
            base = random.uniform(40, 900)
            q = [random.randint(5, 400) for _ in range(3)]
            p = [base, base * random.uniform(0.9, 1.25), base * random.uniform(0.85, 1.4)]
            ws.append(['%d' % n, ('PRODUCT %d STAINLESS STEEL FITTING %s' % (n % 100, 'XL' * (k % 3 + 1))) if not long_names else ('CNC TOOLS- SOLID CARBIDE ENDMILL %d MM - (UJDE1400A6AS KCM15) MAKE-KENNAMETAL NON-ASBESTOS AF-159 ARAMID FIBRE SHEET' % (n % 40)),
                       q[0], 'Pcs', round(q[0] * p[0], 2), q[1], 'Pcs', round(q[1] * p[1], 2), q[2], 'Pcs', round(q[2] * p[2], 2)])
            n += 1
        ws.append(['Total'] + [None] * 10)
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    return buf


def export_suite(db_url, label, outdir=None):
    print('--- per-output exports + PDF (%s) ---' % label)
    import io as _io
    from openpyxl import load_workbook
    appmod, admin = make_client(db_url)
    login(admin, 'admin', 'admin123')
    H = auth_headers(admin)
    for path in ('/api/export/top-items.xlsx', '/api/export/top-vendors.xlsx', '/api/export/report.pdf',
                 '/api/export/purchases.xlsx'):
        pass
    r = admin.post('/api/upload', data={'file': (_make_rich_wb(), 'rich.xlsx')},
                   content_type='multipart/form-data', headers=H)
    check('%s: rich upload' % label, r.status_code == 200, r.get_json())
    admin.put('/api/selection', json={'years': ['p1', 'p2', 'p3'], 'anchor': 'p1'}, headers=H)
    pay = admin.get('/api/analysis').get_json()
    check('%s: rich compare view' % label, pay['view'] == 'compare' and pay['cmpYears'] == ['p2', 'p3'])

    r = admin.get('/api/export/top-items.xlsx')
    wb = load_workbook(_io.BytesIO(r.data))
    ws = wb.active
    check('%s: top-items xlsx downloads, 15 rows + header' % label,
          r.status_code == 200 and ws.max_row == 16 and 'Top20_Products' in r.headers.get('Content-Disposition', ''),
          (r.status_code, ws.max_row))
    latest = pay['latest']
    top = sorted(pay['rows'], key=lambda x: -abs(x['years'][latest]['impact'] or 0))[0]
    check('%s: top-items first row matches dashboard ordering and value' % label,
          ws.cell(row=2, column=1).value == top['item'] and
          abs(ws.cell(row=2, column=7).value - top['years'][latest]['impact']) < 0.01,
          (ws.cell(row=2, column=1).value, top['item']))
    check('%s: top-items headers use year labels' % label,
          [c.value for c in ws[1]][4:] == ['2025 impact (Rs)', '2025 %', '2026 impact (Rs)', '2026 %'], [c.value for c in ws[1]])
    r = admin.get('/api/export/top-vendors.xlsx')
    ws = load_workbook(_io.BytesIO(r.data)).active
    check('%s: top-vendors xlsx has 3 vendors with purchases per year' % label,
          r.status_code == 200 and ws.max_row == 4 and ws.cell(row=1, column=2).value == '2024 (anchor) purchases (Rs)',
          [c.value for c in ws[1]])
    r = admin.get('/api/export/report.pdf')
    check('%s: PDF downloads and is a real PDF' % label,
          r.status_code == 200 and r.data[:5] == b'%PDF-' and r.headers['Content-Type'].startswith('application/pdf'), r.status_code)
    pdf_compare = r.data
    check('%s: compare view has no single-view exports' % label,
          admin.get('/api/export/purchases.xlsx').status_code == 400)
    check('%s: unknown export 404' % label, admin.get('/api/export/nope.xlsx').status_code == 404)

    r = admin.get('/api/export/detail.xlsx')
    ws = load_workbook(_io.BytesIO(r.data)).active
    check('%s: detail xlsx has all 15 rows + header, grid columns' % label,
          r.status_code == 200 and ws.max_row == 16 and ws.cell(row=1, column=7).value == '2025 qty', (r.status_code, ws.max_row))
    r = admin.get('/api/export/detail.xlsx?filter=up&q=beta')
    ws = load_workbook(_io.BytesIO(r.data)).active
    exp = [x for x in pay['rows'] if 'beta' in (x['item'] + x['product'] + x['vendor']).lower() and (x['years'][pay['latest']]['impact'] or 0) > 0]
    check('%s: detail xlsx honours the card filter and search' % label, ws.max_row == len(exp) + 1 and len(exp) > 0, (ws.max_row, len(exp)))
    # large + long-name fixture for PDF pagination
    big = _make_rich_wb(nvend=30, nitems=6, long_names=True)
    admin.post('/api/upload', data={'file': (big, 'big.xlsx')}, content_type='multipart/form-data', headers=H)
    admin.put('/api/selection', json={'years': ['p1', 'p2', 'p3'], 'anchor': 'p1'}, headers=H)
    bp = admin.get('/api/analysis').get_json()
    check('%s: big fixture has 180 rows' % label, len(bp['rows']) == 180, len(bp['rows']))
    r = admin.get('/api/export/report.pdf')
    check('%s: big PDF builds' % label, r.status_code == 200 and r.data[:5] == b'%PDF-')
    pdf_big = r.data
    admin.post('/api/upload', data={'file': (_make_rich_wb(), 'rich.xlsx')}, content_type='multipart/form-data', headers=H)
    admin.put('/api/selection', json={'years': ['p1', 'p2', 'p3'], 'anchor': 'p1'}, headers=H)
    admin.put('/api/selection', json={'years': ['p2']}, headers=H)
    r = admin.get('/api/export/purchases.xlsx')
    ws = load_workbook(_io.BytesIO(r.data)).active
    check('%s: single purchases xlsx' % label, r.status_code == 200 and ws.max_row == 16, (r.status_code, ws.max_row))
    r = admin.get('/api/export/vendor-totals.xlsx')
    ws = load_workbook(_io.BytesIO(r.data)).active
    check('%s: single vendor totals xlsx' % label, r.status_code == 200 and ws.max_row == 4)
    check('%s: single view rejects compare-only export' % label,
          admin.get('/api/export/top-items.xlsx').status_code == 400)
    r = admin.get('/api/export/report.pdf')
    check('%s: single-view PDF' % label, r.status_code == 200 and r.data[:5] == b'%PDF-')
    pdf_single = r.data

    # isolation: another user has no data -> exports refuse, never leak admin's
    admin.post('/api/admin/users', json={'username': 'ex_member', 'password': 'secret12', 'role': 'member'}, headers=H)
    appmod2, member = make_client(db_url)
    check('%s: member login' % label, login(member, 'ex_member', 'secret12').status_code == 200)
    check('%s: member with no data gets 400 on PDF and xlsx' % label,
          member.get('/api/export/report.pdf').status_code == 400 and
          member.get('/api/export/top-items.xlsx').status_code == 400)
    anon = appmod2.app.test_client()
    check('%s: exports need login' % label,
          anon.get('/api/export/report.pdf').status_code == 401 and anon.get('/api/export/top-items.xlsx').status_code == 401)
    if outdir:
        open(outdir + '/report_compare.pdf', 'wb').write(pdf_compare)
        open(outdir + '/report_single.pdf', 'wb').write(pdf_single)
        open(outdir + '/report_big.pdf', 'wb').write(pdf_big)


def label_suite():
    import transform
    check('label: full-year range labels as bare year',
          transform.period_label('01-01-2025 to 31-12-2025') == '2025')
    check('label: partial range also labels as bare year (user choice)',
          transform.period_label('01-08-2026 to 31-08-2026') == '2026')
    check('label: cross-year range labels as end year',
          transform.period_label('01-04-2025 to 31-03-2026') == '2026')
    check('label: full year is not partial',
          transform.period_is_partial('01-01-2025 to 31-12-2025') is False)
    check('label: one-month range is partial',
          transform.period_is_partial('01-08-2026 to 31-08-2026') is True)
    check('label: cross-year range is partial',
          transform.period_is_partial('01-04-2025 to 31-03-2026') is True)
    aoa = [[None] * 10 for _ in range(5)]
    hdr = [None] * 11
    hdr[2] = 'Period 1: 01-08-2026 to 31-08-2026'
    hdr[5] = 'Period 2: 01-09-2026 to 30-09-2026'
    aoa.append(hdr)
    aoa.append(['Vendor account : 00000001', 'Name : T'] + [None] * 9)
    periods = transform.detect_periods(aoa)
    check('label: same-year periods stay separate with month labels, never merged',
          [p['label'] for p in periods] == ['Aug 2026', 'Sep 2026'] and
          [p['id'] for p in periods] == ['p1', 'p2'] and
          all(p['partial'] for p in periods), periods)
    aoa2 = [[None] * 10 for _ in range(5)]
    hdr2 = [None] * 11
    hdr2[2] = 'Period 1: 01-01-2025 to 31-12-2025'
    hdr2[5] = 'Period 2 : 01-08-2026 to 31-08-2026'
    aoa2.append(hdr2)
    aoa2.append(['Vendor account : 00000001', 'Name : T'] + [None] * 9)
    periods2 = transform.detect_periods(aoa2)
    check('label: real workbook shape gives plain distinct years',
          [p['label'] for p in periods2] == ['2025', '2026'] and
          [p['partial'] for p in periods2] == [False, True], periods2)


def main():
    label_suite()
    legacy_suite()
    tmp = tempfile.mkdtemp()
    account_suite_a('sqlite:///%s/test.db' % tmp, 'sqlite')
    account_suite_b('sqlite:///%s/test.db' % tmp, 'sqlite')
    redesign_suite('sqlite:///%s/test.db' % tmp, 'sqlite')
    export_suite('sqlite:///%s/export.db' % tmp, 'sqlite', os.environ.get('EXPORT_OUT'))
    print()
    print('PASSED: %d  FAILED: %d' % (len(PASSED), len(FAILED)))
    if FAILED:
        print('FAILURES:'); [print(' -', f) for f in FAILED]
        sys.exit(1)


if __name__ == '__main__':
    main()
