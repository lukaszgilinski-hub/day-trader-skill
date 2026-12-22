"""The ideas, written down BEFORE any result was seen. Each has a reason and fixed numbers (no tuning).

A rule gets closes up to and including bar i and says 1 (hold) or 0 (cash) for bar i+1.
"""

import math


def _sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def above_sma(x, n):
    return [1 if m is not None and v > m else 0 for v, m in zip(x, _sma(x, n))]


def cross_then_hold(x, n=50, hold=24):
    """Buy when the close moves above its n-bar average, sell `hold` bars later."""
    above, out, left = above_sma(x, n), [0] * len(x), 0
    for i in range(1, len(x)):
        if left == 0 and i >= n and above[i] and not above[i - 1]:
            left = hold
        if left:
            out[i] = 1
            left -= 1
    return out


def momentum(x, n):
    return [1 if i >= n and x[i] > x[i - n] else 0 for i in range(len(x))]


def snap_back(x, look, hold, window, z=2.0):
    """After a fall over `look` bars of more than z normal moves, buy and hold `hold` bars."""
    r = [math.log(x[i] / x[i - look]) if i >= look else 0.0 for i in range(len(x))]
    out, left, s, s2 = [0] * len(x), 0, 0.0, 0.0
    for i in range(len(x)):
        if i >= look + window:                       # the average and spread use bars BEFORE i only
            m = s / window
            sd = math.sqrt(max(s2 / window - m * m, 0.0))
            if left == 0 and sd > 0 and r[i] < m - z * sd:
                left = hold
        if left:
            out[i] = 1
            left -= 1
        if i >= look:
            s += r[i]
            s2 += r[i] ** 2
            j = i - window
            if j >= look:
                s -= r[j]
                s2 -= r[j] ** 2
    return out


RULES = {
    # name: (bar size, function, reason)
    "sma50": ("1h", lambda x: above_sma(x, 50),
              "Roan's code: hold while the price is above its 50-hour average (trend)"),
    "sma50_24h": ("1h", lambda x: cross_then_hold(x, 50, 24),
                  "Roan's text: buy when the price crosses above its 50-hour average, sell 24 hours later (trend)"),
    "mom30d": ("1h", lambda x: momentum(x, 720),
               "hold while the price is higher than 720 bars ago (slow reaction to news)"),
    "snap24h": ("1h", lambda x: snap_back(x, 24, 24, 720),
                "buy after an unusually sharp 24-bar fall, hold 24 bars (forced sellers)"),
    "mom12m": ("1d", None, "hold while the price is higher than a year ago (Moskowitz, Ooi & Pedersen 2012)"),
    "sma200d": ("1d", lambda x: above_sma(x, 200), "hold while the price is above its 200-day average (trend)"),
    "snap5d": ("1d", lambda x: snap_back(x, 5, 5, 250),
               "buy after an unusually sharp 5-day fall, hold 5 days (forced sellers)"),
}
NOT_TESTED = {"funding": "step aside when crypto funding is extreme: no funding data source reachable here"}


def signal(name, symbol, closes):
    if name == "mom12m":                             # a year is 365 bars for crypto, 252 for ETFs
        return momentum(closes, 365 if symbol.endswith("-USD") else 252)
    return RULES[name][1](closes)
