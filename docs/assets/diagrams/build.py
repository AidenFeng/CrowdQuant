"""Generate CrowdQuant documentation diagrams as deterministic SVG.

    python docs/assets/diagrams/build.py            # write SVGs next to this file
    python docs/assets/diagrams/build.py --check    # exit 1 if committed SVGs are stale

Standard library only. Design tokens, icons and layout rules follow
docs/visual_design.md. Each diagram is written in three variants:
<name>.svg (adapts to prefers-color-scheme), <name>.light.svg and <name>.dark.svg.
Icons are original 24x24 outline drawings in the Lucide style (2 px stroke,
round caps and joins); they are not copied from any icon set.
"""
from pathlib import Path
from xml.sax.saxutils import escape
import argparse
import sys

HERE = Path(__file__).resolve().parent
AS_OF = '2026-12-07'

# ----------------------------------------------------------------- tokens
FONT = "Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
THEMES = {
    'light': {
        'bg': '#FAFAFA', 'lane': '#F4F4F5', 'lane-border': '#E4E4E7', 'card': '#FFFFFF', 'border': '#E4E4E7',
        'text': '#18181B', 'muted': '#71717A', 'subtle': '#A1A1AA', 'tile': '#F4F4F5', 'icon': '#3F3F46',
        'line': '#A1A1AA', 'implemented': '#2F855A', 'proposed': '#B7791F', 'disabled': '#B4534F',
        'chip': '#F4F4F5', 'card-muted': '#FCFCFC',
    },
    'dark': {
        'bg': '#0C0C0E', 'lane': '#131316', 'lane-border': '#26262B', 'card': '#18181B', 'border': '#2E2E34',
        'text': '#F4F4F5', 'muted': '#A1A1AA', 'subtle': '#71717A', 'tile': '#232328', 'icon': '#D4D4D8',
        'line': '#5B5B63', 'implemented': '#5FBF8A', 'proposed': '#D9A441', 'disabled': '#E07B76',
        'chip': '#232328', 'card-muted': '#141417',
    },
}
STATUS_LABEL = {'implemented': 'Implemented', 'proposed': 'Proposed', 'disabled': 'Disabled by policy'}

# ------------------------------------------------------------------ icons
# 24x24 grid, stroke only. Keep shapes simple and optically centered.
ICONS = {
    'flask': '<path d="M9 3h6"/><path d="M10 3v6.5L4.8 18.2A1.8 1.8 0 0 0 6.4 21h11.2a1.8 1.8 0 0 0 1.6-2.8L14 9.5V3"/><path d="M7.5 15h9"/>',
    'notebook': '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 3v18"/><path d="M12.5 8h3"/><path d="M12.5 12h3"/>',
    'receipt': '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6"/><path d="M9 12h6"/><path d="M9 16h3"/>',
    'radio': '<circle cx="12" cy="12" r="2"/><path d="M8.2 8.2a5.4 5.4 0 0 0 0 7.6"/><path d="M15.8 8.2a5.4 5.4 0 0 1 0 7.6"/><path d="M5.3 5.3a9.5 9.5 0 0 0 0 13.4"/><path d="M18.7 5.3a9.5 9.5 0 0 1 0 13.4"/>',
    'cloud': '<path d="M7 18h10.5a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.4 9.1 4.5 4.5 0 0 0 7 18z"/>',
    'plug': '<path d="M9 2v5"/><path d="M15 2v5"/><path d="M6 7h12v3a6 6 0 0 1-12 0z"/><path d="M12 16v6"/>',
    'upload': '<path d="M12 15V4"/><path d="M7.5 8.5 12 4l4.5 4.5"/><path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>',
    'lock': '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7.5a4 4 0 0 1 8 0V11"/>',
    'layers': '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>',
    'database': '<ellipse cx="12" cy="5.5" rx="7.5" ry="2.5"/><path d="M4.5 5.5v13c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5v-13"/><path d="M4.5 12c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'coins': '<ellipse cx="9" cy="7" rx="5.5" ry="2.5"/><path d="M3.5 7v4c0 1.4 2.5 2.5 5.5 2.5"/><path d="M3.5 11v4c0 1.4 2.5 2.5 5.5 2.5"/><ellipse cx="15.5" cy="14.5" rx="5" ry="2.3"/><path d="M10.5 14.5v3.5c0 1.3 2.2 2.3 5 2.3s5-1 5-2.3v-3.5"/>',
    'sliders': '<path d="M4 6h9"/><path d="M17 6h3"/><circle cx="15" cy="6" r="2"/><path d="M4 12h3"/><path d="M11 12h9"/><circle cx="9" cy="12" r="2"/><path d="M4 18h11"/><path d="M19 18h1"/><circle cx="17" cy="18" r="2"/>',
    'history': '<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6"/><path d="M3 4v4h4"/><path d="M12 8v4l2.5 2"/>',
    'activity': '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
    'chart': '<path d="M4 4v16h16"/><path d="M8 16v-4"/><path d="M12 16V8"/><path d="M16 16v-6"/>',
    'list': '<path d="M9 6h11"/><path d="M9 12h11"/><path d="M9 18h11"/><circle cx="4.5" cy="6" r="1"/><circle cx="4.5" cy="12" r="1"/><circle cx="4.5" cy="18" r="1"/>',
    'scale': '<path d="M12 4v16"/><path d="M8 20h8"/><path d="M5 7h14"/><path d="m5 7-2.5 6a2.5 2.5 0 0 0 5 0z"/><path d="m19 7-2.5 6a2.5 2.5 0 0 0 5 0z"/>',
    'shield': '<path d="M12 3 5 6v5c0 4.5 3 8 7 10 4-2 7-5.5 7-10V6z"/><path d="m9 12 2 2 4-4"/>',
    'user-check': '<circle cx="9" cy="8" r="3.5"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6"/><path d="m16 11 2 2 4-4"/>',
    'calendar': '<rect x="4" y="5" width="16" height="16" rx="2"/><path d="M4 10h16"/><path d="M8 3v4"/><path d="M16 3v4"/>',
    'ban': '<circle cx="12" cy="12" r="9"/><path d="m5.6 5.6 12.8 12.8"/>',
    'eye': '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    'check': '<path d="M12 3.5 14.5 6h3.5v3.5L20.5 12 18 14.5V18h-3.5L12 20.5 9.5 18H6v-3.5L3.5 12 6 9.5V6h3.5z"/><path d="m9 12 2 2 4-4"/>',
    'archive': '<rect x="3" y="4" width="18" height="5" rx="1.5"/><path d="M5 9v9a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9"/><path d="M10 13h4"/>',
    'award': '<circle cx="12" cy="9" r="5.5"/><path d="m8.5 13.5-1.5 7.5 5-2.5 5 2.5-1.5-7.5"/>',
    'swap': '<path d="M4 8h14"/><path d="m14 4 4 4-4 4"/><path d="M20 16H6"/><path d="m10 12-4 4 4 4"/>',
    'target': '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    'book': '<path d="M3 5.5C3 4.7 3.7 4 4.5 4H10a2 2 0 0 1 2 2v14a2 2 0 0 0-2-2H3z"/><path d="M21 5.5c0-.8-.7-1.5-1.5-1.5H14a2 2 0 0 0-2 2v14a2 2 0 0 1 2-2h7z"/>',
    'file-lock': '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><rect x="9" y="13" width="6" height="5" rx="1"/><path d="M10.5 13v-1.5a1.5 1.5 0 0 1 3 0V13"/>',
    'play': '<path d="M7 4.5v15l12-7.5z"/>',
    'filter': '<path d="M4 5h16l-6 7.5V19l-4 1.5v-8z"/>',
    'cpu': '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9 2.5V6"/><path d="M15 2.5V6"/><path d="M9 18v3.5"/><path d="M15 18v3.5"/><path d="M2.5 9H6"/><path d="M2.5 15H6"/><path d="M18 9h3.5"/><path d="M18 15h3.5"/>',
    'pull': '<circle cx="6" cy="5.5" r="2.5"/><circle cx="6" cy="18.5" r="2.5"/><circle cx="18" cy="18.5" r="2.5"/><path d="M6 8v8"/><path d="M18 16V9.5a3 3 0 0 0-3-3h-4"/><path d="m13.5 4-2.5 2.5 2.5 2.5"/>',
    'pen': '<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
}


def icon(name, x, y, size=20):
    s = size / 24
    return (f'<g transform="translate({x:g} {y:g}) scale({s:g})" fill="none" stroke="var(--icon)" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</g>')


# --------------------------------------------------------------- text fit
def wrap(text, width_px, size):
    """Greedy wrap using an average glyph width; deterministic, no font metrics needed."""
    per_line = max(8, int(width_px / (size * 0.5)))
    lines, cur = [], ''
    for word in text.split():
        cand = f'{cur} {word}'.strip()
        if len(cand) <= per_line:
            cur = cand
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


TITLE_CHAR_PX = 7.6   # measured average for 13.5 px semibold titles in the system font stack
MAX_DESC_LINES = 3


def check_fit(n):
    """Fail the build instead of shipping overflowing text (docs/visual_design.md, quality gate)."""
    room = n['w'] - 72
    if len(n['title']) * TITLE_CHAR_PX > room:
        raise ValueError(f'Title too long for card {n["id"]!r}: {n["title"]!r}')
    if len(wrap(n.get('desc', ''), n['w'] - 28, 12)) > MAX_DESC_LINES:
        raise ValueError(f'Description longer than {MAX_DESC_LINES} lines in card {n["id"]!r}')


def text(x, y, s, size=13, weight=400, fill='text', anchor='start', spacing=None):
    ls = f' letter-spacing="{spacing}"' if spacing else ''
    return (f'<text x="{x:g}" y="{y:g}" font-size="{size}" font-weight="{weight}" fill="var(--{fill})" '
            f'text-anchor="{anchor}"{ls}>{escape(s)}</text>')


# ------------------------------------------------------------- primitives
def card(n):
    """n: dict(x, y, w, h, icon, title, desc, status, chip?)."""
    check_fit(n)
    x, y, w, h, status = n['x'], n['y'], n['w'], n['h'], n.get('status', 'implemented')
    dashed = ' stroke-dasharray="5 4"' if status != 'implemented' else ''
    fill = 'card' if status == 'implemented' else 'card-muted'
    out = [f'<g data-id="{n["id"]}">',
           f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="var(--{fill})" stroke="var(--border)"'
           f' stroke-width="1"{dashed}/>',
           f'<rect x="{x + 14}" y="{y + 14}" width="32" height="32" rx="8" fill="var(--tile)"/>',
           icon(n['icon'], x + 20, y + 20)]
    tx = x + 58
    title_fill = 'text' if status == 'implemented' else 'muted'
    out.append(text(tx, y + 28, n['title'], 13.5, 600, title_fill))
    dot_y = y + 42
    out.append(f'<circle cx="{tx + 3.5}" cy="{dot_y - 3.5}" r="3" fill="var(--{status})"/>')
    out.append(text(tx + 11, dot_y, n.get('chip', STATUS_LABEL[status]), 11, 500, 'muted'))
    for i, line in enumerate(wrap(n.get('desc', ''), w - 28, 12)):
        out.append(text(x + 14, y + 68 + i * 16, line, 12, 400, 'muted'))
    out.append('</g>')
    return '\n'.join(out)


def lane(g):
    x, y, w, h = g['x'], g['y'], g['w'], g['h']
    return '\n'.join([
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="var(--lane)" stroke="var(--lane-border)"/>',
        text(x + 18, y + 28, g['label'].upper(), 11, 600, 'subtle', spacing='0.08em'),
        text(x + 18, y + 46, g.get('note', ''), 12, 400, 'muted') if g.get('note') else ''])


def arrow_head(x, y, direction):
    d = {'right': (-7, -4.5, -7, 4.5), 'left': (7, -4.5, 7, 4.5), 'down': (-4.5, -7, 4.5, -7),
         'up': (-4.5, 7, 4.5, 7)}[direction]
    return (f'<path d="M{x + d[0]:g} {y + d[1]:g} L{x:g} {y:g} L{x + d[2]:g} {y + d[3]:g}" fill="none" '
            f'stroke="var(--line)" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>')


def connector(points, dashed=False, label=None, label_at=None, head=True):
    """Orthogonal polyline with rounded corners; last segment direction sets the arrowhead."""
    r = 10
    d = f'M{points[0][0]:g} {points[0][1]:g}'
    for i in range(1, len(points) - 1):
        (x0, y0), (x1, y1), (x2, y2) = points[i - 1], points[i], points[i + 1]
        def toward(ax, ay, bx, by, dist):
            length = max(abs(bx - ax), abs(by - ay))
            k = min(dist, length / 2) / length if length else 0
            return ax + (bx - ax) * k, ay + (by - ay) * k
        p_in = toward(x1, y1, x0, y0, r)
        p_out = toward(x1, y1, x2, y2, r)
        d += f' L{p_in[0]:g} {p_in[1]:g} Q{x1:g} {y1:g} {p_out[0]:g} {p_out[1]:g}'
    d += f' L{points[-1][0]:g} {points[-1][1]:g}'
    dash = ' stroke-dasharray="4 4"' if dashed else ''
    out = [f'<path d="{d}" fill="none" stroke="var(--line)" stroke-width="1.5" stroke-linecap="round"{dash}/>']
    if head:
        (xa, ya), (xb, yb) = points[-2], points[-1]
        direction = ('right' if xb > xa else 'left') if ya == yb else ('down' if yb > ya else 'up')
        out.append(arrow_head(xb, yb, direction))
    if label:
        lx, ly = label_at
        out.append(text(lx, ly, label, 11, 500, 'muted', anchor='middle'))
    return '\n'.join(out)


def legend(x, y):
    items, out, cx = (('implemented', 'Implemented'), ('proposed', 'Proposed'), ('disabled', 'Disabled by policy')), [], x
    for key, label in items:
        dash = '' if key == 'implemented' else ' stroke-dasharray="4 3"'
        out.append(f'<rect x="{cx}" y="{y - 11}" width="22" height="14" rx="4" fill="var(--card)" '
                   f'stroke="var(--border)"{dash}/>')
        out.append(f'<circle cx="{cx + 11}" cy="{y - 4}" r="3" fill="var(--{key})"/>')
        out.append(text(cx + 30, y, label, 12, 500, 'muted'))
        cx += 44 + len(label) * 7
    return '\n'.join(out)


def header(title, subtitle, x=48, y=56):
    return text(x, y, title, 22, 650, 'text') + '\n' + text(x, y + 24, subtitle, 13, 400, 'muted')


def css(theme):
    def block(t):
        return ';'.join(f'--{k}:{v}' for k, v in THEMES[t].items())
    if theme == 'auto':
        return (f'svg{{{block("light")}}}'
                f'@media (prefers-color-scheme: dark){{svg{{{block("dark")}}}}}')
    return f'svg{{{block(theme)}}}'


def document(width, height, body, theme, title, desc):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'role="img" aria-labelledby="t d" font-family="{FONT}">\n'
            f'<title id="t">{escape(title)}</title>\n<desc id="d">{escape(desc)}</desc>\n'
            f'<style>{css(theme)}</style>\n'
            f'<rect width="{width}" height="{height}" fill="var(--bg)"/>\n{body}\n</svg>\n')


# ---------------------------------------------------------------- diagrams
W_CANVAS = 1600            # every diagram shares one width so they align in documentation
MARGIN = 48
CH = 118                   # card height in lane layouts
GAP = 16


def flow_columns(n, gap):
    """Card width and x positions for n cards spanning the canvas between margins."""
    w = (W_CANVAS - 2 * MARGIN - (n - 1) * gap) // n
    return w, [MARGIN + i * (w + gap) for i in range(n)]


def architecture():
    W, H = W_CANVAS, 930
    lane_gap, top = 28, 112
    lane_w = (W - 2 * MARGIN - 4 * lane_gap) // 5
    lanes_x = [MARGIN + i * (lane_w + lane_gap) for i in range(5)]
    CW = lane_w - 16
    labels = [('Sources', 'Where records originate'), ('Adapters', 'One interface, one evidence class'),
              ('Stores and registries', 'Append-only, point-in-time'), ('Research engine', 'Offline computation'),
              ('Governance', 'Registration and approval')]
    cols = [
        [('synthetic', 'flask', 'Synthetic generator', 'Fictional events with engineered regimes. Never evidence.', 'implemented'),
         ('journal', 'notebook', 'Researcher field journal', 'Firsthand observations as an ordinary user. Unverified.', 'implemented'),
         ('receipts', 'receipt', 'Own and granted records', 'Own receipts now; granted exports only with a recorded permission.', 'implemented'),
         ('crowdvolt', 'radio', 'CrowdVolt live data', 'No permission. robots.txt disallows generic crawlers.', 'disabled'),
         ('external', 'cloud', 'External data providers', 'Weather forecasts, DJ popularity, event listings. Terms review pending.', 'proposed')],
        [('a_syn', 'plug', 'Synthetic adapter', 'Deterministic seed; optional empty books to exercise missing states.', 'implemented'),
         ('a_man', 'plug', 'Field journal adapter', 'Quote observations to snapshots; recollections excluded.', 'implemented'),
         ('a_imp', 'upload', 'Historical import adapter', 'Own records, or authorized import gated by DataPermission.', 'implemented'),
         ('a_live', 'lock', 'Authorized live adapter', 'Validates a grant, then refuses to run. No network code.', 'disabled'),
         ('a_ext', 'plug', 'External data adapter', 'Forecast vintages and readings with available_at.', 'proposed')],
        [('store', 'layers', 'Snapshot store', 'Append-only, hash-chained JSONL; one evidence class per store.', 'implemented'),
         ('registry', 'list', 'Event registry', 'Venues, DJs, events and ticket tiers with referential integrity.', 'implemented'),
         ('cutoffs', 'clock', 'Cutoff evidence registry', 'Per event and tier; revisions learned later; intervals.', 'implemented'),
         ('costs', 'coins', 'Transaction cost records', 'Fees as evidence; a missing fee is never defaulted.', 'implemented'),
         ('extstore', 'database', 'External as-of lookup', 'In memory, one evidence class; no approved source yet.', 'implemented')],
        [('features', 'sliders', 'Feature library', '18 point-in-time features; missing inputs stay None.', 'implemented'),
         ('replay', 'history', 'Event-time replay', 'Execution scenarios, fees, expiry and payout lock-up.', 'implemented'),
         ('corr', 'activity', 'Correlated inventory risk', 'Factor copula; tails widen, marginals unchanged.', 'implemented'),
         ('v0', 'chart', 'Walk-forward evaluation', 'V0 frozen for EXP-0001; V1 purges and opens a logged holdout once.', 'implemented'),
         ('dash', 'eye', 'Dashboard and reports', 'Local HTML and weekly Markdown. Read-only.', 'implemented')],
        [('exps', 'book', 'Experiment registry', 'Hash-chained; protocol and dataset hash frozen before results.', 'implemented'),
         ('compare', 'scale', 'Champion-challenger', 'Cluster bootstrap-t, family-wise and heavy-tail rules. Recommends only.', 'implemented'),
         ('gate', 'shield', 'Model registry and gate', 'Recomputes the comparison from a hash-bound evaluation artifact.', 'implemented'),
         ('approval', 'user-check', 'Human approval', 'SSH signature over model, experiment and artifact hashes.', 'implemented'),
         ('live', 'ban', 'Live execution', 'Scheduling and real orders are not authorized. Requires separate review.', 'disabled')],
    ]
    body = [header('CrowdQuant architecture', f'Phase 1 offline research platform · as of {AS_OF}')]
    rows_y = [top + 64 + i * (CH + GAP) for i in range(5)]
    lane_h = 64 + 5 * CH + 4 * GAP + 20
    for (label, note), lx in zip(labels, lanes_x):
        body.append(lane({'x': lx, 'y': top, 'w': lane_w, 'h': lane_h, 'label': label, 'note': note}))
    for col, lx in zip(cols, lanes_x):
        for (nid, ic, title, desc, status), y in zip(col, rows_y):
            body.append(card({'id': nid, 'x': lx + 8, 'y': y, 'w': CW, 'h': CH, 'icon': ic, 'title': title,
                              'desc': desc, 'status': status}))
    # Source -> adapter, one per row.
    for i, y in enumerate(rows_y):
        dashed = cols[0][i][4] != 'implemented'
        body.append(connector([(lanes_x[0] + 8 + CW, y + CH / 2), (lanes_x[1] + 8, y + CH / 2)], dashed=dashed))
    # Lane-to-lane flows between later columns, at header height so they do not read as card-to-card links.
    mid = top + 37
    for a, b in zip(lanes_x[1:], lanes_x[2:]):
        body.append(connector([(a + lane_w, mid), (b, mid)]))
    body.append(legend(MARGIN, H - 34))
    body.append(text(W - MARGIN, H - 34, 'Solid border: implemented · dashed border: proposed or disabled', 12, 400,
                     'subtle', anchor='end'))
    return W, H, '\n'.join(body), 'CrowdQuant architecture', (
        'Five lanes: sources, adapters, stores and registries, research engine, governance. '
        'Live CrowdVolt data and live execution are disabled by policy; external providers are proposed.')


def pipeline():
    W, H = W_CANVAS, 520
    steps = [('observe', 'eye', 'Observe', 'Adapter yields records of one evidence class.'),
             ('validate', 'filter', 'Validate', 'Explicit time zones, schema and book states. Journal blocks identifiers.'),
             ('append', 'layers', 'Append', 'Hash-chained store, all-or-nothing batches. Conflicts rejected.'),
             ('panel', 'sliders', 'Point-in-time panel', 'Only information available at as_of. Missing stays None.'),
             ('replay', 'history', 'Replay and evaluate', 'Labeled cost and execution scenarios. Cash identity checked.'),
             ('record', 'pen', 'Record', 'Registry entry and narrative note. Negative results kept.')]
    gap, y = 36, 150
    w, xs = flow_columns(len(steps), gap)
    x0 = xs[0]
    body = [header('Data pipeline', 'Components implemented; EXP-0002 goes from adapter straight to replay · '
                   f'every record carries its evidence class · as of {AS_OF}')]
    for i, (nid, ic, title, desc) in enumerate(steps):
        x = x0 + i * (w + gap)
        body.append(card({'id': nid, 'x': x, 'y': y, 'w': w, 'h': 138, 'icon': ic, 'title': title, 'desc': desc,
                          'status': 'implemented', 'chip': f'Step {i + 1}'}))
        if i:
            body.append(connector([(x - gap + 4, y + 69), (x - 4, y + 69)]))
    # Evidence class band.
    by = y + 138 + 48
    span = len(steps) * w + (len(steps) - 1) * gap
    body.append(f'<rect x="{x0}" y="{by}" width="{span}" height="96" rx="14" fill="var(--lane)" stroke="var(--lane-border)"/>')
    body.append(text(x0 + 18, by + 28, 'EVIDENCE CLASSES', 11, 600, 'subtle', spacing='0.08em'))
    # In this band the dot answers "can this class support an empirical finding?", not implementation status.
    kx = x0 + span - 18
    for tone, label in (('disabled', 'Cannot'), ('proposed', 'Limited'), ('implemented', 'Can support findings')):
        kx -= len(label) * 6.2 + 26
        body.append(f'<circle cx="{kx + 4:g}" cy="{by + 24}" r="3" fill="var(--{tone})"/>')
        body.append(text(kx + 12, by + 28, label, 11, 500, 'muted'))
    classes = [('synthetic', 'Never evidence', 'disabled'), ('platform_documentation', 'Rules, not behavior', 'proposed'),
               ('manual_observation', 'Exploratory, unverified', 'proposed'),
               ('own_transaction_record', 'Verified for own orders', 'implemented'),
               ('authorized_import', 'Empirical under a grant', 'implemented'),
               ('authorized_live', 'Can support; not implemented', 'implemented')]
    cx = x0 + 18
    cw = (span - 36 - 5 * 12) / 6
    for name, note, tone in classes:
        body.append(f'<rect x="{cx:g}" y="{by + 42}" width="{cw:g}" height="38" rx="9" fill="var(--card)" stroke="var(--border)"/>')
        body.append(f'<circle cx="{cx + 14}" cy="{by + 61}" r="3" fill="var(--{tone})"/>')
        body.append(text(cx + 24, by + 58, name, 11.5, 600, 'text'))
        body.append(text(cx + 24, by + 73, note, 11, 400, 'muted'))
        cx += cw + 12
    body.append(text(x0, H - 34, 'Stores, adapters, panels and replay refuse to mix evidence classes. '
                     'Only own_transaction_record and authorized data can support findings or promotion.',
                     12, 400, 'subtle'))
    return W, H, '\n'.join(body), 'CrowdQuant data pipeline', (
        'Six steps: observe, validate, append, point-in-time panel, replay and evaluate, record; '
        'with the six evidence classes and their permitted use.')


def workflow():
    W, H = W_CANVAS, 620
    steps = [('observe', 'notebook', 'Observe and read', 'Firsthand notes, platform rules, prior research.', 'implemented'),
             ('hyp', 'target', 'Hypothesis registry', 'H001 to H021, proposed and untested.', 'implemented'),
             ('propose', 'pen', 'Propose experiment', 'Hypotheses, baseline, metric, split, thresholds.', 'implemented'),
             ('register', 'file-lock', 'Register and freeze', 'Protocol and dataset hash fixed; hash-chained log.', 'implemented'),
             ('run', 'play', 'Run', 'Deterministic and seeded; git revision recorded.', 'implemented'),
             ('outcome', 'check', 'Complete or reject', 'Explicit negative-result flag and limitations.', 'implemented')]
    gap, y = 36, 150
    w, xs = flow_columns(len(steps), gap)
    x0 = xs[0]
    body = [header('Research workflow', 'Preregistered, append-only and reproducible · negative results are first-class'
                   f' · as of {AS_OF}')]
    for i, (nid, ic, title, desc, status) in enumerate(steps):
        x = x0 + i * (w + gap)
        body.append(card({'id': nid, 'x': x, 'y': y, 'w': w, 'h': 138, 'icon': ic, 'title': title, 'desc': desc,
                          'status': status}))
        if i:
            body.append(connector([(x - gap + 4, y + 69), (x - 4, y + 69)]))
    # Outputs below the last step, and a loop back to hypotheses.
    last_x = x0 + 5 * (w + gap)
    oy = y + 138 + 70
    outputs = [('note', 'book', 'Notes and decisions', 'Narrative notes in research/experiments and research/decisions.', 'implemented'),
               ('dashboard', 'chart', 'Registry summary', 'Weekly report that reads the registries (issue #15).',
                'proposed')]
    for j, (nid, ic, title, desc, status) in enumerate(outputs):
        x = last_x - j * (w + gap)
        body.append(card({'id': nid, 'x': x, 'y': oy, 'w': w, 'h': 120, 'icon': ic, 'title': title, 'desc': desc,
                          'status': status}))
    body.append(connector([(last_x + w / 2, y + 138 + 4), (last_x + w / 2, oy - 4)]))
    body.append(connector([(last_x - 4, oy + 60), (last_x - gap + 4, oy + 60)], dashed=outputs[1][4] != 'implemented'))
    # Feedback loop: from the note, under the outputs, back up to the hypothesis registry.
    hx = x0 + 1 * (w + gap) + w / 2
    loop_y = oy + 120 + 34
    body.append(connector([(last_x + w / 2, oy + 120 + 4), (last_x + w / 2, loop_y), (hx, loop_y),
                           (hx, y + 138 + 4)], label='Findings and negative results inform new hypotheses',
                          label_at=((hx + last_x) / 2, loop_y - 10)))
    body.append(legend(MARGIN, H - 34))
    return W, H, '\n'.join(body), 'CrowdQuant research workflow', (
        'Observation and literature feed a hypothesis registry; experiments are proposed, registered with a '
        'frozen protocol, run, and completed or rejected; results feed narrative notes and new hypotheses.')


def lifecycle():
    W, H = W_CANVAS, 750
    states = [('experimental', 'flask', 'Experimental', 'Registered model version with data hash and card.'),
              ('candidate', 'list', 'Candidate', 'Linked to a completed registered experiment.'),
              ('challenger', 'swap', 'Challenger', 'Eligible for the gate; compared on identical labels.'),
              ('champion', 'award', 'Champion', 'Only via promote() with gate and approval.'),
              ('retired', 'archive', 'Retired', 'Only with approval; rollback() restores a past champion.')]
    gap, y = 64, 150
    w, xs = flow_columns(len(states), gap)
    x0 = xs[0]
    body = [header('Model lifecycle', 'No automatic promotion · synthetic and manual-observation data are never eligible'
                   f' · as of {AS_OF}')]
    conditions = ['completed experiment', 'selected for comparison', 'gate + human approval', 'replaced, retired, rolled back']
    for i, (nid, ic, title, desc) in enumerate(states):
        x = x0 + i * (w + gap)
        body.append(card({'id': nid, 'x': x, 'y': y, 'w': w, 'h': 118, 'icon': ic, 'title': title, 'desc': desc,
                          'status': 'implemented', 'chip': f'State {i + 1}'}))
        if i:
            body.append(connector([(x - gap + 4, y + 59), (x - 4, y + 59)], label=conditions[i - 1],
                                  label_at=(x - gap / 2, y - 12)))
    # Gate checklist under the champion transition.
    gx = x0 + 2 * (w + gap) + 0
    gy = y + 118 + 64
    gw = 2 * w + gap
    box_h = 330
    body.append(f'<rect x="{gx}" y="{gy}" width="{gw}" height="{box_h}" rx="14" fill="var(--card)" stroke="var(--border)"/>')
    body.append(f'<rect x="{gx + 16}" y="{gy + 16}" width="32" height="32" rx="8" fill="var(--tile)"/>')
    body.append(icon('shield', gx + 22, gy + 22))
    body.append(text(gx + 60, gy + 30, 'Promotion gate', 13.5, 600, 'text'))
    body.append(text(gx + 60, gy + 46, 'All checks required, each citing evidence', 11, 500, 'muted'))
    checks = ['Model and experiment empirical, same evidence class and dataset',
              'Challenger linked to a completed experiment, result not negative',
              'Evaluation artifact hash, experiment, dataset and model version match',
              'Scored on exactly the events of one recorded holdout opening',
              'Comparison recomputed with registered parameters: challenger_better',
              'Calibration, risk and compliance reviewed (attested)',
              'Approval SSH-signed by an allowed signer, dated after the evidence',
              'Hash-chained registry, committed heads; one champion per target']
    for k, c in enumerate(checks):
        cx = gx + 20
        cy = gy + 84 + k * 30
        body.append(f'<circle cx="{cx + 6}" cy="{cy - 4}" r="6" fill="none" stroke="var(--implemented)" stroke-width="1.5"/>')
        body.append(f'<path d="M{cx + 3} {cy - 4} l2 2 l4 -4" fill="none" stroke="var(--implemented)" stroke-width="1.5" '
                    f'stroke-linecap="round" stroke-linejoin="round"/>')
        body.append(text(cx + 20, cy, c, 12, 400, 'text'))
    champ_x = x0 + 3 * (w + gap) - gap / 2
    body.append(connector([(champ_x, gy - 4), (champ_x, y + 59 + 3)]))
    # Ineligible evidence callout.
    nx, nw = x0, 2 * w + gap
    body.append(f'<rect x="{nx}" y="{gy}" width="{nw}" height="{box_h}" rx="14" fill="var(--card-muted)" stroke="var(--border)" '
                f'stroke-dasharray="5 4"/>')
    body.append(f'<rect x="{nx + 16}" y="{gy + 16}" width="32" height="32" rx="8" fill="var(--tile)"/>')
    body.append(icon('ban', nx + 22, gy + 22))
    body.append(text(nx + 60, gy + 30, 'Never promotion-eligible', 13.5, 600, 'text'))
    body.append(text(nx + 60, gy + 46, 'Regardless of comparison results', 11, 500, 'muted'))
    for k, line in enumerate(['Models trained on synthetic data (e.g. V0 ridge, EXP-0001)',
                              'Models trained on manual field observations',
                              'Any model without a completed experiment and bound artifact',
                              'Any promotion without a signed human approval']):
        cy = gy + 84 + k * 30
        body.append(f'<circle cx="{nx + 26}" cy="{cy - 4}" r="3" fill="var(--disabled)"/>')
        body.append(text(nx + 40, cy, line, 12, 400, 'text'))
    body.append(legend(MARGIN, H - 34))
    return W, H, '\n'.join(body), 'CrowdQuant model lifecycle', (
        'Five states from experimental to retired. Champion only through a promotion gate with human approval. '
        'Synthetic and manual-observation models are never eligible.')


