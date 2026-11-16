"""R&S vendor price analysis - server-side transformation engine.

Turns the messy "Vendor/Item statistics" Input sheet into the clean
comparison table of the reference output tab. This is the single source
of truth for parsing, validation and calculations in the hosted app.
"""
import re

# Layout per vendor block in the Input sheet:
#   "Vendor account : 00000001" | "Name : VENDOR NAME"
#   header row (Item number | Product name | Qty | Unit | Purchase | Qty | ... | Unit | Purchase)
#   item rows ... then a "Total" row
# Columns: A item, B product, C qty2025, D unit2025, E purchase2025,
#          F qtyAug, I unitAug, J purchaseAug
def parse_input_aoa(aoa):
    items = []
    acct = None
    name = None
    for row in aoa:
        row = list(row) + [None] * (10 - len(row))
        a, b = row[0], row[1]
        if isinstance(a, str) and a.startswith('Vendor account'):
            acct = a.split(':')[1].strip()
            name = str(b).split(':', 1)[1].strip() if b is not None and ':' in str(b) else ''
            continue
        if a in (None, '', 'Item number', 'Total'):
            continue
        if b is None or str(b).strip() == '':
            continue  # label/title rows such as "Vendor/Item statistics"
        items.append({
            'account': acct,
            'vendor': name,
            'item': str(a).strip(),
            'product': '' if b is None else str(b),
            'q1': _num(row[2]), 'u1': _str(row[3]), 'p1': _num(row[4]),
            'q2': _num(row[5]), 'u2': _str(row[8]), 'p2': _num(row[9]),
        })
    return items


def _num(v):
    return float(v) if isinstance(v, (int, float)) else 0.0


def _str(v):
    return '' if v is None else str(v)


# Rules verified cell-by-cell against the reference output tab:
#  - keep only items actually bought in Aug 2026 (quantity > 0)
#  - service lines with non-numeric item codes (ZC...) are excluded
#  - priceAug = purchaseAug / qtyAug ; price2025 = purchase2025 / qty2025
#  - difference = price2025 - priceAug  (negative means the price went UP)
#  - profitLoss = difference * qtyAug   (negative means extra cost)
#  - percentage = difference / price2025
#  - remarks: Loss = price up, Profit = price down, No change,
#             "No 2025 comparison" when the item was not bought in 2025
def compute_rows(items):
    rows = []
    for it in items:
        if not (it['q2'] > 0):
            continue
        if not re.match(r'^\d+$', it['item']):
            continue
        price2 = it['p2'] / it['q2']
        price1 = (it['p1'] / it['q1']) if it['q1'] else None
        rows.append(_row(it['account'], it['vendor'], it['item'], it['product'],
                         it['q2'], it['u2'], it['p2'], price2, price1))
    return rows


def _row(account, vendor, item, product, qty, unit, purchase, price2, price1):
    if price1 is not None and price1 > 0:
        diff = price1 - price2
        pl = diff * qty
        pct = diff / price1
        rem = 'Loss' if diff < 0 else ('Profit' if diff > 0 else 'No change')
    else:
        price1 = None
        diff = pl = pct = None
        rem = 'No 2025 comparison'
    return {
        'account': account, 'vendor': vendor, 'item': item, 'product': product,
        'qty': qty, 'unit': unit, 'purchase': purchase,
        'price2': price2, 'price1': price1, 'diff': diff, 'pl': pl,
        'pct': pct, 'remarks': rem,
    }


# Manually entered record: validate the raw inputs, return (row, error).
def validate_record(rec):
    vendor = str(rec.get('vendor', '')).strip()
    account = str(rec.get('account', '')).strip()
    item = str(rec.get('item', '')).strip()
    product = str(rec.get('product', '')).strip()
    unit = str(rec.get('unit', '')).strip()
    try:
        qty = float(rec.get('qty'))
    except (TypeError, ValueError):
        qty = 0
    try:
        purchase = float(rec.get('purchase'))
    except (TypeError, ValueError):
        purchase = -1
    raw1 = rec.get('price1')
    try:
        price1 = float(raw1) if raw1 not in (None, '') else None
    except (TypeError, ValueError):
        price1 = None
    if not vendor or not item or not product or not unit:
        return None, 'Vendor, item number, product name and unit are required.'
    if not re.match(r'^\d+$', item):
        return None, 'Item number must be numeric, matching the reference output.'
    if not (qty > 0) or not (purchase >= 0):
        return None, 'August quantity must be above zero and purchase value zero or more.'
    row = _row(account, vendor, item, product, qty, unit, purchase, purchase / qty, price1)
    row['_added'] = True
    return row, None


