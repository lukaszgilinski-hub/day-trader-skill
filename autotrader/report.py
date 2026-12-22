"""Evening report: journal from fills, a replay file per trade, a self-contained HTML page, a Discord summary."""

import datetime
import html
import json
import os

from . import clock, journal, notify
from .charts import CSS, candles_svg, line_svg

REASON = {"target": "cel", "stop": "stop", "flatten": "zamknięcie przed końcem", "overnight": "przez noc",
          "other": "inne"}


def _e(x):
    return html.escape("" if x is None else str(x))


def ny_label(t):
    """Alpaca bar time (UTC ISO) -> 'HH:MM' Polish time."""
    try:
        u = datetime.datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return t[11:16]
    return clock.pl(u)


def _money(x, sign=True):
    if x is None:
        return "–"
    return ("%+.2f $" if sign else "%.2f $") % x


def _qty(q):
    try:
        q = float(q)
    except (TypeError, ValueError):
        return q
    return int(q) if q == int(q) else q


def _cls(x):
    return "" if not x else ("pos" if x > 0 else "neg")


def trade_chart(replay):
    t = replay.get("trade") or {}
    plan = replay.get("plan") or {}
    orr = plan.get("opening_range") or {}
    levels = [(plan.get("target"), "cel", "#10b981"), (plan.get("stop"), "stop", "#ef4444"),
              (plan.get("entry"), "plan wejścia", "#60a5fa"), (orr.get("high"), "szczyt zakresu", "#a78bfa")]
    marks = []
    if t.get("entry_time"):
        marks.append((_bar_prefix(t["entry_time"]), t.get("entry"), "kupno", "#60a5fa"))
    if t.get("exit_time"):
        marks.append((_bar_prefix(t["exit_time"]), t.get("exit"), "wyjście", "#f59e0b"))
    return candles_svg(replay.get("bars"), levels, marks, label_time=ny_label)


def _utc(ts):
    """'2026-10-19T14:15:03.12Z' -> naive UTC datetime."""
    return datetime.datetime.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S")


def _bar_prefix(ts):
    """fill time -> the 5-minute bar start it belongs to, as Alpaca writes bar times (UTC, ...Z)."""
    try:
        u = datetime.datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return ts
    u = u.replace(minute=u.minute - u.minute % 5, second=0)
    return u.strftime("%Y-%m-%dT%H:%M:00Z")


def render(day, trades_today, all_trades, account, history, replays, skipped, state):
    st_all = journal.stats(all_trades)
    st_day = journal.stats(trades_today)
    eq = float(account.get("equity") or 0) if account else None
    out = ['<!doctype html><html lang="pl"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width,initial-scale=1">'
           '<title>Day Trader · %s</title><style>%s</style></head><body><main>' % (_e(day), CSS)]
    out.append('<h1>' + _e((state or {}).get("bot_name") or "Day Trader") + ' · %s</h1><div class="mut">Konto papierowe Alpaca · automat ORB · '
               'tylko trade\'y „czyste” liczą się do statystyk</div>' % _e(day))
    out.append('<h2>Dziś</h2><div class="tiles">')
    for lab, val, c in (("Wynik dnia", _money(st_day["pnl"]), _cls(st_day["pnl"])),
                        ("Trade'y", str(st_day["trades"]), ""),
                        ("Trafione", "%s / %s" % (st_day["wins"], st_day["trades"]), ""),
                        ("Kapitał (paper)", ("{:,.2f} $".format(eq).replace(",", " ")) if eq else "–", "")):
        out.append('<div class="tile"><span class="mut">%s</span><b class="%s">%s</b></div>' % (lab, c, _e(val)))
    out.append('</div><h2>Od początku</h2><div class="tiles">')
    for lab, val, c in (("Wynik", _money(st_all["pnl"]), _cls(st_all["pnl"])),
                        ("Trade'y (czyste)", str(st_all["trades"]), ""),
                        ("Skuteczność", ("%s%%" % st_all["win_rate"]) if st_all["win_rate"] is not None else "–", ""),
                        ("Średnio R", ("%+.2f" % st_all["avg_r"]) if st_all["avg_r"] is not None else "–",
                         _cls(st_all["avg_r"])),
                        ("Poza statystyką", str(st_all["excluded"]), "")):
        out.append('<div class="tile"><span class="mut">%s</span><b class="%s">%s</b></div>' % (lab, c, _e(val)))
    out.append("</div>")

    if history and history.get("equity"):
        pts = [(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%d.%m"), e)
               for ts, e in zip(history.get("timestamp") or [], history["equity"]) if e]
        if len(pts) >= 2:
            out.append('<h2>Kapitał konta paper (dziennie)</h2><div class="card">%s</div>' % line_svg(pts))

    out.append("<h2>Trade'y dnia (odtworzenie)</h2>")
    if not replays:
        out.append('<div class="card mut">Dziś bez transakcji.</div>')
    for rp in replays:
        t = rp.get("trade") or {}
        sim = rp.get("sim") or {}
        plan = rp.get("plan") or {}
        head = "%s · %s szt. · %s → %s · <span class=\"%s\">%s</span> · %s" % (
            _e(rp["symbol"]), _e(_qty(t.get("qty"))), _e(t.get("entry")), _e(t.get("exit", "otwarta")),
            _cls(t.get("pnl")), _e(_money(t.get("pnl"))), _e(REASON.get(t.get("exit_reason"), t.get("exit_reason") or "")))
        if t.get("status") == "excluded":
            head += ' <span class="tag">poza statystyką</span>'
        hs = rp.get("history") or {}
        hist_line = (" · Historia 60 dni: %s wejść, %s cel, %s stop, średnio %sR" % (
            hs.get("triggered"), hs.get("target"), hs.get("stop"), hs.get("avg_R"))) if hs.get("triggered") else ""
        out.append('<div class="card"><b>%s</b><div class="mut">Plan: wejście %s, stop %s, cel %s (%s) · '
                   'Symulacja: cel %s%%, stop %s%%, średnio %sR%s</div>%s</div>' % (
                       head, _e(plan.get("entry")), _e(plan.get("stop")), _e(plan.get("target")),
                       _e(plan.get("stop_rule")),
                       _e(round(100 * (sim.get("p_target") or 0))), _e(round(100 * (sim.get("p_stop") or 0))),
                       _e(sim.get("avg_R")), _e(hist_line), trade_chart(rp)))

    out.append("<h2>Odrzucone kandydatury</h2>")
    if skipped:
        out.append("<div class=\"card\"><table><tr><th>Nowy Jork</th><th>Spółka</th><th>Etap</th><th>Powód</th></tr>")
        for s in skipped[-40:]:
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % (_e(s.get("at")), _e(s.get("symbol")), _e(s.get("step")), _e(s.get("reason"))))
        out.append("</table></div>")
    else:
        out.append('<div class="card mut">Brak.</div>')

    if all_trades:
        out.append("<h2>Dziennik</h2><div class=\"card\"><table><tr><th>Data</th><th>Spółka</th><th>Szt.</th>"
                   "<th>Wejście</th><th>Wyjście</th><th>Wynik</th><th>R</th><th>Powód</th><th>Status</th></tr>")
        for t in reversed(all_trades[-100:]):
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class=\"%s\">%s</td>"
                       "<td>%s</td><td>%s</td><td>%s</td></tr>" % (
                           _e((t.get("entry_time") or "")[:10]), _e(t["symbol"]), _e(_qty(t.get("qty"))), _e(t.get("entry")),
                           _e(t.get("exit")), _cls(t.get("pnl")), _e(_money(t.get("pnl"))), _e(t.get("r")),
                           _e(REASON.get(t.get("exit_reason"), t.get("exit_reason"))), _e(t.get("status"))))
        out.append("</table></div>")
    out.append('<p class="mut">Nie jest to porada inwestycyjna. Symulacja to nie prognoza. Konto papierowe.</p>')
    out.append("</main></body></html>")
    return "".join(out)


def build_replays(engine, day, trades_today):
    """One JSON per traded symbol in trader/trades/: bars of the day, plan, simulation, fills."""
    s, a, st = engine.s, engine.a, engine.state
    open_u = clock.ny_to_utc(clock.at(datetime.date.fromisoformat(day), "09:30"))
    close_u = clock.ny_to_utc(clock.at(datetime.date.fromisoformat(day), "16:00"))
    replays = []
    syms = list(dict.fromkeys([t["symbol"] for t in trades_today] + [k for k, v in st["entered"].items()
                                                                     if v.get("order_id")]))
    for sym in syms:
        rec = st["entered"].get(sym) or {}
        trade = next((t for t in reversed(trades_today) if t["symbol"] == sym), None)
        try:
            bars = a.bars(sym, open_u.strftime("%Y-%m-%dT%H:%M:%SZ"), close_u.strftime("%Y-%m-%dT%H:%M:%SZ"))
        except Exception as e:  # noqa: BLE001
            engine.log("bars %s: %s" % (sym, e))
            bars = []
        rp = {"day": day, "symbol": sym, "plan": rec.get("plan"), "sim": rec.get("sim"),
              "history": rec.get("history"), "order": {k: rec.get(k) for k in ("order_id", "qty", "at", "price_at_order")},
              "trade": trade, "bars": bars}
        path = s.path("trader", "trades", "%s-%s.json" % (day, sym))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(rp, fh, indent=1)
        replays.append(rp)
    return replays