def devinfra():
    lane_gap, top = 28, 112
    W, H = W_CANVAS, top + 64 + 4 * CH + 3 * GAP + 20 + 84
    lane_w = (W - 2 * MARGIN - 3 * lane_gap) // 4
    lanes_x = [MARGIN + i * (lane_w + lane_gap) for i in range(4)]
    CW = lane_w - 16
    labels = [('People and planners', 'Decide, specify, review'), ('GitHub', 'The only coordination channel'),
              ('Mac mini task runner', 'ops/taskrunner.py, local state'), ('Compute workers', 'Claim by capability')]
    cols = [
        [('human', 'user-check', 'Researcher', 'Authorizes task specs, signs approvals and merges pull requests.', 'implemented', 'Human only'),
         ('chatgpt', 'eye', 'ChatGPT planner', 'Reads status JSON; drafts issues and task specs. Cannot authorize.', 'implemented', 'Via GitHub'),
         ('claude', 'pen', 'Claude Code sessions', 'Implements focused pull requests on branches. Never merges.', 'implemented', 'Via GitHub'),
         ('keys', 'lock', 'Approver SSH key', 'Touch- or passphrase-protected; no agent can use it. Not set up yet.', 'proposed', None)],
        [('issues', 'list', 'Issues as task queue', 'Task spec pins a full commit SHA; /authorize covers spec, executor, policy.', 'implemented', None),
         ('claims', 'clock', 'Claim comments', 'Runner logins only; renewed lease with skew margin; earliest wins.', 'implemented', None),
         ('prs', 'pull', 'Pull requests and CI', 'Runner opens draft PRs only from validated agent branches; humans merge.', 'implemented', None),
         ('status', 'chart', 'Status files', 'Project, roadmap, experiments and task lifecycle JSON.', 'implemented', None)],
        [('state', 'history', 'Task state machine', 'SQLite tasks and runs; retries with backoff; crash recovery.', 'implemented', None),
         ('locks', 'lock', 'Locks and leases', 'O_EXCL locks; fenced if a lease renewal is not confirmed.', 'implemented', None),
         ('execs', 'filter', 'Executor allowlist', 'Typed argv; agent work sandboxed and every commit inspected.', 'implemented', None),
         ('audit', 'layers', 'Audit log', 'Hash-chained JSONL of every transition and run.', 'implemented', None)],
        [('mac', 'cpu', 'Mac mini CPU worker', 'Capability cpu. Not yet activated: supervised procedure with preflight.', 'implemented', None),
         ('win', 'cpu', 'Windows RTX 5090 worker', 'Optional; capability gpu. Results return hash-bound via the issue.', 'proposed', None),
         ('cc_exec', 'ban', 'Claude Code executor', 'Sandboxed; read-only trusted validation; tree-bound draft PRs. Off until approved.', 'disabled', None),
         ('nas', 'ban', 'NAS or shared storage', 'Not used, discovered or mounted. No shared database or broker.', 'disabled', None)],
    ]
    body = [header('Development infrastructure', f'Task authorization, claiming and execution · as of {AS_OF}')]
    rows_y = [top + 64 + i * (CH + GAP) for i in range(4)]
    lane_h = 64 + 4 * CH + 3 * GAP + 20
    for (label, note), lx in zip(labels, lanes_x):
        body.append(lane({'x': lx, 'y': top, 'w': lane_w, 'h': lane_h, 'label': label, 'note': note}))
    for col, lx in zip(cols, lanes_x):
        for (nid, ic, title, desc, status, chip), y in zip(col, rows_y):
            n = {'id': nid, 'x': lx + 8, 'y': y, 'w': CW, 'h': CH, 'icon': ic, 'title': title, 'desc': desc,
                 'status': status}
            if chip:
                n['chip'] = chip
            body.append(card(n))
    mid = top + 37
    for a, b in zip(lanes_x, lanes_x[1:]):
        body.append(connector([(a + lane_w, mid), (b, mid)]))
    body.append(legend(MARGIN, H - 34))
    body.append(text(W - MARGIN, H - 34, 'Nothing runs without a human /authorize of the exact authorization digest', 12, 400,
                     'subtle', anchor='end'))
    return W, H, '\n'.join(body), 'CrowdQuant development infrastructure', (
        'Four lanes: people and planners, GitHub, the Mac mini task runner, and compute workers. '
        'The Windows GPU worker and approver key are proposed; the Claude Code executor and any NAS are disabled.')


DIAGRAMS = {'architecture': architecture, 'data-pipeline': pipeline, 'research-workflow': workflow,
            'model-lifecycle': lifecycle, 'dev-infrastructure': devinfra}


def terminal_regimes():
    body = """<g>
<text x="48" y="62" font-size="30" font-weight="650" fill="var(--text)">Two competing terminal regimes</text>
<text x="48" y="96" font-size="19" fill="var(--muted)">Conceptual hypotheses only · neither trajectory is measured market data</text>
<g transform="translate(48 132)">
<rect x="0" y="0" width="740" height="440" rx="16" fill="var(--card)" stroke="var(--border)" stroke-width="2"/>
<text x="28" y="45" font-size="25" font-weight="650" fill="var(--text)">Terminal liquidation</text>
<text x="28" y="77" font-size="18" fill="var(--muted)">Seller urgency and approaching expiry</text>
<g transform="translate(12 100)">
<path d="M 76 20 V 280 H 668" fill="none" stroke="var(--line)" stroke-width="2"/>
<path d="M 76 85 H 668 M 76 150 H 668 M 76 215 H 668" fill="none" stroke="var(--border)" stroke-width="1"/>
<path d="M 640 20 V 280" stroke="var(--muted)" stroke-dasharray="7 6" stroke-width="2"/>
<path d="M 90 90 L 185 100 L 280 85 L 375 150 L 465 180 L 545 232 L 615 262" stroke="var(--text)" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" fill="none"/>
<circle cx="615" cy="262" r="6" fill="var(--text)"/>
<text x="76" y="14" font-size="16" fill="var(--muted)">Relative quote level</text>
<text x="76" y="310" font-size="16" fill="var(--muted)">Earlier</text>
<text x="640" y="310" font-size="16" text-anchor="end" fill="var(--muted)">Trading cutoff</text>
<text x="370" y="310" font-size="16" text-anchor="middle" fill="var(--muted)">Time advancing</text>
</g>
</g>
<g transform="translate(812 132)">
<rect x="0" y="0" width="740" height="440" rx="16" fill="var(--card)" stroke="var(--border)" stroke-width="2"/>
<text x="28" y="45" font-size="25" font-weight="650" fill="var(--text)">Terminal demand squeeze</text>
<text x="28" y="77" font-size="18" fill="var(--muted)">Buyer urgency and declining availability</text>
<g transform="translate(12 100)">
<path d="M 76 20 V 280 H 668" fill="none" stroke="var(--line)" stroke-width="2"/>
<path d="M 76 85 H 668 M 76 150 H 668 M 76 215 H 668" fill="none" stroke="var(--border)" stroke-width="1"/>
<path d="M 640 20 V 280" stroke="var(--muted)" stroke-dasharray="7 6" stroke-width="2"/>
<path d="M 90 220 L 185 235 L 280 200 L 375 210 L 465 150 L 545 110 L 615 62" stroke="var(--text)" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" fill="none"/>
<circle cx="615" cy="62" r="6" fill="var(--text)"/>
<text x="76" y="14" font-size="16" fill="var(--muted)">Relative quote level</text>
<text x="76" y="310" font-size="16" fill="var(--muted)">Earlier</text>
<text x="640" y="310" font-size="16" text-anchor="end" fill="var(--muted)">Trading cutoff</text>
<text x="370" y="310" font-size="16" text-anchor="middle" fill="var(--muted)">Time advancing</text>
</g>
</g>
<text x="48" y="612" font-size="17" fill="var(--muted)">Schematic paths, not observed prices. The cutoff is event- and tier-specific; disappearing quotes do not establish fills.</text>
</g>"""
    return 1600, 650, body, 'Two competing terminal regimes', 'Two conceptual quote paths approaching a trading cutoff: seller liquidation and a demand squeeze. Not market observations.'


