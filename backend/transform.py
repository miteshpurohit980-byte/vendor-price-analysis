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
