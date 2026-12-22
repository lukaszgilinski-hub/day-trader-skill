"""Replays a rule on past prices, the way Roan's backtests/run.py does, plus the checks it lacks."""

import math
from statistics import NormalDist

EXAM = 1793491200                     # 2026-11-01 00:00 UTC, first day after the model's training data
YEAR = 365.25 * 86400
ARTICLE_BPS = 10.0                    # per side, as in the article


def real_bps(symbol):
    """Per side at Alpaca: crypto taker fee 0.25% (tier 1). ETFs: no commission, 0.02% ASSUMED for the spread."""
    return 25.0 if symbol.endswith("-USD") else 2.0


def luck_bar(trials):
    """Best t-stat expected from `trials` worthless ideas (Bailey, Borwein, Lopez de Prado & Zhu, 2014)."""
    if trials < 2:
        return 0.0
    g, q = 0.5772156649, NormalDist().inv_cdf
    return (1 - g) * q(1 - 1 / trials) + g * q(1 - 1 / (trials * math.e))


def with_stop(sig, closes, stop_pct):
    """Leave when the close is stop_pct[i at entry] below the entry; stay out until the rule itself resets."""
    out, entry, stop, blocked = [0] * len(sig), None, None, False
    for i, s in enumerate(sig):
        if not s:
            entry, blocked = None, False
        elif not blocked:
            if entry is None:
                entry, stop = closes[i], closes[i] * (1 - stop_pct[i])
            if closes[i] < stop:
                entry, blocked = None, True
            else:
                out[i] = 1
    return out


def run(closes, sig, bps):
    """-> (pnl per bar, position per bar, market return per bar). Decided on bar i, held over bar i+1."""
    pnl, pos, mkt = [0.0], [0], [0.0]
    for i in range(1, len(closes)):
        p = sig[i - 1]
        r = closes[i] / closes[i - 1] - 1
        pnl.append(p * r - abs(p - pos[-1]) * bps / 1e4)
        pos.append(p)
        mkt.append(r)
    return pnl, pos, mkt


def tstat(x):
    n = len(x)
    if n < 3:
        return 0.0
    m = sum(x) / n
    v = sum((a - m) ** 2 for a in x) / (n - 1)
    return m / math.sqrt(v) * math.sqrt(n) if v > 0 else 0.0


def growth(x):
    g = 1.0
    for a in x:
        g *= 1 + a
    return g - 1


def drawdown(x):
    g = peak = 1.0
    worst = 0.0
    for a in x:
        g *= 1 + a
        peak = max(peak, g)
        worst = max(worst, 1 - g / peak)
    return worst


def stats(times, pnl, pos, mkt):
    if len(pnl) < 3:
        return None
    years = (times[-1] - times[0]) / YEAR
    share = sum(pos) / len(pos)
    t = tstat(pnl)
    return {
        "bars": len(pnl), "years": years,
        "trades": sum(1 for a, b in zip([0] + pos, pos) if b and not a),
        "changes": sum(1 for a, b in zip([0] + pos, pos) if a != b),
        "share": share, "total": growth(pnl), "per_year": (1 + growth(pnl)) ** (1 / years) - 1,
        "t": t, "sharpe": t / math.sqrt(years), "dd": drawdown(pnl),
        "hold_total": growth(mkt), "hold_per_year": (1 + growth(mkt)) ** (1 / years) - 1,
        "hold_dd": drawdown(mkt), "hold_sharpe": tstat(mkt) / math.sqrt(years),
        # did the TIMING help? compare with holding the same average amount all the time, without costs
        "t_timing": tstat([a - share * b for a, b in zip(pnl, mkt)]),
    }


def split(times, pnl, pos, mkt, line=EXAM):
    """Positions are computed on the whole series, so the exam does not lose its first bars to warm-up."""
    k = next((i for i, t in enumerate(times) if t >= line), len(times))
    return (stats(times[:k], pnl[:k], pos[:k], mkt[:k]), stats(times[k:], pnl[k:], pos[k:], mkt[k:]))


def passes(s, trials):
    """The article's bar: t above 3 and above the luck bar, and at least 100 position changes."""
    return bool(s) and s["t"] > max(3.0, luck_bar(trials)) and s["changes"] >= 100
