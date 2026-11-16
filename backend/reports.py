"""Per-output Excel exports and the clean full-results PDF.

Everything here is built from the same analysis payload the dashboard shows
(app.analysis_payload), so a download always matches the selected periods
and anchor on screen. The PDF is drawn directly with reportlab - it is not
a browser print, so no site chrome, buttons or backgrounds can leak in.
"""
import datetime as _dt

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


# ---------------------------------------------------------------- helpers

def _plabels(p):
    return {q['id']: q['label'] for q in p.get('periods', [])}


def inr(v, dec=2):
    """Indian digit grouping (12,34,567.89)."""
    if v is None:
        return '-'
    neg = v < 0
    s = '%.*f' % (dec, abs(v))
    whole, _, frac = s.partition('.')
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ','.join(parts + [tail])
    out = whole + ('.' + frac if frac else '')
    return ('-' if neg else '') + out


def inr_short(v):
    if v is None:
        return '-'
    a = abs(v)
    if a >= 1e7:
        return 'Rs %.2f Cr' % (v / 1e7)
    if a >= 1e5:
        return 'Rs %.2f L' % (v / 1e5)
    return 'Rs ' + inr(v, 0)


def pct(v):
    return '-' if v is None else ('%+.1f%%' % (v * 100))


def signed(v, dec=0):
    if v is None:
        return '-'
    return ('+' if v > 0 else '') + inr(v, dec)


def _abs_impact(y):
    return abs(y['impact']) if y and y.get('impact') is not None else -1


# ------------------------------------------------------ table data (shared)

def top_items(p, limit=20):
    """Rows for the Top 20 products table, same ordering as the dashboard."""
    latest, years = p.get('latest'), p.get('cmpYears') or []
    rows = sorted(p.get('rows') or [], key=lambda r: _abs_impact(r['years'].get(latest)), reverse=True)[:limit]
    return rows, years


def top_vendors(p, limit=20):
    latest, years = p.get('latest'), p.get('cmpYears') or []
    agg = p.get('vendors') or {}
    names = {}
    for pid in years:
        for name, v in (agg.get(pid) or {}).items():
            names.setdefault(name, {})[pid] = v
    ordered = sorted(names, key=lambda n: _abs_impact(names[n].get(latest)), reverse=True)[:limit]
    return [(n, names[n]) for n in ordered], years


def _cell_flag(y):
    if not y or not (y.get('qty') or 0) > 0:
        return None, '-'
    if y.get('flag') == 'unit_changed':
        return 'flag', 'unit changed'
    if y.get('impact') is None:
        return 'flag', 'no anchor price'
    return 'ok', None


def chart_groups(p, kind, limit=10):
    """[(name, sub, [value per comparison period or None])] as the charts draw."""
    years = p.get('cmpYears') or []
    rows = p.get('rows') or []

    def mx(vals):
        return max([abs(v) for v in vals if v is not None] or [0])
    if kind == 'items':
        g = []
        for r in rows:
            vals = [(r['years'].get(pid) or {}).get('impact') for pid in years]
            if mx(vals) > 0:
                g.append((r['product'] or r['item'], r['vendor'], vals))
    else:
        agg = {}
        for r in rows:
            e = agg.setdefault(r['vendor'], [0.0] * len(years)), agg.setdefault('_seen_' + r['vendor'], [False] * len(years))
            for i, pid in enumerate(years):
                y = r['years'].get(pid)
                if y and y.get('impact') is not None:
                    e[0][i] += y['impact']
                    e[1][i] = True
        g = []
        for name in [k for k in agg if not k.startswith('_seen_')]:
            vals = [agg[name][i] if agg['_seen_' + name][i] else None for i in range(len(years))]
            if mx(vals) > 0:
                g.append((name, '', vals))
    g.sort(key=lambda t: mx(t[2]), reverse=True)
    return g[:limit]


# ---------------------------------------------------------------- Excel

def _new_sheet(title):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    return wb, ws


def _finish(wb, ws, path, widths, ncols, nrows, money=(), pctcols=(), wrap=()):
    from openpyxl.styles import Alignment
    from transform import MONEY_FMT, PCT_FMT, _style_header
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    _style_header(ws, ncols)
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = 'A1:%s%d' % (ws.cell(row=1, column=ncols).column_letter, max(1, nrows + 1))
    for r in range(2, nrows + 2):
        for c in money:
            ws.cell(row=r, column=c).number_format = MONEY_FMT
        for c in pctcols:
            ws.cell(row=r, column=c).number_format = PCT_FMT
        for c in wrap:
            ws.cell(row=r, column=c).alignment = Alignment(wrap_text=True, vertical='top')
    wb.save(path)


def build_top_items_xlsx(p, path):
    pl = _plabels(p)
    rows, years = top_items(p)
    anchor = pl.get(p['selection']['anchor'], 'anchor')
    wb, ws = _new_sheet('Top 20 products')
    head = ['Item', 'Product', 'Vendor', '%s price (Rs)' % anchor]
    money, pcts = [4], []
    for pid in years:
        head += ['%s impact (Rs)' % pl[pid], '%s %%' % pl[pid]]
        money.append(len(head) - 1)
        pcts.append(len(head))
    ws.append(head)
    for r in rows:
        line = [r['item'], r['product'], r['vendor'], r['anchor_price']]
        for pid in years:
            y = r['years'].get(pid)
            kind, txt = _cell_flag(y)
            if kind == 'ok':
                line += [y['impact'], y['pct']]
            else:
                line += [txt, txt]
        ws.append(line)
    _finish(wb, ws, path, [12, 44, 38, 16] + [18, 12] * len(years), len(head), len(rows),
            money=money, pctcols=pcts, wrap=(2,))


def build_top_vendors_xlsx(p, path):
    pl = _plabels(p)
    vlist, years = top_vendors(p)
    sel = p['selection']['years']
    anchor_id = p['selection']['anchor']
    wb, ws = _new_sheet('Top 20 vendors')
    head = ['Vendor']
    money, pcts = [], []
    for pid in sel:
        head.append('%s%s purchases (Rs)' % (pl[pid], ' (anchor)' if pid == anchor_id else ''))
        money.append(len(head))
    for pid in years:
        head += ['%s impact (Rs)' % pl[pid], '%s %%' % pl[pid], '%s coverage' % pl[pid]]
        money.append(len(head) - 2)
        pcts += [len(head) - 1, len(head)]
    ws.append(head)
    vsp = p.get('vendorSpend') or {}
    for name, per in vlist:
        line = [name]
        for pid in sel:
            line.append((vsp.get(pid) or {}).get(name))
        for pid in years:
            v = per.get(pid)
            line += [v.get('impact'), v.get('pct'), v.get('coverage')] if v else [None, None, None]
        ws.append(line)
    _finish(wb, ws, path, [38] + [20] * len(sel) + [18, 12, 12] * len(years), len(head), len(vlist),
            money=money, pctcols=pcts)


def detail_rows(p, flt='all', q=''):
    """Rows the Item detail card shows for a filter chip + search text
    (same rules as the on-screen grid)."""
    latest = p.get('latest')
    q = (q or '').strip().lower()
    out = []
    for r in p.get('rows') or []:
        ly = r['years'].get(latest)
        imp = ly.get('impact') if ly else None
        if flt == 'up' and not (ly and imp is not None and imp > 0):
            continue
        if flt == 'down' and not (ly and imp is not None and imp < 0):
            continue
        if flt == 'flagged' and not (ly and ly.get('flag')):
            continue
        if q and q not in ('%s %s %s' % (r['item'], r['product'], r['vendor'])).lower():
            continue
        out.append(r)
    return out


def _note(y):
    if y.get('flag') == 'unit_changed':
        return 'Unit changed'
    if y.get('flag') or y.get('impact') is None:
        return 'No anchor price'
    return 'Price up' if y['impact'] > 0 else ('Price down' if y['impact'] < 0 else 'No change')