def inference_diagnostics():
    body = """<g>
<text x="48" y="62" font-size="30" font-weight="650" fill="var(--text)">Heavy-tail inference: a remaining model risk</text>
<text x="48" y="96" font-size="19" fill="var(--muted)">Synthetic null simulations · 60 events per trial · 2,000 trials per cell</text>
<rect x="48" y="128" width="1032" height="430" rx="16" fill="var(--card)" stroke="var(--border)" stroke-width="2"/>
<text x="76" y="168" font-size="22" font-weight="650" fill="var(--text)">False favorable verdicts (%)</text>
<path d="M 306 500 H 1040" stroke="var(--border)" stroke-width="1"/><text x="288" y="506" text-anchor="end" font-size="17" fill="var(--muted)">0%</text>
<path d="M 306 427.5 H 1040" stroke="var(--border)" stroke-width="1"/><text x="288" y="433.5" text-anchor="end" font-size="17" fill="var(--muted)">2.5%</text>
<path d="M 306 355 H 1040" stroke="var(--border)" stroke-width="1"/><text x="288" y="361" text-anchor="end" font-size="17" fill="var(--muted)">5%</text>
<path d="M 306 282.5 H 1040" stroke="var(--border)" stroke-width="1"/><text x="288" y="288.5" text-anchor="end" font-size="17" fill="var(--muted)">7.5%</text>
<path d="M 306 210 H 1040" stroke="var(--border)" stroke-width="1"/><text x="288" y="216" text-anchor="end" font-size="17" fill="var(--muted)">10%</text>
<rect x="390" y="349.2" width="96" height="150.8" rx="5" fill="var(--icon)"/><rect x="498" y="439.1" width="96" height="60.900000000000006" rx="5" fill="var(--tile)" stroke="var(--icon)" stroke-width="2"/><text x="438" y="336.2" text-anchor="middle" font-size="18" font-weight="600" fill="var(--text)">5.2%</text><text x="546" y="414" text-anchor="middle" font-size="18" font-weight="600" fill="var(--text)">2.1%</text><text x="492" y="536" text-anchor="middle" font-size="18" fill="var(--text)">Log-normal sigma = 1</text>
<rect x="760" y="236.10000000000002" width="96" height="263.9" rx="5" fill="var(--icon)"/><rect x="868" y="386.9" width="96" height="113.1" rx="5" fill="var(--tile)" stroke="var(--icon)" stroke-width="2"/><text x="808" y="223.10000000000002" text-anchor="middle" font-size="18" font-weight="600" fill="var(--text)">9.1%</text><text x="916" y="373.9" text-anchor="middle" font-size="18" font-weight="600" fill="var(--text)">3.9%</text><text x="862" y="536" text-anchor="middle" font-size="18" fill="var(--text)">Log-normal sigma = 1.5</text>
<path d="M306 427.5 H1040" stroke="var(--muted)" stroke-width="2" stroke-dasharray="8 6"/>
<text x="76" y="434" font-size="16" fill="var(--muted)">Nominal 2.5%</text>
<rect x="1104" y="128" width="448" height="430" rx="16" fill="var(--card)" stroke="var(--border)" stroke-width="2"/>
<text x="1132" y="170" font-size="24" font-weight="650" fill="var(--text)">Interpretation</text>
<rect x="1132" y="192" width="18" height="18" rx="3" fill="var(--icon)"/><text x="1164" y="208" font-size="18" fill="var(--text)">Original comparison</text>
<rect x="1132" y="225" width="18" height="18" rx="3" fill="var(--tile)" stroke="var(--icon)" stroke-width="2"/><text x="1164" y="241" font-size="18" fill="var(--text)">Conservative tail rule</text>
<path d="M1132 267 H1524" stroke="var(--border)" stroke-width="2"/>
<text x="1132" y="309" font-size="38" font-weight="650" fill="var(--text)">85% to 64%</text>
<text x="1132" y="341" font-size="18" fill="var(--muted)">Power under skewed noise</text>
<text x="1132" y="373" font-size="18" fill="var(--muted)">True improvement: 0.5 SD</text>
<circle cx="1138" cy="414" r="4" fill="var(--proposed)"/>
<text x="1152" y="420" font-size="18" font-weight="600" fill="var(--text)">Residual risk remains</text>
<text x="1132" y="455" font-size="18" fill="var(--muted)">Extreme-tail false favorable verdicts</text>
<text x="1132" y="482" font-size="18" fill="var(--muted)">still exceed the nominal rate.</text>
<text x="48" y="612" font-size="17" fill="var(--muted)">Source: research/validation/heavy_tail_study.md · statistical method diagnostic, not empirical market evidence.</text>
</g>"""
    return 1600, 650, body, 'Heavy-tail inference diagnostics', 'Synthetic false favorable verdict rates at 60 events, comparing the original and conservative tail rule, with remaining extreme-tail risk and reduced power.'

DIAGRAMS.update({'terminal-regimes': terminal_regimes, 'inference-diagnostics': inference_diagnostics})


def collaboration_overview():
    body = """<text x="48" y="64" font-size="36" font-weight="650" fill="var(--text)" text-anchor="start">Continuous research and development</text><text x="48" y="103" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Target architecture · one coordination hub · human-controlled approvals</text><rect x="48" y="139" width="1504" height="1260" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><rect x="80" y="163" width="1440" height="205" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2"/><g transform="translate(776 183) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5c-2-5-8-3-8 1-3 2-3 6 0 8-1 5 5 8 8 4m0-13c2-5 8-3 8 1 3 2 3 6 0 8 1 5-5 8-8 4m0-13v13M4 6l3 2m13-2-3 2M4 14l3-2m13 2-3-2"/></g><text x="800" y="273" font-size="35" font-weight="600" fill="var(--text)" text-anchor="middle">ChatGPT - Research Director</text><text x="800" y="314" font-size="26" font-weight="400" fill="var(--muted)" text-anchor="middle">Review · Research · Task planning</text><circle cx="681.5" cy="343" r="5" fill="var(--implemented)"/><text x="800" y="351" font-size="19" font-weight="500" fill="var(--muted)" text-anchor="middle">Review workflow in use</text><path d="M791 409v-24m-5 6 5-6 5 6m13-6v24m-5-6 5 6 5-6" fill="none" stroke="var(--muted)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><rect x="80" y="429" width="1440" height="205" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><g transform="translate(776 449) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><circle cx="5" cy="5" r="2.5"/><circle cx="19" cy="5" r="2.5"/><circle cx="12" cy="19" r="2.5"/><path d="M5 7.5v3c0 3 7 3 7 6m7-9v3c0 3-7 3-7 6"/></g><text x="800" y="539" font-size="35" font-weight="600" fill="var(--text)" text-anchor="middle">GitHub - Coordination Hub</text><text x="800" y="580" font-size="26" font-weight="400" fill="var(--muted)" text-anchor="middle">Issues · PRs · Approvals · Research records</text><circle cx="695.8" cy="609" r="5" fill="var(--implemented)"/><text x="800" y="617" font-size="19" font-weight="500" fill="var(--muted)" text-anchor="middle">Coordination in use</text><path d="M791 675v-24m-5 6 5-6 5 6m13-6v24m-5-6 5 6 5-6" fill="none" stroke="var(--muted)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><rect x="80" y="695" width="1440" height="205" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><g transform="translate(776 715) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><path d="M6 6.5h.01M6 17.5h.01M10 6.5h8M10 17.5h8"/></g><text x="800" y="805" font-size="35" font-weight="600" fill="var(--text)" text-anchor="middle">Mac mini - Autonomous Runner</text><text x="800" y="846" font-size="26" font-weight="400" fill="var(--muted)" text-anchor="middle">Scheduling · Sandboxed validation · Draft PR</text><circle cx="604" cy="875" r="5" fill="var(--proposed)"/><text x="800" y="883" font-size="19" font-weight="500" fill="var(--muted)" text-anchor="middle">Activation pending · Claude Code disabled</text><path d="M791 941v-24m-5 6 5-6 5 6m13-6v24m-5-6 5 6 5-6" fill="none" stroke="var(--muted)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><rect x="80" y="961" width="1440" height="205" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><g transform="translate(776 981) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4m12-6h4m-4 6h4"/></g><text x="800" y="1071" font-size="35" font-weight="600" fill="var(--text)" text-anchor="middle">RTX 5090 - Compute Worker</text><text x="800" y="1112" font-size="26" font-weight="400" fill="var(--muted)" text-anchor="middle">CUDA · Simulations · Training · Backtesting</text><circle cx="667.2" cy="1141" r="5" fill="var(--proposed)"/><text x="800" y="1149" font-size="19" font-weight="500" fill="var(--muted)" text-anchor="middle">Device validation pending</text><path d="M80 1255 H1520" stroke="var(--border)" stroke-width="2"/><g transform="translate(428 1300) scale(1.4)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10V7a3 3 0 0 1 3-3h14m-4-4 4 4-4 4M21 14v3a3 3 0 0 1-3 3H4m4-4-4 4 4 4"/></g><text x="800" y="1328" font-size="30" font-weight="600" fill="var(--text)" text-anchor="middle">Continuous Research &amp; Development</text><text x="800" y="1365" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="middle">Target loop · not yet fully activated</text><text x="48" y="1442" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">No NAS · bounded execution · autonomous coding remains subject to separate approval.</text>"""
    return 1600, 1480, body, 'Continuous research and development', 'ChatGPT, GitHub, Mac mini and RTX 5090 in a vertical target architecture. Mac mini and GPU activation remain pending.'


