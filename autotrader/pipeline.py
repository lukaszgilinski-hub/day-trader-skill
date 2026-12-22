"""One candidate, start to finish: entry -> news -> exit -> chase guard -> time machine -> budget -> risk.

Every step is a trader-* skill; this module only reads their JSON and applies the
autotrader's own gates. Nothing here talks to the broker."""

import datetime
import json
import os


class Decision:
    def __init__(self, symbol, ok, reason, step, **kw):
        self.symbol = symbol
        self.ok = ok
        self.reason = reason
        self.step = step
        self.entry = kw.get("entry")
        self.plan = kw.get("plan")
        self.sim = kw.get("sim")
        self.order = kw.get("order")
        self.risk = kw.get("risk")
        self.price = kw.get("price")
        self.price_source = kw.get("price_source")
        self.limit = kw.get("limit")
        self.warnings = kw.get("warnings", [])

    def __repr__(self):
        return "Decision(%s, %s, %s: %s)" % (self.symbol, "OK" if self.ok else "skip", self.step, self.reason)


def write_prices(path, symbol, price, now_utc):
    """trader/prices.json in the shape trader-alerts writes (sizing and risk read it)."""
    stamp = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (ValueError, OSError):
            doc = {}
    prices = dict(doc.get("prices", {}))
    detail = dict(doc.get("detail", {}))
    prices[symbol] = round(float(price), 4)
    detail[symbol] = {"time": stamp, "fetched": stamp, "source": "alpaca-iex"}
    out = {"as_of": stamp, "source": "alpaca-iex", "prices": prices, "detail": detail,
           "note": "Written by the autotrader from Alpaca's latest trade (IEX)."}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    os.replace(tmp, path)


def news_blockers(items, symbol, block_tags, block_items):
    out = []
    for it in items or []:
        touches = [str(t).upper() for t in (it.get("touches") or [it.get("ticker")]) if t]
        if touches and symbol.upper() not in touches:
            continue
        tags = set(it.get("tags") or [])
        bad = tags & set(block_tags)
        codes = set(it.get("items") or []) & set(block_items) if it.get("kind") == "filing" else set()
        if bad or codes:
            what = ", ".join(sorted(bad | {"8-K " + c for c in codes}))
            out.append("%s: %s" % (what, (it.get("title") or it.get("form") or "")[:90]))
    return out


class PriceError(Exception):
    pass


# the skills hand over through files in trader/; using them by hand while the bot runs can replace one
OTHER_SYMBOL = "%s dotyczy innej transakcji (%s): ktoś użył skilli ręcznie w tym samym czasie"


def entry_limit(price, entry, rps, max_chase_r, buffer_r):
    """The buy limit: a little above the live price, never above entry + max_chase_r * R, never below the price."""
    cap = entry + max_chase_r * rps
    return round(max(price, min(price + buffer_r * rps, cap)), 2)