def build_detail_xlsx(p, path, flt='all', q=''):
    pl = _plabels(p)
    years = p.get('cmpYears') or []
    anchor = pl.get(p['selection']['anchor'], 'anchor')
    rows = detail_rows(p, flt, q)
    wb, ws = _new_sheet('Item detail')
    head = ['Vendor Account', 'Vendor Name', 'Item number', 'Product name', '%s price (Rs)' % anchor, 'Unit']
    money, pcts, qty = [5], [], []
    for pid in years:
        head += ['%s qty' % pl[pid], '%s price (Rs)' % pl[pid], 'Impact (Rs)', '%', 'Note']
        n = len(head)
        qty.append(n - 4)
        money += [n - 3, n - 2]
        pcts.append(n - 1)
    ws.append(head)
    for r in rows:
        line = [r['account'], r['vendor'], r['item'], r['product'], r['anchor_price'], r['anchor_unit'] or '']
        for pid in years:
            y = r['years'].get(pid)
            if not y or not (y.get('qty') or 0) > 0:
                line += [None, None, None, None, '']
            else:
                line += [y['qty'], y['price'], y.get('impact'), y.get('pct'), _note(y)]
        ws.append(line)
    from transform import QTY_FMT
    _finish(wb, ws, path, [14, 38, 14, 48, 16, 8] + [12, 16, 16, 10, 16] * len(years), len(head), len(rows),
            money=money, pctcols=pcts, wrap=(4,))
    for rr in range(2, len(rows) + 2):
        for c in qty:
            ws.cell(row=rr, column=c).number_format = QTY_FMT
    wb.save(path)


def build_single_purchases_xlsx(p, path):
    pl = _plabels(p)
    label = pl.get(p['selection']['years'][0], 'Purchases')
    wb, ws = _new_sheet('%s purchases' % label)
    ws.append(['Vendor Account', 'Vendor Name', 'Item number', 'Product name', 'Quantity', 'Unit',
               'Purchase (Rs)', 'Unit price (Rs)'])
    rows = p.get('rows') or []
    for r in rows:
        ws.append([r['account'], r['vendor'], r['item'], r['product'], r['qty'], r['unit'],
                   r['purchase'], r['price']])
    _finish(wb, ws, path, [14, 38, 14, 48, 10, 8, 16, 14], 8, len(rows), money=(7, 8), wrap=(4,))


def build_single_vendors_xlsx(p, path):
    pl = _plabels(p)
    label = pl.get(p['selection']['years'][0], 'Purchases')
    wb, ws = _new_sheet('%s vendor totals' % label)
    ws.append(['Vendor', 'Items', 'Spend (Rs)'])
    tot = {}
    for r in p.get('rows') or []:
        t = tot.setdefault(r['vendor'], [0, 0.0])
        t[0] += 1
        t[1] += r['purchase']
    names = sorted(tot, key=lambda n: tot[n][1], reverse=True)
    for n in names:
        ws.append([n, tot[n][0], tot[n][1]])
    _finish(wb, ws, path, [40, 10, 18], 3, len(names), money=(3,))


# ------------------------------------------------------------------ PDF

YEAR_COLORS = ['#1d4ed8', '#7c3aed', '#0d9488', '#d97706', '#db2777']