def compute_stats(rows):
    s = {
        'totalSpend': 0.0, 'itemCount': len(rows), 'vendors': {},
        'comparableCount': 0, 'newCount': 0, 'newSpend': 0.0,
        'upCount': 0, 'flatCount': 0, 'downCount': 0,
        'extraCost': 0.0, 'comparableSpend': 0.0, 'baselineSpend': 0.0,
    }
    for r in rows:
        s['totalSpend'] += r['purchase']
        v = s['vendors'].setdefault(r['vendor'],
                                    {'account': r['account'], 'spend': 0.0, 'items': 0,
                                     'upItems': 0, 'extra': 0.0})
        v['spend'] += r['purchase']
        v['items'] += 1
        if r['remarks'] == 'No 2025 comparison':
            s['newCount'] += 1
            s['newSpend'] += r['purchase']
        else:
            s['comparableCount'] += 1
            s['comparableSpend'] += r['purchase']
            s['baselineSpend'] += r['purchase'] + r['pl']
            if r['remarks'] == 'Loss':
                s['upCount'] += 1
                s['extraCost'] += -r['pl']
                v['upItems'] += 1
                v['extra'] += -r['pl']
            elif r['remarks'] == 'Profit':
                s['downCount'] += 1
            else:
                s['flatCount'] += 1
    return s


def vendor_summary(items, rows):
    """One entry per vendor block in the input, plus any manual-record vendor.

    Active vendors (items bought in Aug 2026) carry spend/items/upItems/extra.
    Vendors with no Aug 2026 purchases keep zeros and their 2025 figures, so the
    summary shows all vendors and explicitly marks the inactive ones.
    """
    summ = {}
    for it in items:
        v = summ.setdefault(it['vendor'], {'account': it['account'] or '', 'spend': 0.0,
                                           'items': 0, 'upItems': 0, 'extra': 0.0,
                                           'spend2025': 0.0, 'items2025': 0})
        if not v['account']:
            v['account'] = it['account'] or ''
        v['spend2025'] += it['p1']
        if it['q1'] > 0:
            v['items2025'] += 1
    for r in rows:
        v = summ.setdefault(r['vendor'], {'account': r['account'], 'spend': 0.0,
                                          'items': 0, 'upItems': 0, 'extra': 0.0,
                                          'spend2025': 0.0, 'items2025': 0})
        v['spend'] += r['purchase']
        v['items'] += 1
        if r['remarks'] == 'Loss':
            v['upItems'] += 1
            v['extra'] += -r['pl']
    return summ


OUTPUT_HEADERS = ['Vendor Account', 'Vendor Name', 'Item number', 'Product name',
                  'Quantity', 'Unit', 'Purchase', 'Price in Aug 2026', 'Price in 2025',
                  'Difference', 'Profit/Loss', 'Percentage', 'Remarks']


def output_aoa(rows):
    aoa = [OUTPUT_HEADERS]
    for r in rows:
        aoa.append([r['account'], r['vendor'], r['item'], r['product'], r['qty'],
                    r['unit'], r['purchase'], r['price2'], r['price1'],
                    r['diff'], r['pl'], r['pct'], r['remarks']])
    return aoa


def _style_header(ws, ncols, row=1):
    from openpyxl.styles import Alignment, Font, PatternFill
    fill = PatternFill('solid', fgColor='1F4E78')
    font = Font(bold=True, color='FFFFFF')
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    ws.row_dimensions[row].height = 30


