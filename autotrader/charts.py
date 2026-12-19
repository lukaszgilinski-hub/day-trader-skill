"""Self-contained SVG candlestick chart with entry / stop / target / exit lines (no JavaScript)."""

import html


def _parse_bars(bars):
    out = []
    for b in bars or []:
        try:
            out.append({"t": str(b["t"]), "o": float(b["o"]), "h": float(b["h"]), "l": float(b["l"]),
                        "c": float(b["c"]), "v": float(b.get("v") or 0)})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def candles_svg(bars, levels=(), marks=(), width=900, height=320, label_time=None):
    """bars: [{t,o,h,l,c,v}] (Alpaca). levels: [(price, label, css_color)]. marks: [(bar_time_prefix, price, label, color)].
    label_time: function(t_string) -> 'HH:MM' for the x axis."""
    bars = _parse_bars(bars)
    levels = [(float(p), l, c) for p, l, c in levels if p is not None]
    if not bars:
        return '<div class="empty">Brak świec do pokazania.</div>'
    pad_l, pad_r, pad_t, pad_b = 8, 64, 12, 22
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    lo = min(min(b["l"] for b in bars), *[p for p, _, _ in levels] or [10 ** 9])
    hi = max(max(b["h"] for b in bars), *[p for p, _, _ in levels] or [0])
    span = (hi - lo) or 1.0
    lo, hi = lo - span * 0.04, hi + span * 0.04
    n = len(bars)
    step = w / max(n, 1)
    bw = max(1.0, step * 0.62)

    def y(p):
        return pad_t + (hi - p) / (hi - lo) * h

    parts = ['<svg viewBox="0 0 %d %d" class="chart" xmlns="http://www.w3.org/2000/svg">' % (width, height)]
    for i in range(5):
        p = lo + (hi - lo) * i / 4
        parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/>' % (pad_l, pad_l + w, y(p), y(p)))
        parts.append('<text x="%d" y="%.1f" class="ax">%.2f</text>' % (pad_l + w + 6, y(p) + 4, p))
    for i, b in enumerate(bars):
        x = pad_l + i * step + step / 2
        up = b["c"] >= b["o"]
        cls = "up" if up else "dn"
        parts.append('<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" class="wick %s"/>' % (x, x, y(b["h"]), y(b["l"]), cls))
        top, bot = y(max(b["o"], b["c"])), y(min(b["o"], b["c"]))
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" class="body %s"><title>%s O %.2f H %.2f L %.2f C %.2f</title></rect>'
                     % (x - bw / 2, top, bw, max(1.0, bot - top), cls, html.escape(b["t"]), b["o"], b["h"], b["l"], b["c"]))
        if label_time and i % max(1, n // 8) == 0:
            parts.append('<text x="%.1f" y="%d" class="ax" text-anchor="middle">%s</text>'
                         % (x, height - 6, html.escape(label_time(b["t"]))))
    for p, lab, col in levels:
        if p is None:
            continue
        parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" class="lvl"/>' % (pad_l, pad_l + w, y(p), y(p), col))
        parts.append('<text x="%d" y="%.1f" fill="%s" class="lvlt" text-anchor="end">%s %.2f</text>'
                     % (pad_l + w - 4, y(p) - 4, col, html.escape(lab), p))
    for tprefix, p, lab, col in marks:
        idx = next((i for i, b in enumerate(bars) if b["t"] >= tprefix), None)
        if idx is None or p is None:
            continue
        x = pad_l + idx * step + step / 2
        parts.append('<circle cx="%.1f" cy="%.1f" r="6" fill="%s" class="mark"><title>%s %.2f</title></circle>'
                     % (x, y(p), col, html.escape(lab), p))
        parts.append('<text x="%.1f" y="%.1f" fill="%s" class="lvlt" text-anchor="middle">%s</text>' % (x, y(p) - 10, col, html.escape(lab)))
    parts.append("</svg>")
    return "".join(parts)


def line_svg(points, width=900, height=200, label=None):
    """points: [(x_label, value)] -> a simple line chart (equity curve)."""
    pts = [(a, float(b)) for a, b in points if b is not None]
    if len(pts) < 2:
        return '<div class="empty">Za mało danych na wykres.</div>'
    pad_l, pad_r, pad_t, pad_b = 8, 74, 12, 22
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    span = (hi - lo) or max(1.0, abs(hi) * 0.001)
    lo, hi = lo - span * 0.1, hi + span * 0.1

    def xy(i, v):
        return pad_l + i * w / (len(pts) - 1), pad_t + (hi - v) / (hi - lo) * h
    parts = ['<svg viewBox="0 0 %d %d" class="chart" xmlns="http://www.w3.org/2000/svg">' % (width, height)]
    for i in range(4):
        v = lo + (hi - lo) * i / 3
        parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/>' % (pad_l, pad_l + w, xy(0, v)[1], xy(0, v)[1]))
        parts.append('<text x="%d" y="%.1f" class="ax">%.0f</text>' % (pad_l + w + 6, xy(0, v)[1] + 4, v))
    path = " ".join("%s%.1f,%.1f" % ("M" if i == 0 else "L", *xy(i, v)) for i, (_, v) in enumerate(pts))
    parts.append('<path d="%s" fill="none" stroke="#60a5fa" stroke-width="2"/>' % path)
    for i, (a, v) in enumerate(pts):
        if i % max(1, len(pts) // 8) == 0 or i == len(pts) - 1:
            x, _ = xy(i, v)
            parts.append('<text x="%.1f" y="%d" class="ax" text-anchor="middle">%s</text>' % (x, height - 6, html.escape(str(a))))
    parts.append("</svg>")
    return "".join(parts)


CSS = """
:root{--bg:#0b1020;--card:#131a2e;--ink:#e6e9f2;--mut:#8b93a7;--line:#222b45;--up:#10b981;--dn:#ef4444;--acc:#60a5fa}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:1000px;margin:0 auto;padding:24px 16px}h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 10px}
.mut{color:var(--mut)}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;margin:12px 0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}.tile{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px}
.tile b{display:block;font-size:22px}.pos{color:var(--up)}.neg{color:var(--dn)}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}th{color:var(--mut);font-weight:600}
.chart{width:100%;height:auto;background:#0e1428;border-radius:8px}.grid{stroke:#1c2440}.ax{fill:#7d869c;font-size:11px}
.wick{stroke-width:1}.wick.up{stroke:var(--up)}.wick.dn{stroke:var(--dn)}.body.up{fill:var(--up)}.body.dn{fill:var(--dn)}
.lvl{stroke-width:1.4;stroke-dasharray:6 4}.lvlt{font-size:11px;font-weight:600;paint-order:stroke;stroke:#0e1428;stroke-width:4px}.mark{stroke:#fff;stroke-width:1.5}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;background:#1f2a48}.empty{color:var(--mut);padding:20px}
"""