def _bar_chart(groups, years_labels, width, height=210):
    from reportlab.graphics.shapes import Drawing, Line, Rect, String
    from reportlab.lib import colors
    d = Drawing(width, height)
    if not groups:
        d.add(String(0, height / 2, 'Nothing to chart yet.', fontName='Helvetica', fontSize=9, fillColor=colors.HexColor('#64748b')))
        return d
    padT, padB, padL, padR = 14, 46, 62, 6
    # plotted value d = -impact: savings rise above the zero line, extra cost drops below it
    lo = min([0] + [-v for g in groups for v in g[2] if v is not None])
    hi = max([0] + [-v for g in groups for v in g[2] if v is not None])
    if hi <= 0:
        hi = 1
    span = (hi - lo) or 1
    plot_h = height - padT - padB
    y0 = padB + (-lo / span) * plot_h  # reportlab origin is bottom-left

    def Y(v):
        return y0 + (v / span) * plot_h
    grid = colors.HexColor('#e2e8f0')
    tvs = [t for t in sorted({hi, hi / 2, 0, lo / 2, lo}) if t == 0 or abs(t) >= 0.07 * span]
    for tv in tvs:
        d.add(Line(padL, Y(tv), width - padR, Y(tv), strokeColor=grid, strokeWidth=0.5))
        d.add(String(padL - 4, Y(tv) - 3, inr_short(abs(tv)).replace('Rs ', ''), fontName='Helvetica', fontSize=6.5,
                     textAnchor='end', fillColor=colors.HexColor('#64748b')))
    d.add(Line(padL, y0, width - padR, y0, strokeColor=colors.HexColor('#94a3b8'), strokeWidth=0.8))
    n = len(years_labels)
    slot = (width - padL - padR) / len(groups)
    bw = min(16, (slot - 8) / max(n, 1))
    bad, good = colors.HexColor('#b91c1c'), colors.HexColor('#15803d')
    for gi, (name, sub, vals) in enumerate(groups):
        gx = padL + gi * slot + slot / 2
        for yi, v in enumerate(vals):
            if v is None:
                continue
            x = gx - n * bw / 2 + yi * bw
            dv = -v
            top, bot = (Y(dv), y0) if dv >= 0 else (y0, Y(dv))
            h = max(top - bot, 0.8)
            yc = colors.HexColor(YEAR_COLORS[yi % len(YEAR_COLORS)])
            d.add(Rect(x, bot, bw - 1.5, h, fillColor=bad if v > 0 else good if v < 0 else colors.HexColor('#94a3b8'),
                       strokeColor=yc, strokeWidth=0.8))
            cap = min(3, h)
            d.add(Rect(x, (bot + h - cap) if dv >= 0 else bot, bw - 1.5, cap, fillColor=yc, strokeColor=None))
        maxc = max(10, min(22, int(slot / 4.4)))
        words, lines = str(name).split(), ['']
        for w in words:
            if len((lines[-1] + ' ' + w).strip()) > maxc and len(lines) < 2:
                lines.append(w)
            else:
                lines[-1] = (lines[-1] + ' ' + w).strip()
        if len(lines) > 1 and len(lines[1]) > maxc:
            lines[1] = lines[1][:maxc - 3] + '...'
        if len(lines[0]) > maxc:
            lines[0] = lines[0][:maxc - 3] + '...'
        for li, t in enumerate(lines[:2]):
            d.add(String(gx, padB - 12 - li * 8, t, fontName='Helvetica', fontSize=6, textAnchor='middle',
                         fillColor=colors.HexColor('#334155')))
        if sub:
            s = sub if len(sub) <= 17 else sub[:16] + '...'
            d.add(String(gx, padB - 12 - 2 * 8 - 1, s, fontName='Helvetica', fontSize=5.5, textAnchor='middle',
                         fillColor=colors.HexColor('#94a3b8')))
    return d


