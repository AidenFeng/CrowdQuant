"""Reproducible research charts as SVG, standard library only (docs/visual_design.md).

Every figure is rebuilt from a results file by the study script that produced it, in
three variants: ``<name>.svg`` (follows prefers-color-scheme), ``<name>.light.svg`` and
``<name>.dark.svg``. PNGs come from ``docs/assets/diagrams/export_png.sh <dir>``.

Rules enforced here:
- neutral palette from the design tokens; series differ by gray level, dash pattern and
  marker, never by hue; status colors are not used for data;
- every figure states its evidence class in the footer, and synthetic figures say that
  they are not market evidence;
- titles and labels must fit (a rough width estimate raises ``ChartError``).
"""
from dataclasses import dataclass, field
from html import escape
from math import ceil, floor, isfinite, log10
from pathlib import Path

FONT = 'Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif'
THEMES = {
    'light': {'bg': '#FAFAFA', 'card': '#FFFFFF', 'border': '#E4E4E7', 'lane': '#F4F4F5', 'text': '#18181B',
              'muted': '#71717A', 'subtle': '#A1A1AA', 'icon': '#3F3F46', 'line': '#A1A1AA'},
    'dark': {'bg': '#0C0C0E', 'card': '#18181B', 'border': '#2E2E34', 'lane': '#131316', 'text': '#F4F4F5',
             'muted': '#A1A1AA', 'subtle': '#71717A', 'icon': '#D4D4D8', 'line': '#5B5B63'},
}
# (stroke token, dash pattern, marker) per series index.
STYLES = (('text', '', 'circle'), ('muted', '12 7', 'square'), ('icon', '3 7', 'diamond'),
          ('subtle', '16 6 3 6', 'triangle'), ('muted', '', 'none'), ('subtle', '', 'none'))
EVIDENCE = {
    'synthetic': 'Synthetic diagnostic · generated data under stated assumptions · not market evidence',
    'analytical': 'Analytical model · stated assumptions · not market evidence',
    'empirical': 'Empirical · see the data permission and provenance record',
}
W = 1600
MAX_HEIGHT = 2400          # headless Chrome export clips taller pages


class ChartError(ValueError):
    pass


def _fits(text, size, width):
    if len(text) * size * 0.56 > width:
        raise ChartError(f'text does not fit ({len(text)} chars at {size}px in {width}px): {text[:60]}')


def _t(x, y, s, size=20, weight=400, fill='muted', anchor='start', extra=''):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" fill="var(--{fill})" '
            f'text-anchor="{anchor}"{extra}>{escape(str(s))}</text>')