JOURNAL_DAYS = 10   # each report rebuilds this many days: a day whose report never ran is still journaled


def _plans(s, days):
    """symbol -> plan from the state files of these days (later days win)."""
    plans = {}
    for d in days:
        path = os.path.join(s.state_dir, "autotrader-%s.json" % d)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    ent = json.load(fh).get("entered") or {}
            except (ValueError, OSError):
                continue
            for k, v in ent.items():
                if isinstance(v, dict) and v.get("plan"):
                    plans.setdefault(d, {})[k] = v["plan"]
    return plans


def daily_report(engine, day):
    s, a, st = engine.s, engine.a, engine.state
    d0 = datetime.date.fromisoformat(day)
    days = [(d0 - datetime.timedelta(days=i)).isoformat() for i in range(JOURNAL_DAYS, -1, -1)]
    after = clock.ny_to_utc(clock.at(d0 - datetime.timedelta(days=JOURNAL_DAYS), "00:00")).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    fills = a.fills(after=after)
    kinds = journal.order_kinds(a.orders("all", after=after))
    by_day = _plans(s, days)
    trades = []
    # pair fills per symbol over the whole window; the plan comes from the entry's own day
    window = journal.trades_from_fills(fills, kinds, {}, carry=())
    for t in window:
        d = clock.to_ny(_utc(t["entry_time"])).date().isoformat() if t.get("entry_time") else day
        plan = (by_day.get(d) or {}).get(t["symbol"]) or {}
        rps = plan.get("risk_per_share")
        if t.get("status") != "open" and rps and t.get("qty"):
            t["r"] = round(t["pnl"] / (float(rps) * t["qty"]), 2)
        t["stop"], t["target"] = plan.get("stop"), plan.get("target")
        trades.append(t)
    today = [t for t in trades if t.get("entry_time") and clock.to_ny(_utc(t["entry_time"])).date() == d0
             or t.get("exit_time") and clock.to_ny(_utc(t["exit_time"])).date() == d0]
    all_trades = journal.merge(s.path("trader", "journal.json"), trades)
    try:
        account = a.account()
    except Exception:  # noqa: BLE001
        account = {}
    try:
        history = a.portfolio_history("3M", "1D")
    except Exception:  # noqa: BLE001
        history = None
    replays = build_replays(engine, day, today)
    st["bot_name"] = s.auto.get("name", "Day Trader")
    page = render(day, today, all_trades, account, history, replays, st["skipped"], st)
    os.makedirs(s.reports_dir, exist_ok=True)
    path = os.path.join(s.reports_dir, "%s.html" % day)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)
    with open(os.path.join(s.reports_dir, "latest.html"), "w", encoding="utf-8") as fh:
        fh.write(page)
    sd, sa = journal.stats(today), journal.stats(all_trades)
    lines = ["Dziś: %d trade'ów, wynik %s" % (sd["trades"], _money(sd["pnl"]))]
    for t in today:
        if t.get("status") != "open":
            lines.append("• %s: %s (%s)" % (t["symbol"], _money(t["pnl"]), REASON.get(t["exit_reason"], t["exit_reason"])))
    lines.append("Od początku: %d trade'ów, wynik %s, skuteczność %s%%, średnio %sR" % (
        sa["trades"], _money(sa["pnl"]), sa["win_rate"] if sa["win_rate"] is not None else "–",
        sa["avg_r"] if sa["avg_r"] is not None else "–"))
    lines.append("Raport: %s" % path)
    engine.n.send("📊 Podsumowanie dnia %s" % day, lines,
                  notify.GREEN if sd["pnl"] > 0 else (notify.RED if sd["pnl"] < 0 else notify.GREY))
    return path
