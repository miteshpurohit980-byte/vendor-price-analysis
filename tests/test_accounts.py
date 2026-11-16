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


def main():
    legacy_suite()
    tmp = tempfile.mkdtemp()
    account_suite_a('sqlite:///%s/test.db' % tmp, 'sqlite')
    account_suite_b('sqlite:///%s/test.db' % tmp, 'sqlite')
    print()
    print('PASSED: %d  FAILED: %d' % (len(PASSED), len(FAILED)))
    if FAILED:
        print('FAILURES:'); [print(' -', f) for f in FAILED]
        sys.exit(1)


if __name__ == '__main__':
    main()