def parallel_workstreams():
    body = """<text x="48" y="64" font-size="36" font-weight="650" fill="var(--text)" text-anchor="start">Two parallel workstreams</text><text x="48" y="103" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Research and engineering meet at reproducible evidence, not merely passing tests</text><rect x="48" y="140" width="732" height="510" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2"/><g transform="translate(78 164) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M3 4h6c2 0 3 1 3 3v14c0-2-1-3-3-3H3zm18 0h-6c-2 0-3 1-3 3v14c0-2 1-3 3-3h6z"/></g><text x="143" y="197" font-size="32" font-weight="650" fill="var(--text)" text-anchor="start">Academic Research</text><text x="143" y="233" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Theory to evidence to inference</text><rect x="70" y="263" width="688" height="100" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="96" y="302" font-size="26" font-weight="600" fill="var(--text)" text-anchor="start">Literature and hypotheses</text><text x="96" y="336" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Finite-horizon pricing · market microstructure</text><rect x="70" y="384" width="688" height="100" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="96" y="423" font-size="26" font-weight="600" fill="var(--text)" text-anchor="start">Point-in-time experiments</text><text x="96" y="457" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Frozen protocols · event-disjoint validation</text><rect x="70" y="505" width="688" height="100" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="96" y="544" font-size="26" font-weight="600" fill="var(--text)" text-anchor="start">Statistical evaluation</text><text x="96" y="578" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Baselines · uncertainty · negative findings</text><rect x="820" y="140" width="732" height="510" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2"/><g transform="translate(850 164) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="m8 6-6 6 6 6m8-12 6 6-6 6m-2-15-4 18"/></g><text x="915" y="197" font-size="32" font-weight="650" fill="var(--text)" text-anchor="start">Production Engineering</text><text x="915" y="233" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Data to systems to controlled operation</text><rect x="842" y="263" width="688" height="100" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="868" y="302" font-size="26" font-weight="600" fill="var(--text)" text-anchor="start">Data foundations</text><text x="868" y="336" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Permission · schemas · provenance</text><rect x="842" y="384" width="688" height="100" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="868" y="423" font-size="26" font-weight="600" fill="var(--text)" text-anchor="start">Offline research infrastructure</text><text x="868" y="457" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Features · replay · reporting · model registry</text><rect x="842" y="505" width="688" height="100" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="868" y="544" font-size="26" font-weight="600" fill="var(--text)" text-anchor="start">Controlled deployment</text><text x="868" y="578" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Signed tasks · isolated execution · review gates</text><path d="M414 650 V694 H800 M1186 650 V694 H800 V720" fill="none" stroke="var(--line)" stroke-width="3" stroke-linejoin="round"/><rect x="280" y="720" width="1040" height="134" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><g transform="translate(318 754) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="m12 2 9 4v6c0 5-5 8-9 10-4-2-9-5-9-10V6zM8 12l3 3 5-6"/></g><text x="389" y="765" font-size="31" font-weight="650" fill="var(--text)" text-anchor="start">Shared research evidence and governance</text><text x="389" y="807" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">Versioned datasets · registered experiments · reviewed changes</text><text x="48" y="909" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Conceptual workstream map. Live data collection and trading are not authorized.</text>"""
    return 1600, 950, body, 'Parallel research and engineering workstreams', 'Two parallel workstreams converge on shared research evidence and governance.'


def strategy_hypotheses():
    body = """<text x="48" y="64" font-size="36" font-weight="650" fill="var(--text)" text-anchor="start">Four research strategy hypotheses</text><text x="48" y="103" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Schematic illustrations · no observed trades, calibrated prices or investment returns</text><rect x="48" y="139" width="740" height="421" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="75" y="187" font-size="30" font-weight="650" fill="var(--text)" text-anchor="start">Passive Market Making</text><text x="75" y="223" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Hypothesis · passive bid and ask quotes</text><g transform="translate(143 252)"><path d="M0 0 V205 H550" stroke="var(--line)" stroke-width="2" fill="none"/><path d="M0 50 H550 M0 100 H550 M0 150 H550" stroke="var(--border)" fill="none"/><path d="M505 0 V205" stroke="var(--muted)" stroke-width="2" stroke-dasharray="7 6"/><path d="M0 120 L65 112 L130 126 L195 102 L260 110 L325 96 L390 112 L455 100" stroke="var(--text)" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" fill="none"/><path d="M0 64 L65 56 L130 70 L195 46 L260 54 L325 40 L390 56 L455 44" stroke="var(--muted)" stroke-width="3" stroke-dasharray="9 5" fill="none"/><circle cx="110" cy="125" r="6" fill="var(--text)"/><text x="110" y="112" font-size="20" font-weight="600" fill="var(--text)" text-anchor="middle">Bid</text><circle cx="315" cy="43" r="6" fill="var(--text)"/><text x="315" y="30" font-size="20" font-weight="600" fill="var(--text)" text-anchor="middle">Ask</text><text x="0" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="start">Earlier</text><text x="505" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="end">Cutoff</text></g><text x="75" y="529" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="start">Queue and fill mechanics unverified.</text><rect x="812" y="139" width="740" height="421" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="839" y="187" font-size="30" font-weight="650" fill="var(--text)" text-anchor="start">Directional Inventory Trading</text><text x="839" y="223" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Hypothesis · buy and resell inventory</text><g transform="translate(907 252)"><path d="M0 0 V205 H550" stroke="var(--line)" stroke-width="2" fill="none"/><path d="M0 50 H550 M0 100 H550 M0 150 H550" stroke="var(--border)" fill="none"/><path d="M505 0 V205" stroke="var(--muted)" stroke-width="2" stroke-dasharray="7 6"/><path d="M0 146 L65 136 L130 144 L195 119 L260 93 L325 105 L390 55 L455 69" stroke="var(--text)" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" fill="none"/><circle cx="130" cy="144" r="6" fill="var(--text)"/><text x="130" y="131" font-size="20" font-weight="600" fill="var(--text)" text-anchor="middle">Buy</text><circle cx="390" cy="55" r="6" fill="var(--text)"/><text x="390" y="42" font-size="20" font-weight="600" fill="var(--text)" text-anchor="middle">Sell</text><text x="0" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="start">Earlier</text><text x="505" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="end">Cutoff</text></g><text x="839" y="529" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="start">Costs, inventory expiry and settlement matter.</text><rect x="48" y="584" width="740" height="421" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="75" y="632" font-size="30" font-weight="650" fill="var(--text)" text-anchor="start">Distressed Ticket Purchase</text><text x="75" y="668" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Consumer hypothesis · waiting versus buying</text><g transform="translate(143 697)"><path d="M0 0 V205 H550" stroke="var(--line)" stroke-width="2" fill="none"/><path d="M0 50 H550 M0 100 H550 M0 150 H550" stroke="var(--border)" fill="none"/><path d="M505 0 V205" stroke="var(--muted)" stroke-width="2" stroke-dasharray="7 6"/><path d="M0 43 L65 63 L130 56 L195 77 L260 105 L325 131 L390 151 L455 169" stroke="var(--text)" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" fill="none"/><circle cx="390" cy="151" r="6" fill="var(--text)"/><text x="390" y="138" font-size="20" font-weight="600" fill="var(--text)" text-anchor="middle">Buy?</text><text x="0" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="start">Earlier</text><text x="505" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="end">Cutoff</text></g><text x="75" y="974" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="start">Lower quotes do not guarantee availability.</text><rect x="812" y="584" width="740" height="421" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="839" y="632" font-size="30" font-weight="650" fill="var(--text)" text-anchor="start">Terminal Inventory Optimization</text><text x="839" y="668" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Hypothesis · reduce exposure before cutoff</text><g transform="translate(907 697)"><path d="M0 0 V205 H550" stroke="var(--line)" stroke-width="2" fill="none"/><path d="M0 50 H550 M0 100 H550 M0 150 H550" stroke="var(--border)" fill="none"/><path d="M505 0 V205" stroke="var(--muted)" stroke-width="2" stroke-dasharray="7 6"/><path d="M0 54 L65 60 L130 68 L195 90 L260 110 L325 141 L390 161 L455 182" stroke="var(--text)" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" fill="none"/><circle cx="325" cy="141" r="6" fill="var(--text)"/><text x="325" y="128" font-size="20" font-weight="600" fill="var(--text)" text-anchor="middle">Exit?</text><text x="0" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="start">Earlier</text><text x="505" y="231" font-size="18" font-weight="400" fill="var(--muted)" text-anchor="end">Cutoff</text></g><text x="839" y="974" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="start">Unsold tickets can expire without recovery.</text><text x="48" y="1054" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Hypotheses only. Passive execution is proposed; all execution assumptions require independent validation.</text>"""
    return 1600, 1100, body, 'Four research strategy hypotheses', 'Schematic passive market making, directional inventory trading, distressed ticket purchase, and terminal inventory optimization. Not market data.'


def activation_roadmap():
    body = """<text x="48" y="64" font-size="36" font-weight="650" fill="var(--text)" text-anchor="start">Activation roadmap</text><text x="48" y="103" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">A green test suite is not evidence of deployment or authorization</text><rect x="150" y="142" width="1300" height="117" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><text x="188" y="194" font-size="38" font-weight="650" fill="var(--muted)" text-anchor="start">01</text><text x="270" y="190" font-size="31" font-weight="650" fill="var(--text)" text-anchor="start">Repository readiness</text><text x="270" y="227" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">Review · branch rules · secret scanning</text><path d="M800 259 v26 m-7 -9 7 9 7-9" fill="none" stroke="var(--line)" stroke-width="2.4" stroke-linecap="round"/><rect x="150" y="285" width="1300" height="117" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><text x="188" y="337" font-size="38" font-weight="650" fill="var(--muted)" text-anchor="start">02</text><text x="270" y="333" font-size="31" font-weight="650" fill="var(--text)" text-anchor="start">Reviewed baseline</text><text x="270" y="370" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">Stacked PRs · verified CI · owner approval</text><path d="M800 402 v26 m-7 -9 7 9 7-9" fill="none" stroke="var(--line)" stroke-width="2.4" stroke-linecap="round"/><rect x="150" y="428" width="1300" height="117" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><text x="188" y="480" font-size="38" font-weight="650" fill="var(--muted)" text-anchor="start">03</text><text x="270" y="476" font-size="31" font-weight="650" fill="var(--text)" text-anchor="start">Trust and isolation</text><text x="270" y="513" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">Signed tasks · external keys · enforced sandbox · model proxy</text><path d="M800 545 v26 m-7 -9 7 9 7-9" fill="none" stroke="var(--line)" stroke-width="2.4" stroke-linecap="round"/><rect x="150" y="571" width="1300" height="117" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><text x="188" y="623" font-size="38" font-weight="650" fill="var(--muted)" text-anchor="start">04</text><text x="270" y="619" font-size="31" font-weight="650" fill="var(--text)" text-anchor="start">Supervised offline run</text><text x="270" y="656" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">Preflight · audit log · bounded execution · artifacts</text><path d="M800 688 v26 m-7 -9 7 9 7-9" fill="none" stroke="var(--line)" stroke-width="2.4" stroke-linecap="round"/><rect x="150" y="714" width="1300" height="117" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><text x="188" y="766" font-size="38" font-weight="650" fill="var(--muted)" text-anchor="start">05</text><text x="270" y="762" font-size="31" font-weight="650" fill="var(--text)" text-anchor="start">RTX 5090 validation</text><text x="270" y="799" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">CUDA check · numerical agreement · benchmark</text><path d="M800 831 v26 m-7 -9 7 9 7-9" fill="none" stroke="var(--line)" stroke-width="2.4" stroke-linecap="round"/><rect x="150" y="857" width="1300" height="117" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="9 7"/><text x="188" y="909" font-size="38" font-weight="650" fill="var(--muted)" text-anchor="start">06</text><text x="270" y="905" font-size="31" font-weight="650" fill="var(--text)" text-anchor="start">Autonomous research loop</text><text x="270" y="942" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">Restricted publication · draft PR · review feedback</text><text x="48" y="1048" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Required gates · verify current deployment evidence before each step · no automatic merge or live orders.</text>"""
    return 1600, 1090, body, 'Activation roadmap', 'Six owner-controlled activation gates from repository readiness to an autonomous research loop.'