MONEY_FMT = '#,##0.00_);[Red](#,##0.00)'
QTY_FMT = '#,##0.##'
PCT_FMT = '0.0%'
REMARK_COLORS = {'Loss': 'C00000', 'Profit': '008000', 'No change': '808080',
                 'No 2025 comparison': '808080'}


def multi_to_flat_rows(rows, cmp_pid, anchor_label, cmp_label):
    """Convert compute_multi rows for one comparison period into the legacy
    flat-row shape output_aoa/_fill_flat_sheet expect."""
    out = []
    for r in rows:
        y = r['years'].get(cmp_pid) or {}
        if not (y.get('qty') or 0) > 0:
            continue  # not purchased in this period: invisible per spec
        flag = y.get('flag')
        if r.get('anchor_price') is None or flag == 'no_anchor':
            remarks = 'No %s price' % anchor_label
        elif flag == 'unit_changed':
            remarks = 'Unit changed'
        elif y.get('impact') is None:
            remarks = 'No %s price' % anchor_label
        elif y['impact'] > 0:
            remarks = 'Loss'
        elif y['impact'] < 0:
            remarks = 'Profit'
        else:
            remarks = 'No change'
        out.append({
            'account': r['account'], 'vendor': r['vendor'], 'item': r['item'],
            'product': r['product'],
            'qty': y.get('qty') or 0, 'unit': y.get('unit') or r['anchor_unit'],
            'purchase': y.get('purchase') or 0,
            'price1': r['anchor_price'] or 0, 'price2': y.get('price'),
            'diff': y.get('impact') or 0, 'pl': None, 'pct': y.get('pct'),
            'remarks': remarks, '_flag': flag,
        })
    return out


def single_view_rows(items, periods, pid):
    """Purchase listing for one period with no comparison: every item bought
    in that period with qty/unit/purchase/unit price."""
    idx = {p['id']: i for i, p in enumerate(periods)}
    i = idx.get(pid)
    out = []
    if i is None:
        return out
    for it in items:
        if not _re.match(r'^\d+$', it.get('item') or ''):
            continue
        pdata = it.get('pdata') or []
        d = pdata[i] if i < len(pdata) else {'qty': 0, 'unit': '', 'purchase': 0}
        if d.get('_carrier') or not (d.get('qty') or 0) > 0:
            continue
        out.append({'account': it['account'], 'vendor': it['vendor'],
                    'item': it['item'], 'product': it['product'],
                    'qty': d['qty'], 'unit': d.get('unit') or '',
                    'purchase': d['purchase'],
                    'price': d['purchase'] / d['qty']})
    return out


def _fill_flat_sheet(wb, title, flat):
    """One comparison sheet (legacy 13-column layout) inside a workbook."""
    ws = wb.create_sheet(title[:31])
    for row in output_aoa(flat):
        ws.append(row)
    widths = [14, 42, 12, 52, 10, 7, 12, 15, 12, 11, 12, 11, 19]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
    _style_header(ws, len(OUTPUT_HEADERS))
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = 'A1:%s%d' % (chr(64 + len(OUTPUT_HEADERS)), max(1, len(flat) + 1))
    from openpyxl.styles import Alignment, Font
    for i, r in enumerate(flat, start=2):
        ws.cell(row=i, column=5).number_format = QTY_FMT
        for col in (7, 8, 9, 10, 11):
            ws.cell(row=i, column=col).number_format = MONEY_FMT
        ws.cell(row=i, column=12).number_format = PCT_FMT
        ws.cell(row=i, column=4).alignment = Alignment(wrap_text=True, vertical='top')
        rem = ws.cell(row=i, column=13)
        color = REMARK_COLORS.get(r['remarks'])
        if color:
            rem.font = Font(color=color, bold=r['remarks'] in ('Loss', 'Profit'))
    return ws


def build_multi_xlsx(rows, path, cmp_years, anchor_label, plabels):
    """Export EVERY selected comparison year, one labeled sheet each, so a
    multi-year selection never collapses to a single partial comparison.
    cmp_years: ordered comparison period ids (anchor excluded)."""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for pid in cmp_years:
        label = plabels.get(pid, pid)
        flat = multi_to_flat_rows(rows, pid, anchor_label, label)
        _fill_flat_sheet(wb, '%s vs %s' % (label, anchor_label), flat)
    wb.save(path)


