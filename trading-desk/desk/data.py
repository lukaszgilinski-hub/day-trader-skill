"""Real prices from Yahoo Finance's chart API (free, unofficial), cached as CSV in data/."""

import csv
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s?%s"

CRYPTO = ("BTC-USD", "ETH-USD", "SOL-USD")
HOURLY = CRYPTO + ("SPY", "QQQ", "GLD")
DAILY = ("BTC-USD", "ETH-USD", "SPY", "QQQ", "GLD", "TLT")
STEP = {"1h": 3600, "1d": 86400}


def _get(url, retries=3):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except OSError:
            if i == retries - 1:
                raise
            time.sleep(2 * (i + 1))


def fetch(symbol, interval, rng=None, now=None):
    """-> [(unix start of bar, close)], finished bars only. Daily closes include dividends (adjclose)."""
    now = now or time.time()
    if rng:
        q = {"interval": interval, "range": rng}
    elif interval == "1h":
        q = {"interval": "1h", "range": "730d"}
    else:
        q = {"interval": "1d", "period1": 0, "period2": int(now)}
    res = _get(URL % (urllib.parse.quote(symbol), urllib.parse.urlencode(q)))["chart"]["result"][0]
    ind = res["indicators"]
    closes = ind["quote"][0]["close"]
    if interval == "1d" and ind.get("adjclose"):
        closes = ind["adjclose"][0]["adjclose"]
    out = {}
    for t, c in zip(res["timestamp"], closes):
        if c and t + STEP[interval] <= now:      # the bar still being built is dropped
            out[t] = float(c)
    return sorted(out.items())


def path(symbol, interval):
    return DATA / ("%s_%s.csv" % (symbol, interval))


def save(symbol, interval, bars):
    DATA.mkdir(exist_ok=True)
    with open(path(symbol, interval), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_utc", "unix", "close"])
        for t, c in bars:
            w.writerow([datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M"), t, repr(c)])


def load(symbol, interval):
    with open(path(symbol, interval), newline="") as f:
        return [(int(r["unix"]), float(r["close"])) for r in csv.DictReader(f)]


def gaps(bars, interval):
    """Missing bars in a 24/7 market: [(unix of the last bar before the hole, bars missing)]."""
    step = STEP[interval]
    return [(a, round((b - a) / step) - 1) for (a, _), (b, _) in zip(bars, bars[1:]) if b - a > step * 1.5]


def download_all(log=print):
    for interval, symbols in (("1h", HOURLY), ("1d", DAILY)):
        for s in symbols:
            bars = fetch(s, interval)
            save(s, interval, bars)
            line = "%-8s %s  %6d bars  from %s" % (
                s, interval, len(bars), datetime.fromtimestamp(bars[0][0], timezone.utc).date())
            if s.endswith("-USD"):
                g = gaps(bars, interval)
                line += "  missing bars: %d in %d holes" % (sum(n for _, n in g), len(g))
            log(line)
            time.sleep(1)
