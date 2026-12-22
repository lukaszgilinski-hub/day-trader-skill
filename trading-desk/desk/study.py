"""Runs every idea on every market, logs each try in reports/trials.csv and writes reports/results.json."""

import csv
import json
import math
from datetime import datetime, timezone

from . import data, rules, skeptic
from .backtest import ARTICLE_BPS, luck_bar, passes, real_bps, run, split, stats, with_stop

REPORTS = data.ROOT / "reports"


def day_vol(closes, per_day, days=30):
    """Normal daily move (standard deviation) known at each bar, from the last `days` days."""
    w, out, s, s2 = per_day * days, [], 0.0, 0.0
    r = [0.0] + [b / a - 1 for a, b in zip(closes, closes[1:])]
    for i, a in enumerate(r):
        s += a
        s2 += a * a
        if i >= w:
            s -= r[i - w]
            s2 -= r[i - w] ** 2
        n = min(i + 1, w)
        out.append(max(math.sqrt(max(s2 / n - (s / n) ** 2, 0.0)) * math.sqrt(per_day), 0.005))
    return out


def plan():
    for name, (interval, _, _) in rules.RULES.items():
        for sym in data.HOURLY if interval == "1h" else data.DAILY:
            yield name, sym, interval, False
    for sym in data.CRYPTO:                          # what the paper bot really does: Roan's rule + 2-day-move stop
        yield "sma50", sym, "1h", True


def one(name, sym, interval, stop):
    bars = data.load(sym, interval)
    t, c = [b[0] for b in bars], [b[1] for b in bars]
    sig = rules.signal(name, sym, c)
    if stop:
        sig = with_stop(sig, c, [2 * v for v in day_vol(c, 24)])
    real, article = run(c, sig, real_bps(sym)), run(c, sig, ARTICLE_BPS)
    practice, exam = split(t, *real)
    return {
        "rule": name + ("+stop" if stop else ""), "symbol": sym, "interval": interval,
        "from": t[0], "to": t[-1], "all": stats(t, *real), "practice": practice, "exam": exam,
        "article_costs": dict(zip(("practice", "exam"), split(t, *article))),
        "free": stats(t, *run(c, sig, 0.0)),
        "skeptic": {
            "same_result": skeptic.agree(stats(t, *real)["total"], skeptic.second_opinion(c, sig, real_bps(sym))),
            "peeks": skeptic.peeks(name, sym, c), "placebo_p": skeptic.placebo(real[1], real[2]),
        },
    }


def main(log=print):
    REPORTS.mkdir(exist_ok=True)
    jobs = list(plan())
    n, rows = len(jobs), []
    bar = max(3.0, luck_bar(n))
    log("%d ideas x markets, bar t > %.2f (luck alone: %.2f)" % (n, bar, luck_bar(n)))
    for job in jobs:
        r = one(*job)
        p, e, k = r["practice"], r["exam"], r["skeptic"]
        r["practice_pass"], r["exam_pass"] = passes(p, n), passes(e, n)
        clean = k["same_result"] and not k["peeks"]
        r["accepted"] = bool(clean and r["practice_pass"] and p["t_timing"] > 2 and k["placebo_p"] < 0.05)
        rows.append(r)
        log("%-11s %-8s t=%5.2f timing=%5.2f trades=%4d yr=%6.1f%% hold=%6.1f%% exam=%6.1f%% (hold %6.1f%%) free=%7.1f%% "
            "placebo=%.2f clean=%s art_t=%5.2f %s" % (
                r["rule"], r["symbol"], p["t"], p["t_timing"], p["trades"], 100 * p["per_year"],
                100 * p["hold_per_year"], 100 * e["total"], 100 * e["hold_total"], 100 * r["free"]["per_year"],
                k["placebo_p"], clean, r["article_costs"]["practice"]["t"], "ACCEPTED" if r["accepted"] else "REJECTED"))
    with open(REPORTS / "trials.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["n", "rule", "symbol", "practice_t", "exam_t", "verdict", "reason"])
        for i, r in enumerate(rows, 1):
            w.writerow([i, r["rule"], r["symbol"], "%.2f" % r["practice"]["t"], "%.2f" % r["exam"]["t"],
                        "ACCEPTED" if r["accepted"] else "REJECTED", rules.RULES[r["rule"].split("+")[0]][2]])
        for k, why in rules.NOT_TESTED.items():
            w.writerow(["", k, "", "", "", "NOT MEASURED", why])
    out = {"made": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "trials": n, "bar": bar, "rows": rows}
    (REPORTS / "results.json").write_text(json.dumps(out, indent=1))
    return out