def build_single_xlsx(srows, path, label):
    """Single-period view export: the period's purchase listing, no comparison
    columns (no anchor chosen, nothing compared)."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = label[:31]
    headers = ['Vendor Account', 'Vendor Name', 'Item', 'Product',
               'Qty', 'Unit', 'Purchase', 'Unit price']
    ws.append(headers)
    for r in srows:
        ws.append([r['account'], r['vendor'], r['item'], r['product'],
                   r['qty'], r['unit'], r['purchase'], r['price']])
    for i, w in enumerate([14, 42, 12, 52, 10, 7, 15, 12], 1):
        ws.column_dimensions[chr(64 + i)].width = w
    _style_header(ws, len(headers))
    ws.freeze_panes = 'A2'
    for i in range(2, len(srows) + 2):
        ws.cell(row=i, column=5).number_format = QTY_FMT
        for col in (7, 8):
            ws.cell(row=i, column=col).number_format = MONEY_FMT
    wb.save(path)


def build_xlsx(rows, path, summary=None, period1='2025', period2='Aug 2026'):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    wb = Workbook()
    ws = wb.active
    ws.title = 'output'
    for row in output_aoa(rows):
        ws.append(row)
    widths = [14, 42, 12, 52, 10, 7, 12, 15, 12, 11, 12, 11, 19]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
    _style_header(ws, len(OUTPUT_HEADERS))
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = 'A1:%s%d' % (chr(64 + len(OUTPUT_HEADERS)), max(1, len(rows) + 1))
    for i, r in enumerate(rows, start=2):
        ws.cell(row=i, column=5).number_format = QTY_FMT
        for col in (7, 8, 9, 10, 11):
            ws.cell(row=i, column=col).number_format = MONEY_FMT
        ws.cell(row=i, column=12).number_format = PCT_FMT
        ws.cell(row=i, column=4).alignment = Alignment(wrap_text=True, vertical='top')
        rem = ws.cell(row=i, column=13)
        color = REMARK_COLORS.get(r['remarks'])
        if color:
            rem.font = Font(color=color, bold=r['remarks'] in ('Loss', 'Profit'))
    if summary is not None:
        ws2 = wb.create_sheet('Summary')
        ws2.append(['Vendor Account', 'Vendor Name', 'Items bought ' + period2,
                    'Spend ' + period2, 'Items up vs ' + period1,
                    'Extra cost vs ' + period1, 'Spend ' + period1, 'Note'])
        ordered = sorted(summary.items(),
                         key=lambda kv: (kv[1]['items'] == 0, -kv[1]['spend'], kv[0]))
        for name, v in ordered:
            note = '' if v['items'] else 'No ' + period2 + ' purchases'
            ws2.append([v['account'], name, v['items'] or None, v['spend'] or None,
                        v['upItems'] or None, v['extra'] or None,
                        v['spend2025'] or None, note])
        for i, w in enumerate([14, 42, 16, 15, 15, 16, 15, 22], 1):
            ws2.column_dimensions[chr(64 + i)].width = w
        _style_header(ws2, 8)
        ws2.freeze_panes = 'A2'
        ws2.auto_filter.ref = 'A1:H%d' % (len(ordered) + 1)
        for i in range(2, len(ordered) + 2):
            for col in (4, 6, 7):
                ws2.cell(row=i, column=col).number_format = MONEY_FMT
            ws2.cell(row=i, column=2).alignment = Alignment(wrap_text=True, vertical='top')
            if ws2.cell(row=i, column=8).value:
                ws2.cell(row=i, column=8).font = Font(color='808080', italic=True)
    wb.save(path)


# ==================== multi-period engine (Purchase Price Analysis) ====================
# The workbook holds N periods as "Period N: <date range>" labels above the
# vendor blocks, each with its own Quantity/Unit/Purchase column group. The
# user selects how many periods to compare, which ones, and an anchor period;
# every other selected period is compared against the anchor.
import re as _re

_PERIOD_RE = _re.compile(r'Period\s*(\d+)\s*:\s*(.+)', _re.IGNORECASE)


_MONTHS = ['', 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug',
          'Sep', 'Oct', 'Nov', 'Dec']


def period_label(rng):
    """Year-only label from a date range: the year of the end date ('2026').
    The user asked for plain year labels; when two periods land in the same
    year, dedupe_period_labels widens just those labels so they stay safely
    distinguished - never merged."""
    m = _re.findall(r'(\d{2})-(\d{2})-(\d{4})', rng or '')
    if m:
        return m[-1][2]
    return rng.strip() or 'Period'


def _month_year_label(rng):
    """'Aug 2026' style label, used only to disambiguate same-year periods."""
    m = _re.findall(r'(\d{2})-(\d{2})-(\d{4})', rng or '')
    if len(m) >= 2:
        (d1, m1, y1), (d2, m2, y2) = m[0], m[-1]
        if y1 == y2 and m1 == m2:
            return '%s %s' % (_MONTHS[int(m2)], y2)
        return '%s %s - %s %s' % (_MONTHS[int(m1)], y1, _MONTHS[int(m2)], y2)
    return rng.strip() or 'Period'


def period_is_partial(rng):
    """True when the range covers less than its full calendar year, so the UI
    can note the exact dates instead of implying a full year."""
    m = _re.findall(r'(\d{2})-(\d{2})-(\d{4})', rng or '')
    if len(m) >= 2:
        (d1, m1, y1), (d2, m2, y2) = m[0], m[-1]
        return not (y1 == y2 and (d1, m1, d2, m2) == ('01', '01', '31', '12'))
    return bool((rng or '').strip())


def dedupe_period_labels(periods):
    """Keep year labels unique: when two periods share a year, widen only the
    colliding labels to month-year ('Aug 2026'), then to the full range if
    still identical. Periods are never merged or aggregated across."""
    labels = [p['label'] for p in periods]
    for p in periods:
        if labels.count(p['label']) > 1 and p.get('range'):
            p['label'] = _month_year_label(p['range'])
    labels = [p['label'] for p in periods]
    for p in periods:
        if labels.count(p['label']) > 1 and p.get('range'):
            p['label'] = p['range']
    return periods


def detect_periods(aoa):
    """Find the 'Period N: <date range>' labels above the first vendor block."""
    periods = []
    for row in aoa:
        if not row:
            continue
        first = row[0]
        if isinstance(first, str) and first.startswith('Vendor account'):
            break
        for ci, cell in enumerate(row):
            if not isinstance(cell, str):
                continue
            m = _PERIOD_RE.search(cell)
            if m:
                rng = m.group(2).strip()
                periods.append({'id': 'p%s' % m.group(1), 'n': int(m.group(1)),
                                'label': period_label(rng),
                                'range': rng, 'partial': period_is_partial(rng),
                                'col': ci})
    periods.sort(key=lambda p: p['col'])
    return dedupe_period_labels(periods)


def detect_column_groups(aoa):
    """Quantity/Unit/Purchase column groups from a vendor block header row."""
    for row in aoa:
        if not row or row[0] != 'Item number':
            continue
        qty_cols, unit_cols, pur_cols = [], [], []
        for ci, cell in enumerate(row):
            if not isinstance(cell, str):
                continue
            t = cell.strip().lower()
            if t in ('quantity', 'qty'):
                qty_cols.append(ci)
            elif t == 'unit':
                unit_cols.append(ci)
            elif t == 'purchase':
                pur_cols.append(ci)
        groups = []
        for i in range(min(len(qty_cols), len(pur_cols))):
            unit = unit_cols[i] if i < len(unit_cols) else None
            groups.append((qty_cols[i], unit, pur_cols[i]))
        return groups
    return []


def parse_workbook(aoa):
    """Parse the whole Input sheet into (periods, items); each item carries one
    pdata entry ({'qty','unit','purchase'}) per detected period."""
    periods = detect_periods(aoa)
    groups = detect_column_groups(aoa)
    if not groups:
        groups = [(2, 3, 4), (5, 8, 9)]  # legacy reference layout fallback
    if not periods:
        periods = [{'id': 'p1', 'n': 1, 'label': '2025',
                    'range': '01-01-2025 to 31-12-2025', 'partial': False, 'col': 2},
                   {'id': 'p2', 'n': 2, 'label': '2026',
                    'range': '01-08-2026 to 31-08-2026', 'partial': True, 'col': 5}][:len(groups)]
    n = min(len(periods), len(groups))
    if len(groups) > len(periods):
        for i in range(len(periods), len(groups)):
            periods.append({'id': 'p%d' % (i + 1), 'n': i + 1,
                            'label': 'Period %d' % (i + 1), 'range': '',
                            'partial': False, 'col': groups[i][0]})
        n = len(groups)
    periods = periods[:n]
    groups = groups[:n]

    items = []
    acct = None
    name = None
    for row in aoa:
        row = list(row) + [None] * max(0, (2 + 3 * n) - len(row))
        a, b = row[0], row[1]
        if isinstance(a, str) and a.startswith('Vendor account'):
            acct = a.split(':')[1].strip()
            name = str(b).split(':', 1)[1].strip() if b is not None and ':' in str(b) else ''
            continue
        if a in (None, '', 'Item number', 'Total'):
            continue
        if b is None or str(b).strip() == '':
            continue
        pdata = []
        for qc, uc, pc in groups:
            pdata.append({'qty': _num(row[qc]),
                          'unit': _str(row[uc]) if uc is not None else '',
                          'purchase': _num(row[pc])})
        items.append({'account': acct, 'vendor': name, 'item': str(a).strip(),
                      'product': '' if b is None else str(b), 'pdata': pdata})
    return periods, items


def flat_to_pdata(ds):
    """Normalize an old flat dataset ({q1,u1,p1,q2,u2,p2} items + period1/2)
    into (periods, pdata items) so legacy restores keep working."""
    if not ds:
        return [], []
    items = ds.get('items') or []
    if items and 'pdata' in items[0]:
        return ds.get('periods') or [], items
    p1 = ds.get('period1') or '2025'
    p2 = ds.get('period2') or 'Aug 2026'
    periods = [{'id': 'p1', 'n': 1, 'label': p1, 'range': '', 'partial': False, 'col': 2},
               {'id': 'p2', 'n': 2, 'label': p2, 'range': '', 'partial': False, 'col': 5}]
    out = []
    for it in items:
        out.append({'account': it.get('account'), 'vendor': it.get('vendor'),
                    'item': it.get('item'), 'product': it.get('product'),
                    'pdata': [{'qty': _num(it.get('q1')), 'unit': _str(it.get('u1')),
                               'purchase': _num(it.get('p1'))},
                              {'qty': _num(it.get('q2')), 'unit': _str(it.get('u2')),
                               'purchase': _num(it.get('p2'))}]})
    return periods, out


def compute_multi(items, periods, selected, anchor):
    """Multi-period comparison against the chosen anchor.

    selected: ordered list of period ids the user picked (anchor included).
    anchor: the anchor period id.
    Returns (rows, meta). One row per item bought in at least one selected
    non-anchor period. Per selected non-anchor period y:
      price_y = purchase_y / qty_y (only when bought that period)
      impact_y = (price_y - price_anchor) * qty_y   [+ = extra cost, - = savings]
      pct_y    = (price_y - price_anchor) / price_anchor  (price-change %)
    Items with no anchor price get no impact/% (undefined, flagged), items
    whose unit changed between anchor and y are excluded from impact/%
    ('unit changed'), sub-paisa noise reads as unchanged.
    """
    idx = {p['id']: i for i, p in enumerate(periods)}
    ai = idx.get(anchor)
    cmp_ids = [pid for pid in selected if pid != anchor and pid in idx]
    rows = []
    for it in items:
        pdata = it.get('pdata') or []
        if not _re.match(r'^\d+$', it.get('item') or ''):
            continue  # service lines (ZC...) out, matching the reference output
        if ai is None or ai >= len(pdata):
            continue
        adata = pdata[ai]
        aprice = (adata['purchase'] / adata['qty']) if adata['qty'] > 0 else None
        aunit = (adata['unit'] or '').strip().lower()
        years = {}
        bought_any = False
        for pid in cmp_ids:
            d = pdata[idx[pid]] if idx[pid] < len(pdata) else {'qty': 0, 'unit': '', 'purchase': 0}
            if d.get('_carrier'):
                d = {'qty': 0, 'unit': d.get('unit', ''), 'purchase': 0}  # price carrier, not a purchase
            qty = d['qty']
            if qty > 0:
                bought_any = True
            price = (d['purchase'] / qty) if qty > 0 else None
            impact = pct = None
            flag = None
            if qty > 0:
                if aprice is None or aprice <= 0:
                    flag = 'no_anchor'  # % undefined: no usable anchor price
                elif aunit and (d['unit'] or '').strip().lower() and (d['unit'] or '').strip().lower() != aunit:
                    flag = 'unit_changed'
                else:
                    diff = price - aprice
                    if abs(diff) < 0.005:
                        diff = 0.0
                    impact = diff * qty
                    pct = (diff / aprice) if aprice > 0 else None
            years[pid] = {'qty': qty, 'unit': d['unit'], 'purchase': d['purchase'],
                          'price': price, 'impact': impact, 'pct': pct, 'flag': flag}
        if not bought_any:
            continue
        rows.append({'account': it['account'], 'vendor': it['vendor'],
                     'item': it['item'], 'product': it['product'],
                     'anchor_price': aprice, 'anchor_unit': adata['unit'],
                     'years': years})
    meta = {'anchor_price_missing': sum(1 for r in rows if r['anchor_price'] is None or (r['anchor_price'] or 0) <= 0)}
    return rows, meta


def aggregate(rows, pid):
    """Aggregate for one comparison period: total impact and the
    baseline-cost-weighted percentage over items WITH a usable anchor price
    and unchanged unit, plus baseline coverage of that period's spend."""
    num = den = 0.0
    spend_in = spend_all = 0.0
    for r in rows:
        y = r['years'].get(pid)
        if not y or y['qty'] <= 0:
            continue
        spend_all += y['purchase']
        if y['impact'] is None:
            continue
        spend_in += y['purchase']
        num += y['impact']
        den += r['anchor_price'] * y['qty']
    pct = (num / den) if den > 0 else None
    coverage = (spend_in / spend_all) if spend_all > 0 else None
    return {'impact': num, 'pct': pct, 'coverage': coverage,
            'items': sum(1 for r in rows if r['years'].get(pid, {}).get('impact') is not None)}


def vendor_aggregate(rows, pid):
    """Same aggregate per vendor, for the vendor chart and top-20 table."""
    out = {}
    for r in rows:
        y = r['years'].get(pid)
        if not y or y['qty'] <= 0:
            continue
        v = out.setdefault(r['vendor'], {'impact': 0.0, 'den': 0.0,
                                         'spend_in': 0.0, 'spend_all': 0.0})
        v['spend_all'] += y['purchase']
        if y['impact'] is not None:
            v['impact'] += y['impact']
            v['den'] += r['anchor_price'] * y['qty']
            v['spend_in'] += y['purchase']
    res = {}
    for name, v in out.items():
        res[name] = {'impact': v['impact'],
                     'pct': (v['impact'] / v['den']) if v['den'] > 0 else None,
                     'coverage': (v['spend_in'] / v['spend_all']) if v['spend_all'] > 0 else None,
                     'spend': v['spend_all']}
    return res


def period_end_key(p):
    """Sort key: end date of the period range (dd-mm-yyyy), for 'latest'."""
    m = _re.findall(r'(\d{2})-(\d{2})-(\d{4})', p.get('range') or '')
    if m:
        d, mo, y = m[-1]
        return (int(y), int(mo), int(d))
    return (0, 0, 0)
