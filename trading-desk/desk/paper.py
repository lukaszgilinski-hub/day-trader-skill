"""Hourly paper trading of Roan's rule (above the 50-hour average) on BTC, ETH and SOL. No AI in here."""

import csv
import json
import os
import time
from datetime import datetime, timezone

from risk import gate

from . import data, rules
from .broker import PREFIX, Alpaca, Dry, Refused
from .study import day_vol

SYMBOLS = data.CRYPTO
RULE = "sma50"
FEE = 0.0025
LOGS = data.ROOT / "logs"
STOP_FILE = data.ROOT / "STOP"
FIELDS = ["time_utc", "symbol", "side", "qty", "expected", "filled", "slippage_pct", "fee_usd_est", "equity", "why"]


def env():
    out, f = {}, data.ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"')
    return {**out, **{k: v for k, v in os.environ.items() if k.startswith("ALPACA_")}}


def write_trade(folder, row):
    f = folder / "trades.csv"
    new = not f.exists()
    with open(f, "a", newline="", encoding="utf-8") as h:
        w = csv.DictWriter(h, FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def step(broker, state, bars, folder, now=None, log=print):
    """One hourly pass. `bars`: symbol -> finished hourly bars. Exits always run; only buys can be refused."""
    now = now or time.time()
    stamp = datetime.fromtimestamp(now, timezone.utc)
    equity, today = broker.equity(), stamp.strftime("%Y-%m-%d")
    state["peak"] = max(state.get("peak", equity), equity)
    if state.get("day") != today:
        state["day"], state["day_start"] = today, equity
    marks = state.setdefault("marks", {})
    for sym in SYMBOLS:
        b = bars.get(sym) or []
        if len(b) < 800 or now - b[-1][0] > 3 * 3600:
            log("%s: ceny z Yahoo są nieświeże, pomijam" % sym)
            continue
        closes = [c for _, c in b]
        last, want = closes[-1], rules.signal(RULE, sym, closes)[-1]
        m, held = marks.setdefault(sym, {"stop": None, "blocked": False}), broker.position(sym)
        if not want:
            m["blocked"] = False
        if held and m["stop"] is None:                          # position known, notes lost
            m["stop"] = held[1] * (1 - 2 * day_vol(closes, 24)[-1])
        side = why = None
        if held and not want:
            side, why = "sell", "cena spadła poniżej średniej z 50 godzin"
        elif held and last < m["stop"]:
            side, why, m["blocked"] = "sell", "stop", True
        elif not held and want and not m["blocked"]:
            side, why = "buy", "cena powyżej średniej z 50 godzin"
        if side is None:
            log("%s: bez zmian (%s)" % (sym, "trzymam" if held else "poza rynkiem"))
            continue
        bid, ask, age = broker.quote(sym)
        if side == "buy":
            if STOP_FILE.exists():
                log("%s: plik STOP, nie kupuję" % sym)
                continue
            stop = ask * (1 - 2 * day_vol(closes, 24)[-1])
            qty, verdict = gate.pre_trade(broker.equity(), state["peak"], state["day_start"], ask, stop,
                                          (ask / bid - 1) * 1e4, age)
            if not qty:
                log("%s: bramka ryzyka odmówiła: %s" % (sym, verdict))
                continue
            m["stop"], expected = stop, ask
        else:
            qty, expected = held[0], bid
        cid = "%s%s-%s-%s" % (PREFIX, sym, side, stamp.strftime("%Y%m%d%H%M%S"))
        filled = broker.order(sym, side, qty, cid)
        if filled is None:
            log("%s: zlecenie %s niezrealizowane, spróbuję za godzinę" % (sym, side))
            continue
        if side == "sell":
            m["stop"] = None
        slip = (filled / expected - 1) * (100 if side == "buy" else -100)
        write_trade(folder, dict(zip(FIELDS, [
            stamp.strftime("%Y-%m-%d %H:%M"), sym, side, "%.9f" % qty, "%.4f" % expected, "%.4f" % filled,
            "%.3f" % slip, "%.2f" % (qty * filled * FEE), "%.2f" % broker.equity(), why])))
        log("%s: %s %.6f po %.2f (%s)" % (sym, "KUPNO" if side == "buy" else "SPRZEDAŻ", qty, filled, why))
    log("konto: %.2f USD" % broker.equity())


def once(dry, log=print):
    folder = LOGS / ("dry" if dry else "alpaca")
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "state.json"
    state = json.loads(f.read_text()) if f.exists() else {}
    bars = {s: data.fetch(s, "1h", rng="60d") for s in SYMBOLS}
    if dry:
        broker = Dry(state, {s: b[-1][1] for s, b in bars.items()})
    else:
        e = env()
        broker = Alpaca(e.get("ALPACA_API_KEY"), e.get("ALPACA_SECRET_KEY"))
    broker.check_own_account()
    try:
        step(broker, state, bars, folder, log=log)
    finally:                                                    # a half-finished pass still remembers its stops
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        os.replace(tmp, f)


def loop(dry, log=print):
    log("Start: %s. Zatrzymanie: zamknij to okno." % ("próba na sucho" if dry else "konto PAPIEROWE Alpaca"))
    while True:
        log(datetime.now().strftime("\n--- %Y-%m-%d %H:%M"))
        try:
            once(dry, log)
        except Refused:
            raise
        except (OSError, KeyError, ValueError, TypeError) as e:
            log("Błąd, spróbuję za godzinę: %s" % e)
        time.sleep(3600 - (time.time() - 120) % 3600)           # two minutes past each hour
