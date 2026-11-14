# Vendor Price Analysis

Fullstack web app that turns the "Vendor/Item statistics" workbook into a
purchase-price comparison (August 2026 vs FY 2025): server-verified login,
upload of the Excel workbook or manual record entry, live dashboard,
sortable item grid and an Excel export of the reference output columns.

The backend owns the real work - session login, input validation, Excel
parsing, every calculation, and the export file. The frontend only renders
what the API returns, so the whole flow can be explained and trusted.

## Run locally

```
pip install -r backend/requirements.txt
APP_USER=admin APP_PASS=admin123 SECRET_KEY=change-me python backend/app.py
# -> http://localhost:5000  (sign in, then upload the workbook or add records)
```

The app starts empty by design. Upload the workbook through the UI (it is
parsed and stored server-side as backend/data/items.json), or seed it ahead
of time with:

```
python scripts/embed_data.py path/to/workbook.xlsx backend/data/items.json
```

backend/data/items.json and backend/data/records.json are runtime data and
are git-ignored. Never commit the workbook or generated data - it is
company data. Uploading a workbook through the UI replaces the loaded
dataset; manually added records are kept and merged into the output.

## Security scope (local demo)

Defaults are for local demonstration only: APP_USER=admin, APP_PASS=admin123,
a dev SECRET_KEY, Flask's development server, and a JSON file store. The
server does verify the login session-side, but before any real hosting set
strong credentials and SECRET_KEY, run a production WSGI server behind
HTTPS, and add rate limiting. Do not expose the app publicly with the
defaults.

## Layout

```
frontend/
  index.html     screens: login, empty start, dashboard, grid, add-record form
  app.css        styles
  app.js         presentation only - calls the API, renders rows/stats
backend/
  app.py         Flask API: /api/login, /api/analysis, /api/upload,
                 /api/records, /api/download, session auth
  transform.py   parsing + validation + all calculations + xlsx export
                 (verified cell-by-cell against the reference output tab)
  requirements.txt
scripts/
  embed_data.py  workbook.xlsx -> backend/data/items.json (optional seeding)
```

## API

- `POST /api/login` {username, password} - session cookie
- `GET  /api/analysis` - {source, period1, period2, rows, stats, records}
- `POST /api/upload` - multipart xlsx; parsed and stored server-side
- `POST /api/records` - one manual record; validated + computed server-side
- `DELETE /api/records/<i>` / `DELETE /api/records`
- `GET  /api/download` - the output workbook as .xlsx

## Calculation rules (verified against the reference output tab)

- Keep only items actually bought in Aug 2026 (quantity > 0).
- Service lines with non-numeric item codes (ZC...) are excluded.
- Price = purchase value / quantity, per period.
- Difference = 2025 price - Aug 2026 price (negative = price went UP).
- Profit/Loss (the reference sheet's column name) = Difference x Aug quantity.
  It is a price-difference calculation, not realized profit or loss.
- Percentage = Difference / 2025 price.
- Remarks: Loss = price up, Profit = price down, No change,
  "No 2025 comparison" = item has no 2025 purchase record in this data.

## Deploying (example: Render free tier)

The demo can be hosted as a single web service:

- Build command: `pip install -r backend/requirements.txt`
- Start command: `gunicorn --chdir backend app:app --bind 0.0.0.0:$PORT`
- Environment variables: `SECRET_KEY` (strong random value), `APP_USER`,
  `APP_PASS` (strong password - do NOT use the defaults online), and
  `COOKIE_SECURE=1` (HTTPS only).
- Free-tier note: the service sleeps when idle and local files do not
  survive restarts, so uploaded data/manual records can be lost - upload
  the workbook again after a restart. This is a demo, not production
  hosting.