DIAGRAMS.update({'collaboration-overview': collaboration_overview, 'parallel-workstreams': parallel_workstreams, 'strategy-hypotheses': strategy_hypotheses, 'activation-roadmap': activation_roadmap})


def autonomous_development_system():
    body = """<text x="48" y="65" font-size="38" font-weight="650" fill="var(--text)" text-anchor="start">Autonomous development system</text><text x="48" y="106" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="start">Target architecture · implemented controls, disabled executor, pending deployment</text><rect x="48" y="140" width="1504" height="2130" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><rect x="80" y="168" width="1440" height="172" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2"/><g transform="translate(776 189) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5c-2-5-8-3-8 1-3 2-3 6 0 8-1 5 5 8 8 4m0-13c2-5 8-3 8 1 3 2 3 6 0 8 1 5-5 8-8 4m0-13v13M4 6l3 2m13-2-3 2M4 14l3-2m13 2-3-2"/></g><text x="800" y="267" font-size="34" font-weight="650" fill="var(--text)" text-anchor="middle">ChatGPT - Research Director</text><text x="800" y="307" font-size="25" font-weight="400" fill="var(--muted)" text-anchor="middle">Research Planning · Independent Review</text><path d="M790 382v-26m-7 8 7-8 7 8m13-8v26m-7-8 7 8 7-8" stroke="var(--muted)" stroke-width="2.6" fill="none" stroke-linecap="round"/><rect x="80" y="400" width="1440" height="172" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><g transform="translate(776 421) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="5" cy="5" r="2.5"/><circle cx="19" cy="5" r="2.5"/><circle cx="12" cy="19" r="2.5"/><path d="M5 7.5v3c0 3 7 3 7 6m7-9v3c0 3-7 3-7 6"/></g><text x="800" y="499" font-size="34" font-weight="650" fill="var(--text)" text-anchor="middle">GitHub - Coordination Hub</text><text x="800" y="539" font-size="25" font-weight="400" fill="var(--muted)" text-anchor="middle">Signed Tasks · Issues · Pull Requests</text><path d="M800 589 V628 m-9 -11 9 11 9-11" stroke="var(--line)" stroke-width="3" fill="none" stroke-linecap="round"/><rect x="80" y="646" width="1440" height="1212" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2" stroke-dasharray="10 7"/><g transform="translate(115 673) scale(1.7)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><path d="M6 6.5h.01M6 17.5h.01M10 6.5h8M10 17.5h8"/></g><text x="174" y="705" font-size="34" font-weight="650" fill="var(--text)" text-anchor="start">Mac mini - Autonomous Runner</text><circle cx="1080" cy="698" r="6" fill="var(--proposed)"/><text x="1097" y="704" font-size="21" font-weight="500" fill="var(--muted)" text-anchor="start">Deployment pending</text><rect x="114" y="740" width="1372" height="146" rx="22" fill="var(--card-muted)" stroke="var(--border)" stroke-width="2" stroke-dasharray="10 7"/><text x="800" y="791" font-size="34" font-weight="650" fill="var(--text)" text-anchor="middle">Sandboxed Claude Code</text><text x="800" y="832" font-size="24" font-weight="400" fill="var(--muted)" text-anchor="middle">Executor disabled · model credential proxy not implemented</text><path d="M800 902 V945 m-9 -11 9 11 9-11" stroke="var(--line)" stroke-width="3" fill="none" stroke-linecap="round" stroke-dasharray="7 5"/><rect x="114" y="960" width="1372" height="100" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2"/><text x="800" y="1000" font-size="28" font-weight="600" fill="var(--text)" text-anchor="middle">Inspect each commit · export bundle · pin candidate tree</text><text x="800" y="1037" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="middle">Read-only validation inputs · fresh scratch per check · no network</text><path d="M800 1077 V1115 m-9 -11 9 11 9-11" stroke="var(--line)" stroke-width="3" fill="none" stroke-linecap="round"/><rect x="114" y="1130" width="444" height="176" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><g transform="translate(312 1148) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="m12 2 9 4v6c0 5-5 8-9 10-4-2-9-5-9-10V6zM8 12l3 3 5-6"/></g><text x="336" y="1231" font-size="29" font-weight="600" fill="var(--text)" text-anchor="middle">Trusted Controls</text><text x="336" y="1270" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="middle">Reviewed revision</text><rect x="578" y="1130" width="444" height="176" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><g transform="translate(776 1148) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="5" width="14" height="17" rx="2"/><rect x="9" y="2" width="6" height="5" rx="1"/><path d="m8 13 3 3 5-6"/></g><text x="800" y="1231" font-size="29" font-weight="600" fill="var(--text)" text-anchor="middle">Reviewed Tests</text><text x="800" y="1270" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="middle">Candidate code</text><rect x="1042" y="1130" width="444" height="176" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><g transform="translate(1240 1148) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3M7.5 15h9"/></g><text x="1264" y="1231" font-size="29" font-weight="600" fill="var(--text)" text-anchor="middle">Candidate Tests</text><text x="1264" y="1270" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="middle">Not independent evidence</text><path d="M336 1306 V1334 H1264 V1306 M800 1306 V1370 m-9 -11 9 11 9-11" fill="none" stroke="var(--line)" stroke-width="3" stroke-linejoin="round"/><rect x="114" y="1387" width="1372" height="146" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2"/><text x="800" y="1444" font-size="34" font-weight="650" fill="var(--text)" text-anchor="middle">Immutable Validation Report</text><text x="800" y="1488" font-size="25" font-weight="400" fill="var(--muted)" text-anchor="middle">Exact Tree Hash · Re-hash · Audit · Resource Budget</text><path d="M800 1550 V1590 m-9 -11 9 11 9-11" stroke="var(--line)" stroke-width="3" fill="none" stroke-linecap="round"/><rect x="114" y="1606" width="1372" height="142" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="800" y="1660" font-size="34" font-weight="650" fill="var(--text)" text-anchor="middle">Restricted Draft PR Publication</text><text x="800" y="1704" font-size="24" font-weight="400" fill="var(--muted)" text-anchor="middle">Reconfirm lease and revocation · one commit · no automatic merge</text><text x="800" y="1795" font-size="23" font-weight="400" fill="var(--muted)" text-anchor="middle">Human approval remains mandatory for task authorization and merge.</text><text x="800" y="1831" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="middle">macOS isolation CI passed; full host isolation and live activation are not established.</text><path d="M790 1903v-26m-7 8 7-8 7 8m13-8v26m-7-8 7 8 7-8" stroke="var(--muted)" stroke-width="2.6" fill="none" stroke-linecap="round"/><rect x="80" y="1920" width="1440" height="172" rx="22" fill="var(--card-muted)" stroke="var(--border)" stroke-width="2" stroke-dasharray="10 7"/><g transform="translate(776 1941) scale(2)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4m12-6h4m-4 6h4"/></g><text x="800" y="2019" font-size="34" font-weight="650" fill="var(--text)" text-anchor="middle">RTX 5090 - Compute Worker</text><text x="800" y="2059" font-size="25" font-weight="400" fill="var(--muted)" text-anchor="middle">Optional CUDA · GPU validation pending</text><path d="M80 2123 H1520" stroke="var(--border)" stroke-width="2"/><g transform="translate(489 2150) scale(1.6)" fill="none" stroke="var(--icon)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10V7a3 3 0 0 1 3-3h14m-4-4 4 4-4 4M21 14v3a3 3 0 0 1-3 3H4m4-4-4 4 4 4"/></g><text x="800" y="2181" font-size="30" font-weight="650" fill="var(--text)" text-anchor="middle">Continuous Research &amp; Development</text><text x="800" y="2222" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="middle">GitHub-mediated coordination · not a direct Mac-to-GPU connection</text><circle cx="80" cy="2304" r="6" fill="var(--implemented)"/><text x="97" y="2310" font-size="21" font-weight="500" fill="var(--muted)" text-anchor="start">Implemented / used</text><circle cx="590" cy="2304" r="6" fill="var(--proposed)"/><text x="607" y="2310" font-size="21" font-weight="500" fill="var(--muted)" text-anchor="start">Pending</text><circle cx="980" cy="2304" r="6" fill="var(--disabled)"/><text x="997" y="2310" font-size="21" font-weight="500" fill="var(--muted)" text-anchor="start">Disabled</text><text x="48" y="2351" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">No NAS · no unauthorized market access · no production promotion or trading.</text>"""
    return 1600, 2390, body, 'Autonomous development system', 'Layered target architecture showing ChatGPT, GitHub, a disabled Claude Code executor, three separately reported validation groups, immutable validation, restricted publication and an optional GPU worker.'