def nice_ticks(lo, hi, n=5):
    """Round tick values covering [lo, hi]."""
    if not (isfinite(lo) and isfinite(hi)):
        raise ChartError('non-finite axis range')
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    raw = (hi - lo) / n
    mag = 10 ** floor(log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start, stop = floor(lo / step) * step, ceil(hi / step) * step
    k = round((stop - start) / step)
    return [round(start + i * step, 10) for i in range(k + 1)]


def _fmt(v):
    if abs(v) >= 1000:
        return f'{v:,.0f}'
    if v == int(v):
        return str(int(v))
    return f'{v:.2f}'.rstrip('0').rstrip('.') if abs(v) < 10 else f'{v:.1f}'


@dataclass
class Series:
    label: str
    x: list
    y: list
    band: tuple | None = None          # (lower list, upper list): an interval, drawn as a shaded area
    style: int | None = None
    markers: bool = True


@dataclass
class Panel:
    title: str
    subtitle: str = ''
    xlabel: str = ''
    ylabel: str = ''
    kind: str = 'line'                 # 'line', 'bars' or 'heatmap'
    series: list = field(default_factory=list)
    # bars: categories (group labels) and series values per category
    categories: list = field(default_factory=list)
    # heatmap: z[row][col] with row and column labels
    z: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    cols: list = field(default_factory=list)
    zlabel: str = ''
    hlines: list = field(default_factory=list)     # (y, label)
    vlines: list = field(default_factory=list)     # (x, label)
    ylim: tuple | None = None
    xlim: tuple | None = None
    value_labels: bool = False


@dataclass
class Figure:
    name: str
    title: str
    subtitle: str
    panels: list
    evidence: str
    source: str
    notes: list = field(default_factory=list)
    columns: int = 2
    panel_height: int = 620

    def __post_init__(self):
        if self.evidence not in EVIDENCE:
            raise ChartError(f'evidence must be one of {sorted(EVIDENCE)}')
        if not self.panels:
            raise ChartError('a figure needs at least one panel')


def _frame(x0, y0, w, h, xs, ys, xl, yl):
    out = []
    for v in ys:
        y = y0 + h - (v - ys[0]) / (ys[-1] - ys[0]) * h
        out.append(f'<path d="M{x0} {y:.1f} H{x0 + w}" stroke="var(--border)" stroke-width="1.5"/>')
        out.append(_t(x0 - 12, y + 7, _fmt(v), 19, anchor='end'))
    for v in xs:
        x = x0 + (v - xs[0]) / (xs[-1] - xs[0]) * w
        out.append(_t(x, y0 + h + 30, _fmt(v), 19, anchor='middle'))
    out.append(f'<path d="M{x0} {y0} V{y0 + h} H{x0 + w}" stroke="var(--line)" stroke-width="2" fill="none"/>')
    if xl:
        out.append(_t(x0 + w / 2, y0 + h + 64, xl, 20, anchor='middle'))
    if yl:
        out.append(_t(x0 - 78, y0 + h / 2, yl, 20, anchor='middle',
                      extra=f' transform="rotate(-90 {x0 - 78} {y0 + h / 2:.1f})"'))
    return out


def _marker(kind, x, y, fill):
    if kind == 'circle':
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.5" fill="var(--{fill})"/>'
    if kind == 'square':
        return f'<rect x="{x - 5:.1f}" y="{y - 5:.1f}" width="10" height="10" fill="var(--{fill})"/>'
    if kind == 'diamond':
        return f'<path d="M{x:.1f} {y - 6.5:.1f} l6.5 6.5 -6.5 6.5 -6.5 -6.5z" fill="var(--{fill})"/>'
    if kind == 'triangle':
        return f'<path d="M{x:.1f} {y - 6.5:.1f} l6.5 11 h-13z" fill="var(--{fill})"/>'
    return ''


def _legend(x, y, w, items):
    """items: (label, style index, kind) laid out in up to three columns."""
    out, col_w = [], w / min(3, max(1, len(items)))
    for i, (label, si, kind) in enumerate(items):
        cx, cy = x + (i % 3) * col_w, y + (i // 3) * 30
        stroke, dash, marker = STYLES[si % len(STYLES)]
        _fits(label, 19, col_w - 60)
        if kind == 'bar':
            out.append(f'<rect x="{cx}" y="{cy - 14}" width="18" height="18" rx="2" fill="var(--{stroke})"/>')
        else:
            d = f' stroke-dasharray="{dash}"' if dash else ''
            out.append(f'<path d="M{cx} {cy - 5} h38" stroke="var(--{stroke})" stroke-width="4"{d}/>')
        out.append(_t(cx + 48, cy + 2, label, 19, 500))
    return out, 30 * ceil(len(items) / 3)


def _line_panel(p, x0, y0, w, h):
    out = []
    if not p.series:
        raise ChartError(f'panel {p.title!r} has no series')
    for s in p.series:
        if not (len(s.x) == len(s.y) and s.x):
            raise ChartError(f'series {s.label!r}: x and y lengths differ or are empty')
    allx = [v for s in p.series for v in s.x]
    ally = [v for s in p.series for v in s.y if v is not None]
    for s in p.series:
        if s.band:
            ally += [v for v in s.band[0] + s.band[1] if v is not None]
    ally += [v for v, _ in p.hlines]
    xs = nice_ticks(*(p.xlim or (min(allx), max(allx))))
    ys = nice_ticks(*(p.ylim or (min(ally), max(ally))))
    X = lambda v: x0 + (v - xs[0]) / (xs[-1] - xs[0]) * w
    Y = lambda v: y0 + h - (v - ys[0]) / (ys[-1] - ys[0]) * h
    out += _frame(x0, y0, w, h, xs, ys, p.xlabel, p.ylabel)
    for i, s in enumerate(p.series):
        if s.band:
            lo, hi = s.band
            ok = [(a, l, u) for a, l, u in zip(s.x, lo, hi) if l is not None and u is not None]
            if len(ok) < 2:
                continue
            pts = [(X(a), Y(u)) for a, _, u in ok] + [(X(a), Y(l)) for a, l, _ in reversed(ok)]
            si = i if s.style is None else s.style
            out.append('<path d="M' + ' L'.join(f'{a:.1f} {b:.1f}' for a, b in pts) + 'Z" '
                       f'fill="var(--{STYLES[si % len(STYLES)][0]})" fill-opacity="0.12" stroke="none"/>')
    for v, label in p.hlines:
        out.append(f'<path d="M{x0} {Y(v):.1f} H{x0 + w}" stroke="var(--subtle)" stroke-width="2" '
                   f'stroke-dasharray="2 6"/>')
        out.append(_t(x0 + w - 6, Y(v) - 8, label, 17, anchor='end'))
    for v, label in p.vlines:
        out.append(f'<path d="M{X(v):.1f} {y0} V{y0 + h}" stroke="var(--subtle)" stroke-width="2" '
                   f'stroke-dasharray="2 6"/>')
        out.append(_t(X(v) + 8, y0 + 22, label, 17))
    for i, s in enumerate(p.series):
        stroke, dash, marker = STYLES[(i if s.style is None else s.style) % len(STYLES)]
        segs, cur = [], []
        for a, b in zip(s.x, s.y):
            if b is None:
                segs, cur = segs + [cur] if cur else segs, []
            else:
                cur.append((X(a), Y(b)))
        segs += [cur] if cur else []
        d = f' stroke-dasharray="{dash}"' if dash else ''
        for seg in segs:
            out.append('<path d="M' + ' L'.join(f'{a:.1f} {b:.1f}' for a, b in seg) +
                       f'" stroke="var(--{stroke})" stroke-width="4" fill="none" stroke-linejoin="round"{d}/>')
            if s.markers and len(seg) <= 40:
                out += [_marker(marker, a, b, stroke) for a, b in seg]
    return out


def _bar_panel(p, x0, y0, w, h):
    out = []
    n_cat, n_ser = len(p.categories), len(p.series)
    if not n_cat or not n_ser or any(len(s.y) != n_cat for s in p.series):
        raise ChartError(f'panel {p.title!r}: every series needs one value per category')
    vals = [v for s in p.series for v in s.y] + [0]
    ys = nice_ticks(*(p.ylim or (min(vals), max(vals))))
    Y = lambda v: y0 + h - (v - ys[0]) / (ys[-1] - ys[0]) * h
    for v in ys:
        out.append(f'<path d="M{x0} {Y(v):.1f} H{x0 + w}" stroke="var(--border)" stroke-width="1.5"/>')
        out.append(_t(x0 - 12, Y(v) + 7, _fmt(v), 19, anchor='end'))
    gw = w / n_cat
    bw = min(56, gw * 0.8 / n_ser)
    for c, cat in enumerate(p.categories):
        gx = x0 + c * gw + (gw - bw * n_ser - 6 * (n_ser - 1)) / 2
        _fits(str(cat), 19, gw - 8)
        out.append(_t(x0 + c * gw + gw / 2, y0 + h + 30, cat, 19, anchor='middle'))
        for i, s in enumerate(p.series):
            v = s.y[c]
            top, base = Y(max(v, 0)), Y(min(v, 0))
            bx = gx + i * (bw + 6)
            out.append(f'<rect x="{bx:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{max(base - top, 1.5):.1f}" '
                       f'rx="3" fill="var(--{STYLES[(i if s.style is None else s.style) % len(STYLES)][0]})"/>')
            if p.value_labels:
                if v >= 0:
                    out.append(_t(bx + bw / 2, top - 9, _fmt(round(v, 1)), 16, 500, 'text', 'middle'))
                else:                          # inside the bar, below the zero line, clear of category labels
                    out.append(_t(bx + bw / 2, Y(0) + 22, _fmt(round(v, 1)), 16, 600, 'bg', 'middle'))
    out.append(f'<path d="M{x0} {y0} V{y0 + h} M{x0} {Y(0):.1f} H{x0 + w}" stroke="var(--line)" stroke-width="2" '
               f'fill="none"/>')
    if p.xlabel:
        out.append(_t(x0 + w / 2, y0 + h + 64, p.xlabel, 20, anchor='middle'))
    if p.ylabel:
        out.append(_t(x0 - 78, y0 + h / 2, p.ylabel, 20, anchor='middle',
                      extra=f' transform="rotate(-90 {x0 - 78} {y0 + h / 2:.1f})"'))
    return out


def _heat_panel(p, x0, y0, w, h):
    out = []
    if not p.z or len(p.z) != len(p.rows) or any(len(r) != len(p.cols) for r in p.z):
        raise ChartError(f'panel {p.title!r}: z must be rows x cols')
    flat = [v for r in p.z for v in r if v is not None]
    lo, hi = (p.ylim or (min(flat), max(flat)))
    cw, ch = w / len(p.cols), h / len(p.rows)
    for i, row in enumerate(p.z):
        for j, v in enumerate(row):
            x, y = x0 + j * cw, y0 + i * ch
            if v is None:
                out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cw:.1f}" height="{ch:.1f}" fill="var(--lane)"/>')
                continue
            a = 0.06 + 0.86 * ((v - lo) / (hi - lo) if hi > lo else 0.5)
            out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cw + .5:.1f}" height="{ch + .5:.1f}" '
                       f'fill="var(--text)" fill-opacity="{a:.3f}"/>')
    step_r = max(1, len(p.rows) // 8)
    for i, r in enumerate(p.rows):
        if i % step_r == 0:
            out.append(_t(x0 - 12, y0 + (i + .5) * ch + 7, r, 18, anchor='end'))
    step_c = max(1, len(p.cols) // 8)
    for j, c in enumerate(p.cols):
        if j % step_c == 0:
            out.append(_t(x0 + (j + .5) * cw, y0 + h + 30, c, 18, anchor='middle'))
    out.append(f'<rect x="{x0}" y="{y0}" width="{w}" height="{h}" fill="none" stroke="var(--line)" '
               f'stroke-width="2"/>')
    # scale bar
    sx, sy = x0 + w - 260, y0 - 34
    for k in range(10):
        out.append(f'<rect x="{sx + k * 20}" y="{sy}" width="20" height="14" fill="var(--text)" '
                   f'fill-opacity="{0.06 + 0.86 * k / 9:.3f}"/>')
    out.append(_t(sx - 8, sy + 13, _fmt(round(lo, 2)), 17, anchor='end'))
    out.append(_t(sx + 208, sy + 13, f'{_fmt(round(hi, 2))} {p.zlabel}'.strip(), 17))
    if p.xlabel:
        out.append(_t(x0 + w / 2, y0 + h + 64, p.xlabel, 20, anchor='middle'))
    if p.ylabel:
        out.append(_t(x0 - 78, y0 + h / 2, p.ylabel, 20, anchor='middle',
                      extra=f' transform="rotate(-90 {x0 - 78} {y0 + h / 2:.1f})"'))
    return out


def render(fig, theme='auto'):
    """SVG text for ``fig`` in theme 'auto', 'light' or 'dark'."""
    _fits(fig.title, 36, W - 96)
    _fits(fig.subtitle, 22, W - 96)
    cols = min(fig.columns, len(fig.panels))
    rows = ceil(len(fig.panels) / cols)
    gap = 24
    pw = (W - 96 - gap * (cols - 1)) / cols
    ph = fig.panel_height
    body = [_t(48, 64, fig.title, 36, 650, 'text'), _t(48, 103, fig.subtitle, 22)]
    for k, p in enumerate(fig.panels):
        px, py = 48 + (k % cols) * (pw + gap), 140 + (k // cols) * (ph + gap)
        body.append(f'<rect x="{px:.1f}" y="{py}" width="{pw:.1f}" height="{ph}" rx="22" fill="var(--card)" '
                    f'stroke="var(--border)" stroke-width="2"/>')
        _fits(p.title, 28, pw - 56)
        body.append(_t(px + 28, py + 46, p.title, 28, 650, 'text'))
        if p.subtitle:
            _fits(p.subtitle, 20, pw - 56)
            body.append(_t(px + 28, py + 78, p.subtitle, 20))
        top = py + 104
        if p.kind in ('line', 'bars') and len(p.series) > 1 or p.kind == 'line' and p.series:
            items = [(s.label, i if s.style is None else s.style, 'bar' if p.kind == 'bars' else 'line')
                     for i, s in enumerate(p.series)]
            leg, lh = _legend(px + 28, top + 4, pw - 56, items)
            body += leg
            top += lh + 22
        if p.kind == 'heatmap':
            top += 30
        x0 = px + 120
        w = pw - 120 - 34
        h = py + ph - top - (96 if (p.xlabel or p.kind != 'heatmap') else 60)
        fn = {'line': _line_panel, 'bars': _bar_panel, 'heatmap': _heat_panel}.get(p.kind)
        if fn is None:
            raise ChartError(f'unknown panel kind {p.kind!r}')
        body += fn(p, x0, top + 10, w, h - 10)
    y = 140 + rows * (ph + gap) + 12
    for n in fig.notes:
        _fits(n, 21, W - 96)
        body.append(_t(48, y + 22, n, 21))
        y += 34
    for line in (f'Source: {fig.source}', EVIDENCE[fig.evidence]):
        _fits(line, 20, W - 96)
        body.append(_t(48, y + 26, line, 20, fill='subtle' if line.startswith('Source') else 'muted'))
        y += 32
    height = int(y + 36)
    if height > MAX_HEIGHT:
        raise ChartError(f'figure is {height}px tall; headless PNG export clips above {MAX_HEIGHT}px. '
                         'Use fewer panels or two columns.')
    def block(t):
        return ';'.join(f'--{k}:{v}' for k, v in THEMES[t].items())
    style = (f'svg{{{block("light")}}}@media (prefers-color-scheme: dark){{svg{{{block("dark")}}}}}'
             if theme == 'auto' else f'svg{{{block(theme)}}}')
    desc = f'{fig.subtitle}. {EVIDENCE[fig.evidence]}. Source: {fig.source}.'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" viewBox="0 0 {W} {height}" '
            f'role="img" aria-labelledby="t d" font-family="{FONT}">\n<title id="t">{escape(fig.title)}</title>\n'
            f'<desc id="d">{escape(desc)}</desc>\n<style>{style}</style>\n'
            f'<rect width="{W}" height="{height}" fill="var(--bg)"/>\n' + '\n'.join(body) + '\n</svg>\n')


def write(fig, outdir):
    """Write the three SVG variants; returns their paths. PNGs: export_png.sh <outdir>."""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    paths = []
    for theme, suffix in (('auto', ''), ('light', '.light'), ('dark', '.dark')):
        path = outdir / f'{fig.name}{suffix}.svg'
        path.write_text(render(fig, theme))
        paths.append(path)
    return paths