def evaluate(symbol, get_price, runner, settings, now_utc, portfolio=None):
    """-> Decision.

    get_price(symbol, entry_json) -> (price, source): a FRESH price right now (raise PriceError
    if there is none). A plain number is accepted too (tests).
    portfolio: path of the account file (Settings.write_portfolio), so that sizing and risk count the cash
    and the positions already taken; None = a fresh account with the whole budget."""
    a = settings.auto
    cfg = settings.config
    sym = symbol.upper()
    warns = []
    conf = ["--config", settings.write_effective()]
    acct = ["--portfolio", portfolio] if portfolio else []

    # 1. entry: a fresh, completed-bar close above the opening range
    r = runner.run("entry", ["check", sym, "--json", "--write", "trader/entry.json"] + conf)
    e = r.data
    if r.code != 0 or not isinstance(e, dict):
        return Decision(sym, False, r.error, "entry")
    if e.get("status") != "triggered":
        return Decision(sym, False, "entry %s: %s" % (e.get("status"), e.get("reason", "")), "entry", entry=e)
    age = e.get("minutes_since")
    if age is None or age > a["max_trigger_age_min"]:
        return Decision(sym, False, "breakout is %s min old (max %s)" % (age, a["max_trigger_age_min"]),
                        "entry", entry=e)

    # 2. news: skip halts, bankruptcy, delisting, restatement
    nargs = ["--tickers", sym, "--hours", str(a["news_hours"]), "--all", "--no-moves",
             "--state", "trader/state/news-autotrader.json", "--json"] + conf
    ua = settings.env.get("SEC_USER_AGENT") or cfg.get("sec_user_agent") or ""
    if ua and "example.com" not in ua:
        nargs += ["--user-agent", ua]
    else:
        nargs += ["--no-sec"]
    n = runner.run("news", nargs)
    if n.code not in (0, 1) or not isinstance(n.data, dict):      # 1 = nothing NEW; the items are still listed
        warns.append("news unavailable: %s" % n.error)
    else:
        if n.data.get("notes") and not n.data.get("items"):
            warns.append("news: %s" % "; ".join(str(x) for x in n.data["notes"][:2]))
        blockers = news_blockers(n.data.get("items"), sym, a["news_block_tags"], a["news_block_8k_items"])
        if blockers:
            return Decision(sym, False, "news: " + "; ".join(blockers[:2]), "news", entry=e)

    # the live price, only now (fresh) and only for a real breakout
    try:
        price, psrc = (float(get_price), "fixed") if isinstance(get_price, (int, float)) else get_price(sym, e)
    except PriceError as err:
        return Decision(sym, False, "brak świeżej ceny: %s" % err, "price", entry=e)

    # 3. exit plan: stop and target before entering
    x = runner.run("exit", ["plan", "--from", "trader/entry.json", "--stop", a["stop_rule"],
                            "--target", a["target"], "--write", "trader/plan.json", "--json"] + conf)
    plan = x.data
    if x.code != 0 or not isinstance(plan, dict):
        return Decision(sym, False, x.error, "exit", entry=e)
    if str(plan.get("symbol") or "").upper() != sym:
        return Decision(sym, False, OTHER_SYMBOL % ("plan.json", plan.get("symbol")), "exit", entry=e)

    # 4. chase guard against the live price
    entry, stop, target, rps = plan["entry"], plan["stop"], plan["target"], plan["risk_per_share"]
    if price <= stop:
        return Decision(sym, False, "price %.2f is already at/below the stop %.2f" % (price, stop), "chase",
                        entry=e, plan=plan)
    if price > entry + a["max_chase_r"] * rps:
        return Decision(sym, False, "price %.2f ran %.2fR past the entry %.2f (max %.2fR)"
                        % (price, (price - entry) / rps, entry, a["max_chase_r"]), "chase", entry=e, plan=plan)
    if price >= target - 0.25 * rps:
        return Decision(sym, False, "price %.2f is too close to the target %.2f" % (price, target), "chase",
                        entry=e, plan=plan)

    # 5. time machine
    t = runner.run("timemachine", ["run", "--json"])
    sim = t.data
    if t.code != 0 or not isinstance(sim, dict) or "mc" not in sim:
        return Decision(sym, False, t.error, "timemachine", entry=e, plan=plan)
    simulated = (sim.get("plan") or {}).get("symbol")
    if str(simulated or "").upper() != sym:
        return Decision(sym, False, OTHER_SYMBOL % ("plan.json", simulated), "timemachine", entry=e, plan=plan)
    mc = sim["mc"]
    if mc.get("avg_R", -1) <= a["min_avg_r"]:
        return Decision(sym, False, "time machine: average R %.3f is not above %.2f" % (mc.get("avg_R", 0), a["min_avg_r"]),
                        "timemachine", entry=e, plan=plan, sim=sim)
    if a["require_edge"] and mc.get("p_target", 0) <= mc.get("p_stop", 1):
        return Decision(sym, False, "time machine: P(target) %.0f%% <= P(stop) %.0f%%"
                        % (100 * mc["p_target"], 100 * mc["p_stop"]), "timemachine", entry=e, plan=plan, sim=sim)

    # 6. budget at the worst price we accept: the limit of the buy order
    limit = entry_limit(price, entry, rps, a["max_chase_r"], a["entry_buffer_r"])
    if limit >= target - 0.25 * rps:
        return Decision(sym, False, "limit %.2f is too close to the target %.2f" % (limit, target), "chase",
                        entry=e, plan=plan, sim=sim)
    write_prices(settings.path("trader", "prices.json"), sym, limit, now_utc)
    b = runner.run("budget", ["--write", "trader/orders.json", "--json"] + conf + acct)
    if b.code != 0:
        return Decision(sym, False, b.error, "budget", entry=e, plan=plan, sim=sim)
    with open(settings.path("trader", "orders.json"), encoding="utf-8") as fh:
        orders = json.load(fh).get("orders") or []
    if len(orders) != 1:
        return Decision(sym, False, "budget wrote %d orders" % len(orders), "budget", entry=e, plan=plan, sim=sim)
    order = orders[0]
    if str(order.get("symbol") or "").upper() != sym or \
            abs(float(order.get("stop_loss_stop_price") or 0) - float(stop)) > 0.011:
        return Decision(sym, False, OTHER_SYMBOL % ("orders.json", order.get("symbol")), "budget",
                        entry=e, plan=plan, sim=sim)

    # 7. risk: PASS or nothing
    k = runner.run("risk", ["--json"] + conf + acct)
    res = (k.data or {}).get("results") or []
    if not res:
        return Decision(sym, False, k.error, "risk", entry=e, plan=plan, sim=sim, order=order)
    v = res[0]
    if v.get("verdict") != "PASS":
        return Decision(sym, False, "risk BLOCK: " + "; ".join(v.get("reasons") or ["?"]), "risk",
                        entry=e, plan=plan, sim=sim, order=order, risk=v)
    if float(order.get("stop_loss_stop_price") or 0) >= limit:
        return Decision(sym, False, "stop %s is not below the limit %.2f" % (order.get("stop_loss_stop_price"), limit),
                        "budget", entry=e, plan=plan, sim=sim, order=order)
    return Decision(sym, True, "PASS", "risk", entry=e, plan=plan, sim=sim, order=order, risk=v, warnings=warns,
                    price=price, price_source=psrc, limit=limit)
