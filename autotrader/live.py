"""Live page on the laptop: http://127.0.0.1:8765/ (reports/live.html, refreshes every 30 s).

Only bound to 127.0.0.1, so nothing outside the laptop can open it. The same
server also serves the evening reports (http://127.0.0.1:8765/latest.html)."""

import functools
import html
import http.server
import os
import threading

from . import clock
from .charts import CSS, candles_svg
from .report import ny_label

PORT = 8765


def _e(x):
    return html.escape("" if x is None else str(x))


class LivePage:
    def __init__(self, settings, port=PORT):
        self.s = settings
        self.port = port
        self._bars = {}          # symbol -> (fetched_at, bars)
        self._loading = set()
        self.server = None

    def start(self):
        os.makedirs(self.s.reports_dir, exist_ok=True)
        handler = functools.partial(_QuietHandler, directory=self.s.reports_dir)
        try:
            self.server = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        except OSError as e:
            return "podgląd na żywo nie wystartował (port %s): %s" % (self.port, e)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return "podgląd na żywo: http://127.0.0.1:%s/" % self.port

    def stop(self):
        if self.server:
            self.server.shutdown()

    def bars_for(self, engine, sym, ny, now_utc):
        """The candles known so far. New ones load in the background, so a slow data API can never hold
        up the trading loop; they show up on the next refresh."""
        got = self._bars.get(sym)
        if (not got or (now_utc - got[0]).total_seconds() >= 55) and sym not in self._loading:
            self._loading.add(sym)
            threading.Thread(target=self._load, args=(engine, sym, ny, now_utc), daemon=True).start()
        return got[1] if got else []

    def _load(self, engine, sym, ny, now_utc):
        got = self._bars.get(sym)
        start = clock.ny_to_utc(clock.at(ny.date(), "09:30")).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            bars = engine.a.bars(sym, start, now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"))
        except Exception:  # noqa: BLE001
            bars = got[1] if got else []
        self._bars[sym] = (now_utc, bars)
        self._loading.discard(sym)

    def __call__(self, engine, ny, now_utc):
        st = engine.state
        pos = st.get("known_positions") or {}
        traded = [k for k, v in st["entered"].items() if v.get("order_id")]
        shown = list(pos) or traded[-1:]             # every open position, else the last trade
        out = ['<!doctype html><html lang="pl"><head><meta charset="utf-8"><meta http-equiv="refresh" content="30">'
               '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Day Trader · na żywo</title>'
               '<style>%s</style></head><body><main>' % CSS]
        title = self.s.auto.get("name", "Day Trader")
        out.append('<h1>' + _e(title) + ' · na żywo · %s</h1><div class="mut">Polska %s · Nowy Jork %s · odświeża się co 30 s · konto paper</div>'
                   % (_e(ny.date()), _e(clock.pl(now_utc)), _e(ny.strftime("%H:%M"))))
        pnl = st.get("day_pnl")
        out.append('<div class="tiles">')
        for lab, val in (("Wynik dnia", ("%+.2f $" % pnl) if pnl is not None else "–"),
                         ("Trade'y dziś", str(len(traded))),
                         ("Otwarte pozycje", ", ".join("%s (%s)" % kv for kv in pos.items()) or "brak"),
                         ("Stan", st.get("halted") or st.get("entries_status") or "czeka")):
            out.append('<div class="tile"><span class="mut">%s</span><b>%s</b></div>' % (lab, _e(val)))
        out.append("</div>")
        for focus in shown:
            rec = st["entered"].get(focus) or {}
            plan = rec.get("plan") or {}
            orr = plan.get("opening_range") or {}
            bars = self.bars_for(engine, focus, ny, now_utc)
            sim = rec.get("sim") or {}
            out.append('<h2>%s</h2><div class="card"><div class="mut">Wejście %s · stop %s · cel %s · symulacja: cel %s%%, '
                       'stop %s%%</div>%s</div>' % (
                           _e(focus), _e(plan.get("entry")), _e(plan.get("stop")), _e(plan.get("target")),
                           _e(round(100 * (sim.get("p_target") or 0))), _e(round(100 * (sim.get("p_stop") or 0))),
                           candles_svg(bars, [(plan.get("target"), "cel", "#10b981"), (plan.get("stop"), "stop", "#ef4444"),
                                              (plan.get("entry"), "wejście", "#60a5fa"),
                                              (orr.get("high"), "szczyt zakresu", "#a78bfa")], label_time=ny_label)))
        out.append("<h2>Ostatnie decyzje</h2><div class=\"card\"><table><tr><th>Nowy Jork</th><th>Spółka</th><th>Etap</th><th>Powód</th></tr>")
        for s in reversed((st.get("skipped") or [])[-25:]):
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % (_e(s.get("at")), _e(s.get("symbol")), _e(s.get("step")), _e(s.get("reason"))))
        out.append('</table></div><p class="mut"><a style="color:#60a5fa" href="latest.html">Ostatni raport dzienny</a></p>'
                   "</main></body></html>")
        path = os.path.join(self.s.reports_dir, "live.html")
        os.makedirs(self.s.reports_dir, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("".join(out))
        os.replace(tmp, path)
        idx = os.path.join(self.s.reports_dir, "index.html")
        if not os.path.exists(idx):
            with open(idx, "w", encoding="utf-8") as fh:
                fh.write('<meta http-equiv="refresh" content="0; url=live.html">')


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass
