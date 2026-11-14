"""Embed a "Vendor/Item statistics" workbook into the frontend dataset.

Reads the Input sheet of the Excel workbook and writes the parsed item
records as JSON (for the backend) or as data.js (for the static frontend).

The recruiter's real workbook must never be committed to git. Generate
data.js / items.json on your own machine or server only.

Usage:
    python scripts/embed_data.py workbook.xlsx frontend/data.js       # static build
    python scripts/embed_data.py workbook.xlsx backend/data/items.json # backend build
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'backend'))

from openpyxl import load_workbook

from transform import parse_input_aoa

PERIOD1 = '2025'       # baseline year column header in the reference workbook
PERIOD2 = 'Aug 2026'   # comparison period


def main(xlsx_path, out_path):
    wb = load_workbook(xlsx_path, data_only=True)
    sheet = wb['Input'] if 'Input' in wb.sheetnames else wb[wb.sheetnames[0]]
    aoa = [list(r) for r in sheet.iter_rows(values_only=True)]
    items = parse_input_aoa(aoa)
    payload = {
        'source': os.path.basename(xlsx_path),
        'period1': PERIOD1,
        'period2': PERIOD2,
        'items': [[it['account'], it['vendor'], it['item'], it['product'],
                   it['q1'], it['u1'], it['p1'], it['q2'], it['u2'], it['p2']]
                  for it in items],
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    if out_path.endswith('.js'):
        with open(out_path, 'w') as f:
            f.write('window.WORKBOOK_DATA = ' + json.dumps(payload) + ';\n')
    else:
        with open(out_path, 'w') as f:
            json.dump(payload, f)
    print('wrote %s (%d item rows from %s)' % (out_path, len(items), payload['source']))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