def cutoff_sensitivity():
    body = """<text x="48" y="65" font-size="38" font-weight="650" fill="var(--text)" text-anchor="start">Cutoff uncertainty and inventory outcomes</text><text x="48" y="105" font-size="24" font-weight="400" fill="var(--muted)" text-anchor="start">Synthetic settlement sensitivity · $1,000 inventory budget · 36 generated events</text><rect x="48" y="145" width="744" height="710" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><rect x="808" y="145" width="744" height="710" rx="22" fill="var(--card)" stroke="var(--border)" stroke-width="2"/><text x="76" y="190" font-size="30" font-weight="650" fill="var(--text)" text-anchor="start">A / Mean net P&amp;L</text><text x="76" y="224" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Central execution · dollars</text><path d="M165 720 H745" stroke="var(--border)" fill="none"/><text x="153" y="727" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">-920</text><path d="M165 649 H745" stroke="var(--border)" fill="none"/><text x="153" y="656" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">-900</text><path d="M165 578 H745" stroke="var(--border)" fill="none"/><text x="153" y="585" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">-880</text><path d="M165 507 H745" stroke="var(--border)" fill="none"/><text x="153" y="514" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">-860</text><path d="M165 436 H745" stroke="var(--border)" fill="none"/><text x="153" y="443" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">-840</text><path d="M165 365 H745" stroke="var(--border)" fill="none"/><text x="153" y="372" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">-820</text><path d="M165 294 H745" stroke="var(--border)" fill="none"/><text x="153" y="301" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">-800</text><text x="165" y="752" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">0</text><text x="310" y="752" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">2</text><text x="455" y="752" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">4</text><text x="600" y="752" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">6</text><text x="745" y="752" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">8</text><path d="M165 294 V720 H745" stroke="var(--line)" stroke-width="2" fill="none"/><path d="M165.0 368.4 L183.1 368.4 L201.3 375.2 L237.5 380.6 L310.0 492.7 L455.0 660.0 L745.0 488.7" stroke="var(--text)" stroke-width="4" fill="none"/><circle cx="165" cy="368.4044499999998" r="5" fill="var(--text)"/><circle cx="183.125" cy="368.4044499999998" r="5" fill="var(--text)"/><circle cx="201.25" cy="375.20625" r="5" fill="var(--text)"/><circle cx="237.5" cy="380.61645" r="5" fill="var(--text)"/><circle cx="310" cy="492.7183499999999" r="5" fill="var(--text)"/><circle cx="455" cy="660.0227500000001" r="5" fill="var(--text)"/><circle cx="745" cy="488.68909999999994" r="5" fill="var(--text)"/><path d="M165.0 368.4 L183.1 368.4 L201.3 368.4 L237.5 368.4 L310.0 368.4 L455.0 368.4 L745.0 368.4" stroke="var(--muted)" stroke-width="4" fill="none" stroke-dasharray="13 8"/><rect x="160" y="363.4044499999998" width="10" height="10" fill="var(--muted)"/><rect x="178.125" y="363.4044499999998" width="10" height="10" fill="var(--muted)"/><rect x="196.25" y="363.4044499999998" width="10" height="10" fill="var(--muted)"/><rect x="232.5" y="363.4044499999998" width="10" height="10" fill="var(--muted)"/><rect x="305" y="363.4044499999998" width="10" height="10" fill="var(--muted)"/><rect x="450" y="363.4044499999998" width="10" height="10" fill="var(--muted)"/><rect x="740" y="363.4044499999998" width="10" height="10" fill="var(--muted)"/><path d="M165.0 368.4 L183.1 368.4 L201.3 369.8 L237.5 372.6 L310.0 375.0 L455.0 444.6 L745.0 478.9" stroke="var(--icon)" stroke-width="4" fill="none" stroke-dasharray="4 8"/><path d="M165 362.4044499999998 l6 6 -6 6 -6 -6z" fill="var(--icon)"/><path d="M183.125 362.4044499999998 l6 6 -6 6 -6 -6z" fill="var(--icon)"/><path d="M201.25 363.7648100000002 l6 6 -6 6 -6 -6z" fill="var(--icon)"/><path d="M237.5 366.6190100000001 l6 6 -6 6 -6 -6z" fill="var(--icon)"/><path d="M310 368.95171500000015 l6 6 -6 6 -6 -6z" fill="var(--icon)"/><path d="M455 438.6460250000002 l6 6 -6 6 -6 -6z" fill="var(--icon)"/><path d="M745 472.924825 l6 6 -6 6 -6 -6z" fill="var(--icon)"/><text x="455" y="790" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="middle">Censoring interval width (hours)</text><path d="M78 258 h35" stroke="var(--text)" stroke-width="4"/><text x="122" y="265" font-size="20" font-weight="500" fill="var(--muted)" text-anchor="start">Earliest</text><path d="M313 258 h35" stroke="var(--muted)" stroke-width="4" stroke-dasharray="13 8"/><text x="357" y="265" font-size="20" font-weight="500" fill="var(--muted)" text-anchor="start">Latest</text><path d="M548 258 h35" stroke="var(--icon)" stroke-width="4" stroke-dasharray="4 8"/><text x="592" y="265" font-size="20" font-weight="500" fill="var(--muted)" text-anchor="start">Sampled mean</text><text x="836" y="190" font-size="30" font-weight="650" fill="var(--text)" text-anchor="start">B / Mean scenario P&amp;L range</text><text x="836" y="224" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Within-seed max minus min · dollars</text><path d="M920 720 H1505" stroke="var(--border)" fill="none"/><text x="908" y="727" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">0</text><path d="M920 623.1818181818182 H1505" stroke="var(--border)" fill="none"/><text x="908" y="630.1818181818182" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">50</text><path d="M920 526.3636363636364 H1505" stroke="var(--border)" fill="none"/><text x="908" y="533.3636363636364" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">100</text><path d="M920 429.54545454545456 H1505" stroke="var(--border)" fill="none"/><text x="908" y="436.54545454545456" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">150</text><path d="M920 332.72727272727275 H1505" stroke="var(--border)" fill="none"/><text x="908" y="339.72727272727275" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="end">200</text><rect x="952" y="717.9571363636363" width="38" height="2.042863636363677" rx="3" fill="var(--text)"/><text x="971" y="708.9571363636363" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">1.1</text><rect x="996" y="644.0364545454546" width="38" height="75.9635454545454" rx="3" fill="var(--muted)"/><text x="1015" y="635.0364545454546" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">39.2</text><rect x="1040" y="629.8274181818182" width="38" height="90.17258181818181" rx="3" fill="var(--subtle)"/><text x="1059" y="620.8274181818182" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">46.6</text><text x="1017" y="753" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">2h</text><rect x="1142" y="423.1728818181818" width="38" height="296.8271181818182" rx="3" fill="var(--text)"/><text x="1161" y="414.1728818181818" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">153.3</text><rect x="1186" y="549.6019363636364" width="38" height="170.39806363636364" rx="3" fill="var(--muted)"/><text x="1205" y="540.6019363636364" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">88.0</text><rect x="1230" y="614.8109181818181" width="38" height="105.18908181818188" rx="3" fill="var(--subtle)"/><text x="1249" y="605.8109181818181" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">54.3</text><text x="1207" y="753" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">4h</text><rect x="1332" y="383.86469999999997" width="38" height="336.13530000000003" rx="3" fill="var(--text)"/><text x="1351" y="374.86469999999997" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">173.6</text><rect x="1376" y="517.3576090909091" width="38" height="202.64239090909086" rx="3" fill="var(--muted)"/><text x="1395" y="508.35760909090914" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">104.7</text><rect x="1420" y="333.1242272727273" width="38" height="386.8757727272727" rx="3" fill="var(--subtle)"/><text x="1439" y="324.1242272727273" font-size="17" font-weight="500" fill="var(--text)" text-anchor="middle">199.8</text><text x="1397" y="753" font-size="20" font-weight="400" fill="var(--muted)" text-anchor="middle">8h</text><path d="M920 294 V720 H1505" stroke="var(--line)" stroke-width="2" fill="none"/><rect x="836" y="248" width="18" height="18" rx="2" fill="var(--text)"/><text x="863" y="265" font-size="20" font-weight="500" fill="var(--muted)" text-anchor="start">Optimistic</text><rect x="1066" y="248" width="18" height="18" rx="2" fill="var(--muted)"/><text x="1093" y="265" font-size="20" font-weight="500" fill="var(--muted)" text-anchor="start">Central</text><rect x="1296" y="248" width="18" height="18" rx="2" fill="var(--subtle)"/><text x="1323" y="265" font-size="20" font-weight="500" fill="var(--muted)" text-anchor="start">Pessimistic</text><text x="1210" y="790" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="middle">Censoring interval width</text><rect x="48" y="878" width="1504" height="132" rx="22" fill="var(--lane)" stroke="var(--border)" stroke-width="2"/><text x="80" y="918" font-size="29" font-weight="650" fill="var(--text)" text-anchor="start">Negative result: earliest cutoff is not a worst-case P&amp;L bound.</text><text x="80" y="954" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Expiry, blocked entries and shared fill draws change the endogenous action path.</text><text x="80" y="986" font-size="22" font-weight="400" fill="var(--muted)" text-anchor="start">Scenario extrema are not identified risk bounds; uniform sampling is an assumption.</text><text x="48" y="1058" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Source: settlement_bounds_study.json (10 fill seeds, 10 sampled settlement seeds per cell).</text><text x="48" y="1090" font-size="21" font-weight="400" fill="var(--muted)" text-anchor="start">Synthetic diagnostics only · unverified fee and fill assumptions · not market evidence or an independent replication.</text>"""
    return 1600, 1130, body, 'Cutoff uncertainty and inventory outcomes', 'Two charts from the recorded synthetic settlement sensitivity study. Central execution mean P&L and within-seed scenario ranges; the earliest cutoff is not a worst-case bound.'

DIAGRAMS.update({'autonomous-development-system': autonomous_development_system, 'cutoff-sensitivity': cutoff_sensitivity})


def render_all():
    out = {}
    for name, fn in DIAGRAMS.items():
        w, h, body, title, desc = fn()
        for theme, suffix in (('auto', ''), ('light', '.light'), ('dark', '.dark')):
            out[f'{name}{suffix}.svg'] = document(w, h, body, theme, title, desc)
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--check', action='store_true', help='Fail if committed SVGs differ from the source')
    args = p.parse_args(argv)
    stale = []
    for fname, svg in render_all().items():
        path = HERE / fname
        if args.check:
            if not path.exists() or path.read_text(encoding='utf-8') != svg:
                stale.append(fname)
        else:
            path.write_text(svg, encoding='utf-8')
            print(f'wrote {path.relative_to(HERE.parents[2])}')
    if stale:
        print('Stale diagrams (run docs/assets/diagrams/build.py):', ', '.join(stale))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