def build_pdf(p, path):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)
    from xml.sax.saxutils import escape as esc

    pl = _plabels(p)
    sel = p['selection']
    view = p.get('view')
    page = landscape(A4)
    margin = 12 * mm
    avail = page[0] - 2 * margin
    ss = getSampleStyleSheet()
    ink = colors.HexColor('#0f172a')
    muted = colors.HexColor('#64748b')
    H1 = ParagraphStyle('h1', parent=ss['Title'], fontName='Helvetica-Bold', fontSize=18, alignment=0, textColor=ink, spaceAfter=2)
    H2 = ParagraphStyle('h2', parent=ss['Heading2'], fontName='Helvetica-Bold', fontSize=11.5, textColor=ink, spaceBefore=10, spaceAfter=5, keepWithNext=1)
    BODY = ParagraphStyle('b', parent=ss['BodyText'], fontName='Helvetica', fontSize=8.5, leading=11.5, textColor=ink)
    SMALL = ParagraphStyle('s', parent=BODY, fontSize=7.5, leading=10, textColor=muted)
    CELL = ParagraphStyle('c', parent=BODY, fontSize=7, leading=8.6)

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 7)
        canvas.setFillColor(muted)
        canvas.drawString(margin, 7 * mm, 'Purchase Price Analysis')
        canvas.drawRightString(page[0] - margin, 7 * mm, 'Page %d' % doc.page)
        canvas.restoreState()

    def tbl(data, widths, right_cols=(), header_rows=1, colorize=None, font=7):
        t = Table(data, colWidths=widths, repeatRows=header_rows)
        st = [('FONT', (0, 0), (-1, -1), 'Helvetica', font),
              ('FONT', (0, 0), (-1, header_rows - 1), 'Helvetica-Bold', font),
              ('BACKGROUND', (0, 0), (-1, header_rows - 1), colors.HexColor('#1F4E78')),
              ('TEXTCOLOR', (0, 0), (-1, header_rows - 1), colors.white),
              ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
              ('LINEBELOW', (0, header_rows), (-1, -1), 0.3, colors.HexColor('#e2e8f0')),
              ('ROWBACKGROUNDS', (0, header_rows), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
              ('TOPPADDING', (0, 0), (-1, -1), 2.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
              ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3)]
        for c in right_cols:
            st.append(('ALIGN', (c, 0), (c, -1), 'RIGHT'))
        if colorize:
            st += colorize
        t.setStyle(TableStyle(st))
        return t

    def P(text, style=CELL):
        return Paragraph(esc(str(text)), style)

    def color_cells(data, cols, start=1):
        out = []
        for ri in range(start, len(data)):
            for c in cols:
                txt = str(data[ri][c])
                if txt.startswith('+') and txt not in ('+0', '+0.0%'):
                    out.append(('TEXTCOLOR', (c, ri), (c, ri), colors.HexColor('#b91c1c')))
                elif txt.startswith('-') and len(txt) > 1:
                    out.append(('TEXTCOLOR', (c, ri), (c, ri), colors.HexColor('#15803d')))
        return out

    def kpi_table(items):
        cells = [[P(lab, ParagraphStyle('kl', parent=SMALL, fontName='Helvetica-Bold')) for lab, _, _ in items],
                 [Paragraph('<b>%s</b>' % esc(val), ParagraphStyle('kv', parent=BODY, fontSize=13, leading=16)) for _, val, _ in items],
                 [P(note, SMALL) for _, _, note in items]]
        w = avail / len(items)
        t = Table(cells, colWidths=[w] * len(items))
        t.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 0.4, colors.HexColor('#cbd5e1')),
                               ('INNERGRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#cbd5e1')),
                               ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
                               ('VALIGN', (0, 0), (-1, -1), 'TOP')]))
        return t

    story = []
    story.append(Paragraph('Purchase Price Analysis', H1))
    if view == 'compare':
        sub = 'Comparing %s against %s (anchor)' % (', '.join(pl[x] for x in p['cmpYears']), pl[sel['anchor']])
    else:
        sub = '%s purchases - no comparison selected' % pl[sel['years'][0]]
    story.append(Paragraph(esc(sub), BODY))
    notes = ['%s covers %s only' % (q['label'], q['range']) for q in p.get('periods', [])
             if q.get('partial') and q.get('range') and q['id'] in sel['years']]
    meta = []
    if p.get('source'):
        meta.append('Source: %s' % p['source'])
    meta += notes
    meta.append('Values in INR. Generated %s.' % _dt.datetime.now().strftime('%d-%m-%Y'))
    story.append(Paragraph(esc(' | '.join(meta)), SMALL))
    story.append(Spacer(1, 6))

    sby = p.get('spendByYear') or {}
    if view == 'compare':
        pur = []
        order = sorted(sel['years'], key=lambda x: 0 if x == sel['anchor'] else 1)
        for pid in order:
            per = [q for q in p['periods'] if q['id'] == pid][0]
            pur.append(('%s%s purchases' % (pl[pid], ' (anchor)' if pid == sel['anchor'] else ''),
                        inr_short(sby.get(pid, 0)), (per['range'] + ' only') if per.get('partial') and per.get('range') else ''))
        story.append(kpi_table(pur))
        story.append(Spacer(1, 5))
        latest = p['latest']
        h = p.get('headline') or {}
        rows = p.get('rows') or []
        llab, alab = pl[latest], pl[sel['anchor']]
        up = down = flat = flagged = 0
        spend_l = 0.0
        for r in rows:
            y = r['years'].get(latest)
            if not y or not (y.get('qty') or 0) > 0:
                continue
            spend_l += y['purchase']
            if y.get('flag'):
                flagged += 1
            elif (y.get('impact') or 0) > 0:
                up += 1
            elif (y.get('impact') or 0) < 0:
                down += 1
            else:
                flat += 1
        cov = ('covers %d%% of %s spend (items with an anchor price)' % (round(h['coverage'] * 100), llab)
               if h.get('coverage') is not None else 'no comparable spend in %s' % llab)
        imp = h.get('impact')
        story.append(kpi_table([
            ('%s spend' % llab, inr_short(spend_l), '%d items bought across the selected periods' % len(rows)),
            ('Price impact in %s vs %s' % (llab, alab), signed_short(imp),
             'extra cost at %s quantities' % llab if (imp or 0) > 0 else ('savings at %s quantities' % llab if (imp or 0) < 0 else 'no net movement')),
            ('Price change, %s vs %s' % (llab, alab), pct(h.get('pct')), cov),
            ('Items in %s' % llab, '%d up / %d down' % (up, down),
             '%d unchanged, %d flagged (no anchor price or unit changed)' % (flat, flagged)),
        ]))
        # per-period summary when 3+ periods
        if len(p['cmpYears']) > 1:
            story.append(Spacer(1, 4))
            data = [['Comparison vs %s' % alab, 'Impact (Rs)', 'Price change', 'Coverage']]
            for pid in p['cmpYears']:
                a = (p.get('perYear') or {}).get(pid) or {}
                data.append([pl[pid], signed(a.get('impact')), pct(a.get('pct')),
                             '-' if a.get('coverage') is None else '%d%%' % round(a['coverage'] * 100)])
            story.append(tbl(data, [avail * 0.34, avail * 0.22, avail * 0.22, avail * 0.22], right_cols=(1, 2, 3),
                             colorize=color_cells(data, (1, 2)), font=8))

        years = p['cmpYears']
        ylabels = [pl[x] for x in years]
        for title, kind in (('Item price impact vs anchor', 'items'), ('Vendor price impact vs anchor', 'vendors')):
            leg = ('Green bar above the line = savings vs anchor prices; red below = extra cost. Border/cap colour = period: ' +
                   ', '.join('%s (%s)' % (l, ['blue', 'purple', 'teal', 'amber', 'pink'][i % 5]) for i, l in enumerate(ylabels)) + '.')
            story.append(KeepTogether([Paragraph(title, H2),
                                       _bar_chart(chart_groups(p, kind), ylabels, avail),
                                       Paragraph(esc(leg), SMALL)]))

        # top 20 items
        trows, _ = top_items(p)
        head = ['Item', 'Product', 'Vendor', '%s price' % alab]
        for pid in years:
            head += ['%s impact (Rs)' % pl[pid], '%s %%' % pl[pid]]
        data = [head]
        for r in trows:
            line = [r['item'], P(r['product']), P(r['vendor']), inr(r['anchor_price'])]
            for pid in years:
                kind, txt = _cell_flag(r['years'].get(pid))
                if kind == 'ok':
                    y = r['years'][pid]
                    line += [signed(y['impact']), pct(y['pct'])]
                else:
                    line += [txt, txt]
            data.append(line)
        fixed = [avail * 0.07, avail * 0.27, avail * 0.2, avail * 0.09]
        rest = (avail - sum(fixed)) / (2 * len(years))
        cc = [i for i in range(4, len(head))]
        story.append(Paragraph('Top 20 products by price impact', H2))
        story.append(tbl(data, fixed + [rest] * (2 * len(years)), right_cols=[3] + cc, colorize=color_cells(data, cc)))

        # top 20 vendors
        vl, _ = top_vendors(p)
        vsp = p.get('vendorSpend') or {}
        head = ['Vendor'] + ['%s%s purchases (Rs)' % (pl[x], ' (anchor)' if x == sel['anchor'] else '') for x in sel['years']]
        for pid in years:
            head += ['%s impact (Rs)' % pl[pid], '%s %%' % pl[pid]]
        data = [head]
        for name, per in vl:
            line = [P(name)]
            for pid in sel['years']:
                s = (vsp.get(pid) or {}).get(name)
                line.append('-' if s is None else inr(s, 0))
            for pid in years:
                v = per.get(pid)
                if not v:
                    line += ['-', '-']
                else:
                    pc = pct(v.get('pct'))
                    if v.get('pct') is not None and v.get('coverage') is not None:
                        pc += ' (%d%% cov)' % round(v['coverage'] * 100)
                    line += [signed(v.get('impact')) if v.get('impact') is not None else '-', pc]
            data.append(line)
        n = len(head) - 1
        fv = avail * 0.24
        story.append(Paragraph('Top 20 vendors by price impact', H2))
        story.append(tbl(data, [fv] + [(avail - fv) / n] * n, right_cols=range(1, len(head)),
                         colorize=color_cells(data, range(1 + len(sel['years']), len(head)))))

        # detail
        story.append(Paragraph('Item detail', H2))
        head = ['Vendor', 'Item', 'Product', '%s price' % alab, 'Unit']
        for pid in years:
            head += ['%s qty' % pl[pid], '%s price' % pl[pid], 'Impact (Rs)', '%', 'Note']
        data = [head]
        for r in rows:
            line = [P(r['vendor']), r['item'], P(r['product']), inr(r['anchor_price']), r['anchor_unit'] or '']
            for pid in years:
                y = r['years'].get(pid)
                if not y or not (y.get('qty') or 0) > 0:
                    line += ['-'] * 4 + ['']
                    continue
                note = ('Unit changed' if y.get('flag') == 'unit_changed' else 'No anchor price' if y.get('flag') else
                        'Price up' if y['impact'] > 0 else 'Price down' if y['impact'] < 0 else 'No change')
                line += [inr(y['qty'], 2 if y['qty'] % 1 else 0), inr(y['price']),
                         '-' if y['impact'] is None else signed(y['impact']), pct(y['pct']), note]
            data.append(line)
        fixed = [avail * 0.12, avail * 0.06, avail * 0.16, avail * 0.06, avail * 0.03]
        per = (avail - sum(fixed)) / (5 * len(years))
        widths = fixed + [per * 0.8, per * 1.0, per * 1.1, per * 0.9, per * 1.2] * len(years)
        cc = [i for i in range(5, len(head)) if (i - 5) % 5 in (2, 3)]
        story.append(tbl(data, widths, right_cols=[3] + [i for i in range(5, len(head)) if (i - 5) % 5 != 4],
                         colorize=color_cells(data, cc), font=6.2))
    else:
        rows = p.get('rows') or []
        label = pl[sel['years'][0]]
        vend = {}
        for r in rows:
            t = vend.setdefault(r['vendor'], [0, 0.0])
            t[0] += 1
            t[1] += r['purchase']
        story.append(kpi_table([('%s spend' % label, inr_short(sum(r['purchase'] for r in rows)),
                                 '%d items from %d vendors' % (len(rows), len(vend))),
                                ('Comparison', 'None', 'Select 2 or more periods and an anchor to compare prices')]))
        story.append(Paragraph('%s purchases' % label, H2))
        data = [['Vendor Account', 'Vendor Name', 'Item number', 'Product name', 'Quantity', 'Unit', 'Purchase (Rs)', 'Unit price (Rs)']]
        for r in rows:
            data.append([r['account'], P(r['vendor']), r['item'], P(r['product']),
                         inr(r['qty'], 2 if r['qty'] % 1 else 0), r['unit'], inr(r['purchase']), inr(r['price'])])
        w = avail
        story.append(tbl(data, [w * .09, w * .22, w * .09, w * .27, w * .08, w * .05, w * .1, w * .1], right_cols=(4, 6, 7)))
        story.append(Paragraph('Vendor totals', H2))
        data = [['Vendor', 'Items', 'Spend (Rs)']]
        for n in sorted(vend, key=lambda k: vend[k][1], reverse=True):
            data.append([P(n), str(vend[n][0]), inr(vend[n][1])])
        story.append(tbl(data, [w * .5, w * .15, w * .2], right_cols=(1, 2)))

    story.append(Spacer(1, 8))
    story.append(Paragraph(esc(
        'How the numbers are calculated: unit price = purchase value / quantity in that period. '
        'Impact = (comparison price - anchor price) x comparison quantity; positive = extra cost, negative = savings. '
        'Items with no anchor price, or whose unit changed, are flagged and excluded from impact and percentages. '
        'Nothing is merged across periods and no months are invented.'), SMALL))

    doc = SimpleDocTemplate(path, pagesize=page, leftMargin=margin, rightMargin=margin,
                            topMargin=margin, bottomMargin=14 * mm,
                            title='Purchase Price Analysis', author='Purchase Price Analysis')
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def signed_short(v):
    if v is None:
        return '-'
    return ('+' if v > 0 else '') + inr_short(v)
