"""Trades from Alpaca fills: FIFO pairing per symbol, exit reason from the order type, clean vs excluded.

journal.json holds every trade ever made, keyed by the opening fill's id, so
rebuilding a day is idempotent. Only "clean" trades count in the statistics:
a trade that stayed open overnight (the laptop was off at the close) is
"excluded"."""

import csv
import json
import os


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def order_kinds(orders):
    """order id -> 'target' | 'stop' | 'flatten' | 'entry', from nested bracket orders."""
    kinds = {}
    for o in orders or []:
        if o.get("side") == "buy":
            kinds[o["id"]] = "entry"
        for leg in o.get("legs") or []:
            t = leg.get("type") or leg.get("order_type")
            kinds[leg["id"]] = "target" if t == "limit" else ("stop" if t in ("stop", "stop_limit") else "other")
        if o.get("side") == "sell" and o["id"] not in kinds:
            kinds[o["id"]] = "flatten"
    return kinds


def trades_from_fills(fills, kinds=None, plans=None, carry=()):
    """fills: Alpaca FILL activities (any order). plans: {symbol: plan dict with risk_per_share, stop, target}.
    carry: symbols closed at start-up because they were held overnight -> excluded.
    -> list of trade dicts, closed ones first by entry time, then still-open ones."""
    kinds = kinds or {}
    plans = plans or {}
    lots, trades = {}, []
    for f in sorted(fills or [], key=lambda x: (x.get("transaction_time") or "", x.get("id") or "")):
        sym = f.get("symbol", "").upper()
        qty = _f(f.get("qty"))
        px = _f(f.get("price"))
        if f.get("side") == "buy":
            # partial fills of one order are one lot: add the shares, average the price
            oid = f.get("order_id")
            same = next((l for l in lots.get(sym, []) if oid and l.get("order_id") == oid), None)
            if same is not None:
                tot = same["qty"] + qty
                same["price"] = (same["price"] * same["qty"] + px * qty) / tot
                same["qty"] = tot
                same["left"] += qty
                continue
            lots.setdefault(sym, []).append({"id": f.get("id"), "order_id": oid, "qty": qty, "left": qty, "price": px,
                                             "time": f.get("transaction_time"), "exits": []})
            continue
        left = qty
        for lot in lots.get(sym, []):
            if left <= 0:
                break
            if lot["left"] <= 0:
                continue
            take = min(lot["left"], left)
            lot["left"] -= take
            left -= take
            lot["exits"].append({"qty": take, "price": px, "time": f.get("transaction_time"),
                                 "kind": kinds.get(f.get("order_id"), "other")})
    for sym, ls in lots.items():
        for lot in ls:
            if not lot["exits"]:
                trades.append({"id": lot["id"], "symbol": sym, "status": "open", "qty": lot["qty"],
                               "entry": lot["price"], "entry_time": lot["time"]})
                continue
            closed = sum(e["qty"] for e in lot["exits"])
            exit_px = sum(e["qty"] * e["price"] for e in lot["exits"]) / closed
            pnl = round((exit_px - lot["price"]) * closed, 2)
            plan = plans.get(sym) or {}
            rps = _f(plan.get("risk_per_share"))
            reason = lot["exits"][-1]["kind"]
            exit_day = (lot["exits"][-1]["time"] or "")[:10]
            entry_day = (lot["time"] or "")[:10]
            overnight = sym in carry or (exit_day and entry_day and exit_day != entry_day)
            trades.append({
                "id": lot["id"], "symbol": sym, "qty": closed, "entry": round(lot["price"], 4),
                "exit": round(exit_px, 4), "entry_time": lot["time"], "exit_time": lot["exits"][-1]["time"],
                "pnl": pnl, "r": round(pnl / (rps * closed), 2) if rps > 0 and closed else None,
                "exit_reason": "overnight" if overnight else reason,
                "status": "excluded" if overnight else ("partial" if lot["left"] > 0 else "clean"),
                "stop": plan.get("stop"), "target": plan.get("target"),
            })
    trades.sort(key=lambda t: (t.get("status") == "open", t.get("entry_time") or ""))
    return trades


def load(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def merge(path, trades):
    """Upsert by id, write journal.json and journal.csv next to it. -> all trades."""
    by_id = {t["id"]: t for t in load(path)}
    for t in trades:
        if t.get("status") == "open":
            continue
        by_id[t["id"]] = t
    allt = sorted(by_id.values(), key=lambda t: t.get("entry_time") or "")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(allt, fh, indent=2)
    os.replace(tmp, path)
    cols = ["entry_time", "symbol", "qty", "entry", "exit", "exit_time", "pnl", "r", "exit_reason", "status",
            "stop", "target", "id"]
    try:
        with open(os.path.splitext(path)[0] + ".csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(allt)
    except OSError:
        pass            # open in Excel (Windows locks it): the next report writes it from journal.json
    return allt


def stats(trades):
    clean = [t for t in trades if t.get("status") == "clean"]
    n = len(clean)
    wins = [t for t in clean if t["pnl"] > 0]
    rs = [t["r"] for t in clean if t.get("r") is not None]
    return {
        "trades": n,
        "excluded": sum(1 for t in trades if t.get("status") == "excluded"),
        "wins": len(wins),
        "win_rate": round(100.0 * len(wins) / n, 1) if n else None,
        "pnl": round(sum(t["pnl"] for t in clean), 2),
        "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
        "best": max((t["pnl"] for t in clean), default=None),
        "worst": min((t["pnl"] for t in clean), default=None),
    }
