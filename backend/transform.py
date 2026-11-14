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


def build_xlsx(rows, path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = 'output'
    for row in output_aoa(rows):
        ws.append(row)
    widths = [14, 42, 12, 52, 10, 7, 12, 15, 12, 11, 12, 11, 19]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
    wb.save(path)
