"""The trading day as a state machine. tick(now_utc) is called every ~20 s by the run loop.

Phases, all in New York time, decided from Alpaca's calendar for today:
  carry-over   once: close positions held from an earlier day (excluded from stats)
  premarket    once from premarket_at: daily scan -> watchlist, "plan dnia" on Discord
  monitor      every tick in the session: fills, exits, daily loss stop, live page
  entries      once per 5-minute bar (+ scan_delay_sec): ORB scan -> pipeline -> bracket order
  flatten      once at close - flatten_minutes_before_close: cancel all, close all
  report       once after the close: journal, HTML report with trade replays, Discord summary
"""

import datetime
import json
import os
import re
import time
import traceback

from . import clock, journal, notify, pipeline
from .alpaca import AlpacaError
from .settings import SafetyError
from .state import DayState


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(text):
    """Alpaca / our ISO times (any fraction length, Z or an offset) -> naive UTC, or None."""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?$",
                 str(text or "").strip())
    if not m:
        return None
    d = datetime.datetime.strptime(m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M:%S")
    if m.group(3):
        d = d.replace(microsecond=int((m.group(3) + "000000")[:6]))
    tz = m.group(4)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        hh, mm = int(tz[1:3]), int(tz[-2:])
        d = d - sign * datetime.timedelta(hours=hh, minutes=mm)
    return d


class Engine:
    def __init__(self, settings, alpaca, runner, notifier, log=print, report_fn=None, live_fn=None):
        self.s = settings
        self.a = alpaca
        self.runner = runner
        self.n = notifier
        self.log = log
        self.report_fn = report_fn
        self.live_fn = live_fn
        self.state = None
        self.last_decisions = []
        self._tick_t0 = time.monotonic()

    # ------------------------------------------------------------ helpers
    def _load(self, day):
        if self.state is None or self.state.path != os.path.join(self.s.state_dir, "autotrader-%s.json" % day):
            self.state = DayState.load(self.s.state_dir, day)
        return self.state

    def _error(self, key, err):
        """Log every error; send each distinct one to Discord once a day."""
        self.log("ERROR %s: %s" % (key, err))
        st = self.state
        k = "%s:%s" % (key, str(err)[:120])
        if st is not None and k not in st["errors"]:
            st["errors"].append(k)
            st.save()
            self.n.send("⚠️ Błąd: %s" % key, [str(err)[:1500]], notify.AMBER)

    def _session(self, day):
        st = self.state
        if st["session"] is None:
            cal = self.a.calendar(day, day)
            hit = [c for c in cal or [] if c.get("date") == day]
            st["session"] = {"open": hit[0]["open"], "close": hit[0]["close"]} if hit else "closed"
            st.save()
        return st["session"]

    def entries_allowed(self, ny, open_t, close_t):
        """-> None if allowed, else the reason."""
        a, c, st = self.s.auto, self.s.config, self.state
        if os.path.exists(self.s.stop_file):
            return "plik trader/STOP istnieje (wyłącznik)"
        if not a.get("enabled", True):
            return "autotrader.enabled = false"
        if st["halted"]:
            return st["halted"]
        start = max(clock.at(ny.date(), c["no_entries_before"]), open_t + datetime.timedelta(minutes=15))
        end = min(clock.at(ny.date(), c["no_entries_after"]),
                  close_t - datetime.timedelta(minutes=a["entries_stop_before_close_min"]))
        if ny < start:
            return "przed oknem wejść (%s ET)" % start.strftime("%H:%M")
        if ny > end:
            return "po oknie wejść (%s ET)" % end.strftime("%H:%M")
        if sum(1 for v in st["entered"].values() if v.get("state") != "not_filled" and
               (v.get("order_id") or v.get("state") in ("sending", "unknown"))) \
                >= int(c["max_trades_per_day"]):
            return "limit %s trade'ów na dziś" % c["max_trades_per_day"]
        return None

    # ------------------------------------------------------------ the tick
    def _later(self, now_utc):
        """now_utc plus the time this tick has already taken: a scan with several candidates can take
        minutes, and a price fetched at its end must be compared with the time at its end."""
        return now_utc + datetime.timedelta(seconds=time.monotonic() - self._tick_t0)

    def tick(self, now_utc):
        self._tick_t0 = time.monotonic()
        ny = clock.to_ny(now_utc)
        day = ny.date().isoformat()
        st = self._load(day)
        try:
            sess = self._session(day)
        except (AlpacaError, OSError) as e:
            self._error("kalendarz Alpaki", e)
            return "error"
        if sess == "closed":
            return "closed"
        open_t = clock.at(ny.date(), sess["open"])
        close_t = clock.at(ny.date(), sess["close"])
        flat_t = close_t - datetime.timedelta(minutes=self.s.auto["flatten_minutes_before_close"])
        report_t = close_t + datetime.timedelta(minutes=self.s.auto["report_after_close_min"])

        if self.live_fn:                     # show "alive" before any slow phase (the daily scan takes minutes)
            try:
                self.live_fn(self, ny, now_utc)
            except Exception as e:  # noqa: BLE001
                self.log("live page: %s" % e)
        for name, fn in (("carry", lambda: self.carry_over(ny, open_t, flat_t)),
                         ("premarket", lambda: self.premarket(ny, close_t, now_utc)),
                         ("monitor", lambda: self.monitor(ny, open_t, close_t, now_utc)),
                         ("entries", lambda: self.entries(ny, open_t, close_t, now_utc)),
                         ("guard", lambda: self.guard_orders(ny, flat_t, now_utc)),
                         ("flatten", lambda: self.flatten(ny, flat_t, close_t, now_utc)),
                         ("report", lambda: self.report(ny, report_t, day))):
            try:
                fn()
            except SafetyError as e:
                st["halted"] = "bezpiecznik: %s" % e
                st.save()
                self._error("bezpiecznik", e)
            except Exception as e:  # noqa: BLE001 - one phase failing must not stop the others
                self._error(name, "%s\n%s" % (e, traceback.format_exc(limit=3)))
        if self.live_fn:
            try:
                self.live_fn(self, ny, now_utc)
            except Exception as e:  # noqa: BLE001
                self.log("live page: %s" % e)
        return "done" if st["reported"] else "running"

    # ------------------------------------------------------------ phases
    def carry_over(self, ny, open_t, flat_t):
        st = self.state
        if st["carry_checked"]:
            return
        if ny < open_t:
            return                        # a close before the open would just queue: wait for the session
        held = [p for p in self.a.positions() if p.get("symbol") not in st["entered"]]
        for p in held:
            sym = p["symbol"]
            if ny < flat_t:
                self.a.close_position(sym)
            st["carry_closed"].append(sym)
        st["carry_checked"] = True
        st.save()
        if held:
            self.n.send("🌙 Pozycje z poprzedniego dnia zamknięte",
                        ["%s: %s szt. (laptop był wyłączony przy zamknięciu, trade poza statystyką)"
                         % (p["symbol"], p.get("qty")) for p in held], notify.AMBER)

    def premarket(self, ny, close_t, now_utc):
        st, a = self.state, self.s.auto
        if st["premarket_done"] or ny < clock.at(ny.date(), a["premarket_at"]) or ny >= close_t:
            return
        sess = st["session"]
        if isinstance(sess, dict) and ny >= clock.at(ny.date(), sess["open"]):
            # started during the session: no slow whole-market daily scan, trade the most active stocks
            st["premarket_done"] = True
            st["entries_status"] = "start w trakcie sesji: skan najaktywniejszych spółek"
            st.save()
            self.n.send("📋 Start w trakcie sesji %s (konto paper)" % ny.date().isoformat(), [
                "Bez skanu dziennego (trwa kilka minut, robi się przed otwarciem).",
                "Skanuję %d najaktywniejszych spółek co 5 minut." % a["liquid_top"]], notify.BLUE)
            return
        st["entries_status"] = "skan dzienny całego rynku (kilka minut)"
        st.save()
        if self.live_fn:
            try:
                self.live_fn(self, ny, now_utc)
            except Exception:  # noqa: BLE001
                pass
        uni = self.s.path("trader", "universe.txt")
        fresh = os.path.exists(uni) and (now_utc.timestamp() - os.path.getmtime(uni)) < 6 * 86400
        if not fresh:
            r = self.runner.run("scanner", ["universe", "--json"], timeout=600)
            if r.code != 0:
                self._error("lista spółek (universe)", r.error)
        hits = []
        if os.path.exists(uni):
            r = self.runner.run("scanner", ["daily", "--out", "trader/watchlist.json", "--quiet", "--json",
                                            "--min-price", str(a["min_price"])], timeout=1500)
            if r.code == 0 and isinstance(r.data, dict):
                hits = r.data.get("hits") or []
            else:
                self._error("skan dzienny", r.error)
        st["watchlist"] = [h["symbol"] for h in hits][:150]
        st["premarket_done"] = True
        st.save()
        c = self.s.config
        lines = ["Watchlista: %d spółek z setupami dziennymi%s" % (
            len(hits), (" (np. %s)" % ", ".join(st["watchlist"][:12])) if hits else ""),
            "Do tego %d najaktywniejszych spółek z Alpaki." % a["liquid_top"],
            "Limity: maks. %s $ straty na trade, %s $ na dzień, wejść dziennie: %s, pozycji naraz: %s."
            % (c["max_loss_per_trade_usd"], c["max_daily_loss_usd"], c["max_trades_per_day"],
               a["max_open_positions"]),
            "Wejścia od %s do %s czasu polskiego, zamknięcie wszystkiego o %s." % (
                clock.pl(clock.ny_to_utc(clock.at(ny.date(), c["no_entries_before"]))),
                clock.pl(clock.ny_to_utc(min(clock.at(ny.date(), c["no_entries_after"]),
                                             close_t - datetime.timedelta(minutes=a["entries_stop_before_close_min"])))),
                clock.pl(clock.ny_to_utc(close_t - datetime.timedelta(minutes=a["flatten_minutes_before_close"]))))]
        self.n.send("📋 Plan dnia %s (konto paper)" % ny.date().isoformat(), lines, notify.BLUE)

    def monitor(self, ny, open_t, close_t, now_utc):
        st, c = self.state, self.s.config
        if ny < open_t - datetime.timedelta(minutes=5) or ny > close_t + datetime.timedelta(minutes=20):
            return
        pos = {p["symbol"]: p for p in self.a.positions()}
        known = st["known_positions"]
        for sym, p in pos.items():
            if sym not in known:
                plan = (st["entered"].get(sym) or {}).get("plan") or {}
                self.n.send("✅ Kupione: %s" % sym, [
                    "%s szt. po %.2f $" % (p.get("qty"), float(p.get("avg_entry_price") or 0)),
                    "Stop %s · Cel %s" % (plan.get("stop", "?"), plan.get("target", "?"))], notify.GREEN)
        for sym in list(known):
            if sym not in pos:
                self.n.send("🏁 Zamknięte: %s" % sym, self._exit_lines(sym, ny), notify.GREY)
        st["known_positions"] = {s: p.get("qty") for s, p in pos.items()}
        acct = self.a.account()
        day_pnl = float(acct.get("equity") or 0) - float(acct.get("last_equity") or 0)
        st["day_pnl"] = round(day_pnl, 2)
        if day_pnl <= -float(c["max_daily_loss_usd"]) and not st["halted"]:
            st["halted"] = "dzienny limit straty (%.2f $)" % day_pnl
            self.n.send("🛑 Koniec wejść na dziś", ["Wynik dnia %.2f $ przekroczył limit %s $."
                                                   % (day_pnl, c["max_daily_loss_usd"])], notify.RED)
        st.save()

    def _exit_lines(self, sym, ny):
        try:
            fills = self.a.fills(ny.date().isoformat())
            orders = self.a.orders("all", after=_iso(clock.ny_to_utc(clock.at(ny.date(), "04:00"))))
            plans = {s: (v or {}).get("plan") or {} for s, v in self.state["entered"].items()}
            ts = [t for t in journal.trades_from_fills(fills, journal.order_kinds(orders), plans)
                  if t["symbol"] == sym and t.get("status") != "open"]
        except (AlpacaError, OSError) as e:
            return ["(nie udało się pobrać wypełnień: %s)" % e]
        if not ts:
            return ["Pozycja zniknęła z konta."]
        t = ts[-1]
        why = {"target": "cel", "stop": "stop", "flatten": "zamknięcie przed końcem sesji"}.get(
            t["exit_reason"], t["exit_reason"])
        return ["%s szt.: %.2f → %.2f $ (%s)" % (t["qty"], t["entry"], t["exit"], why),
                "Wynik: %+.2f $%s" % (t["pnl"], (" (%+.2fR)" % t["r"]) if t.get("r") is not None else "")]

    def entries(self, ny, open_t, close_t, now_utc):
        st, a = self.state, self.s.auto
        why = self.entries_allowed(ny, open_t, close_t)
        if why:
            st["entries_status"] = why
            return
        step = int(a["scan_every_min"])
        mins = int((ny - open_t).total_seconds() // 60)
        slot = mins // step
        slot_t = open_t + datetime.timedelta(minutes=slot * step, seconds=int(a["scan_delay_sec"]))
        if st["last_slot"] == slot or ny < slot_t:
            return
        st["last_slot"] = slot
        st["entries_status"] = "skan %s ET" % ny.strftime("%H:%M")
        st.save()

        held, _ = self.exposure()
        if len(held) >= int(a["max_open_positions"]):
            st["entries_status"] = "otwarte pozycje: %s (maks. %s naraz)" % (len(held), a["max_open_positions"])
            st.save()
            return
        self.s.assert_paper()

        blocked = set(s.upper() for s in self.s.config.get("blocked") or [])
        try:
            actives = self.a.most_actives(a["liquid_top"])
        except (AlpacaError, OSError) as e:
            self._error("najaktywniejsze spółki", e)
            actives = []
        syms = []
        for s in list(st["watchlist"]) + actives:
            s = s.upper()
            if s not in syms and s not in st["entered"] and s not in blocked and "." not in s:
                syms.append(s)
        if not syms:
            return
        r = self.runner.run("scanner", ["orb", "--symbols", ",".join(syms), "--max-confirm", str(a["max_confirm"]),
                                        "--min-price", str(a["min_price"]), "--out", "trader/state/orb.json",
                                        "--quiet", "--json", "--config", self.s.write_effective()])
        if r.code != 0 or not isinstance(r.data, dict):
            self._error("skan ORB", r.error)
            return
        hits = [h for h in r.data.get("hits") or [] if h.get("symbol") not in st["entered"]]
        # freshest breakout first, then the smallest move over the range (least chasing)
        hits.sort(key=lambda h: (-int(h.get("bar_index") or 0), float(h.get("pct_over") or 99)))
        decisions, sent = [], []
        flat_t = close_t - datetime.timedelta(minutes=a["flatten_minutes_before_close"])
        for h in hits[: int(a["max_candidates_per_scan"])]:
            now = self._later(now_utc)
            if (now - now_utc).total_seconds() > step * 60:
                break                                # a slow scan: these breakouts are old by now
            if sent:                                 # keep watching what was already sent, and the daily loss
                self.monitor(clock.to_ny(now), open_t, close_t, now)
                self.guard_orders(clock.to_ny(now), flat_t, now)
            if self.entries_allowed(clock.to_ny(now), open_t, close_t):
                break                                # e.g. the last trade of the day was just sent
            held, cash = self.exposure(sent)
            if len(held) >= int(a["max_open_positions"]):
                break
            pf = self.s.write_portfolio(cash, list(held.values()), _iso(now))
            d = pipeline.evaluate(h["symbol"], lambda sym, e: self.fresh_price(sym, e, self._later(now_utc)),
                                  self.runner, self.s, now, portfolio=pf)
            decisions.append(d)
            if d.ok:
                now = self._later(now_utc)
                self.submit(d, clock.to_ny(now), now)
                sent.append(d.symbol)
        self.last_decisions = decisions
        st["skipped"] = (st["skipped"] + [{"at": ny.strftime("%H:%M"), "symbol": d.symbol, "step": d.step,
                                           "reason": d.reason} for d in decisions if not d.ok])[-60:]
        st["entries_status"] = "skan %s ET: %d przebić, %s" % (
            ny.strftime("%H:%M"), len(hits),
            ("wysłane zlecenia: %d" % len(sent)) if sent else "brak wejścia")
        st.save()

    def exposure(self, sent=()):
        """What the account holds or is about to hold, one item per symbol, and the cash that is free.

        Counts positions, open buy orders, orders whose fate is unknown and the ones in `sent` (placed in
        this scan: Alpaca's lists can lag behind). Alpaca takes cash only at the fill, so the cost of every
        buy that is still waiting is subtracted here. -> ({symbol: {"symbol", "qty", "cost"}}, cash)"""
        entered = self.state["entered"]
        waiting = {}
        for o in self.a.orders("open"):              # before positions and cash: a fill in between is
            if o.get("side") == "buy":               # then counted twice, never missed
                rec = entered.get(o["symbol"]) or {}
                qty = float(o.get("qty") or 0) - float(o.get("filled_qty") or 0)
                waiting[o["symbol"]] = (qty, float(o.get("limit_price") or rec.get("limit") or 0))
        held = {}
        for p in self.a.positions():
            qty = float(p.get("qty") or 0)
            held[p["symbol"]] = {"symbol": p["symbol"], "qty": qty,
                                 "cost": abs(float(p.get("cost_basis") or qty * float(p.get("avg_entry_price") or 0)))}
        for sym, rec in entered.items():             # not in Alpaca's lists (yet): count our own record
            if sym not in waiting and sym not in held and (
                    rec.get("state") in ("sending", "unknown") or (sym in sent and rec.get("state") == "placed")):
                waiting[sym] = (float(rec.get("qty") or 0), float(rec.get("limit") or 0))
        cash = float(self.a.account().get("cash") or 0)
        for sym, (qty, limit) in waiting.items():
            cash -= qty * limit
            x = held.setdefault(sym, {"symbol": sym, "qty": 0.0, "cost": 0.0})
            x["qty"] += qty
            x["cost"] += qty * limit
        return held, cash

    def fresh_price(self, sym, entry, now_utc):
        """Alpaca's latest IEX trade if it is fresh, else Yahoo's forming bar from trader-entry if that is
        fresh, else no price (the candidate is skipped)."""
        max_age = float(self.s.auto["max_price_age_sec"])
        try:
            p, t = self.a.latest_price(sym)
            u = _parse_utc(t)
            if u is not None and abs((now_utc - u).total_seconds()) <= max_age:
                return p, "alpaca-iex"
        except (AlpacaError, OSError):
            pass
        f = (entry or {}).get("forming") or {}
        dt = (entry or {}).get("data_time")
        if f.get("price") and dt:
            try:
                u = clock.ny_to_utc(datetime.datetime.strptime(dt[:19], "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                u = None
            if u is not None and abs((now_utc - u).total_seconds()) <= max_age:
                return float(f["price"]), "yahoo"
        raise pipeline.PriceError("ostatnia cena starsza niż %ds" % max_age)

    def submit(self, d, ny, now_utc):
        st = self.state
        o = d.order
        sym = d.symbol
        day = ny.date().isoformat()
        coid = "at-%s-%s" % (day, sym)
        self.s.assert_paper()
        mc = (d.sim or {}).get("mc") or {}
        hist = (d.sim or {}).get("history") or {}
        # the full record is saved BEFORE the POST: a crash or a lost reply can never lead to a second
        # order, and a later tick can still find the order by client_order_id (see resolve_orders)
        rec = {"at": ny.strftime("%H:%M"), "client_order_id": coid, "state": "sending",
               "submitted_utc": _iso(now_utc), "qty": int(float(o["qty"])), "price_at_order": d.price,
               "price_source": d.price_source, "limit": d.limit,
               "stop": float(o["stop_loss_stop_price"]), "target": float(o["take_profit_limit_price"]),
               "plan": {k: d.plan.get(k) for k in ("entry", "stop", "target", "risk_per_share", "opening_range",
                                                   "entry_time", "stop_rule", "target_r")},
               "sim": {k: mc.get(k) for k in ("p_target", "p_stop", "p_neither", "avg_R", "median_close")},
               "history": {k: hist.get(k) for k in ("sessions", "triggered", "target", "stop", "close", "avg_R")}
               if hist else None, "verdict": (d.sim or {}).get("verdict"),
               "max_loss": (d.risk or {}).get("max_loss"), "warnings": d.warnings}
        st["entered"][sym] = rec
        st.save()
        try:
            res = self.a.submit_bracket(sym, rec["qty"], o["take_profit_limit_price"], o["stop_loss_stop_price"],
                                        coid, limit_price=d.limit)
        except AlpacaError as e:
            if e.status == "network" or (isinstance(e.status, int) and e.status >= 500) or \
                    (e.status == 422 and "client_order_id" in str(e).lower()):
                rec["state"] = "unknown"          # may have reached Alpaca: resolve_orders keeps looking
                rec["error"] = str(e)
                st.save()
                self.resolve_orders(now_utc, quiet=True)
                if not rec.get("order_id"):
                    self._error("nie wiadomo jeszcze, czy zlecenie %s doszło" % sym,
                                "%s. Sprawdzam co tick po client_order_id %s." % (e, coid))
                return
            rec["state"] = "rejected"             # Alpaca said no: nothing was placed
            rec["error"] = str(e)
            st.save()
            self._error("zlecenie %s odrzucone" % sym, e)
            return
        self._accepted(sym, rec, res, now_utc, day, announce=True)

    def _accepted(self, sym, rec, res, now_utc, day, announce):
        rec["order_id"] = res.get("id")
        rec["state"] = "placed"
        self.state.save()
        self._record_broker(sym, rec, now_utc, day)
        if not announce:
            return
        sim = rec.get("sim") or {}
        self.n.send("🚀 Zlecenie: kupno %s %s szt. (paper)" % (rec["qty"], sym), [
            "Limit kupna %.2f $ (cena %.2f) · Stop %.2f · Cel %.2f" % (
                rec["limit"], rec["price_at_order"], rec["stop"], rec["target"]),
            "Maks. strata %s $" % rec["max_loss"],
            "Symulacja: cel %.0f%% · stop %.0f%% · średnio %+.2fR" % (
                100 * (sim.get("p_target") or 0), 100 * (sim.get("p_stop") or 0), sim.get("avg_R") or 0),
            "Przebicie %s o %s ET" % ((rec["plan"].get("opening_range") or {}).get("high"),
                                      rec["plan"].get("entry_time"))], notify.GREEN)

    def resolve_orders(self, now_utc, quiet=False):
        """Records whose POST outcome is unknown ('sending' after a crash, 'unknown' after a lost reply):
        ask Alpaca by client_order_id until the order shows up, or give up after 10 minutes."""
        st = self.state
        for sym, rec in st["entered"].items():
            if rec.get("order_id") or rec.get("state") not in ("sending", "unknown"):
                continue
            try:
                res = self.a.order_by_client_id(rec["client_order_id"])
            except (AlpacaError, OSError) as e:
                if not quiet:
                    self.log("lookup %s: %s" % (sym, e))
                continue
            if res:
                if res.get("status") in ("rejected", "canceled", "expired") and not float(res.get("filled_qty") or 0):
                    rec["state"] = "rejected"
                    rec["error"] = "Alpaca: %s" % res.get("status")
                    st.save()
                    self._error("zlecenie %s odrzucone" % sym, rec["error"])
                    continue
                self._accepted(sym, rec, res, now_utc, (rec.get("client_order_id") or "")[3:13], announce=True)
                continue
            sub = _parse_utc(rec.get("submitted_utc"))
            if sub and (now_utc - sub).total_seconds() > 600:
                rec["state"] = "not_placed"       # Alpaca never had it
                st.save()

    def _broker_doc(self):
        path = self.s.path("trader", "state", "broker.json")
        if not os.path.exists(path):
            return path, {"orders": []}
        with open(path, encoding="utf-8") as fh:
            return path, json.load(fh)

    @staticmethod
    def _save_json(path, doc):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
        os.replace(tmp, path)

    def _broker_not_filled(self, order_id):
        path, doc = self._broker_doc()
        for x in doc.get("orders") or []:
            if x.get("broker_order_id") == order_id:
                x["status"] = "canceled"
        self._save_json(path, doc)

    def _record_broker(self, sym, rec, now_utc, day):
        """Append to trader/state/broker.json so trader-risk counts today's trades and risk."""
        path, doc = self._broker_doc()
        doc.setdefault("orders", []).append({
            "at": clock.to_ny(now_utc).strftime("%Y-%m-%dT%H:%M:%S"), "date": day, "symbol": sym, "side": "buy",
            "status": "placed", "kind": "entry", "qty": rec["qty"], "max_loss": rec["max_loss"],
            "stop": rec["plan"]["stop"], "broker_order_id": rec["order_id"], "by": "autotrader",
            "plain": "auto (paper): buy %s %s bracket" % (rec["qty"], sym)})
        self._save_json(path, doc)

    def flatten(self, ny, flat_t, close_t, now_utc):
        """From flat_t to the close: cancel everything and close every position; while a position is
        still there, try again every minute (a close can be refused or still pending)."""
        st = self.state
        if ny < flat_t or ny >= close_t:
            return
        last = _parse_utc(st.get("flatten_try_utc"))
        if st["flattened"]:
            if last and (now_utc - last).total_seconds() < 60:
                return
            pos = self.a.positions()
            if not pos:
                return
            st["flatten_try_utc"] = _iso(now_utc)
            st.save()
            failed = self.a.close_all()
            self._error("zamykanie pozycji (ponowienie)", "nadal otwarte: %s%s" % (
                ", ".join(p["symbol"] for p in pos), ("; odmowa: " + ", ".join(failed)) if failed else ""))
            return
        self.a.cancel_all()
        pos = self.a.positions()
        failed = self.a.close_all() if pos else []
        st["flattened"] = True
        st["flatten_at"] = ny.strftime("%H:%M")
        st["flatten_try_utc"] = _iso(now_utc)
        st.save()
        lines = [("Zamykam: %s" % ", ".join("%s (%s szt.)" % (p["symbol"], p.get("qty")) for p in pos))
                 if pos else "Brak otwartych pozycji."]
        if failed:
            lines.append("Alpaca odmówiła: %s. Ponawiam co minutę do końca sesji." % ", ".join(failed))
        self.n.send("🔒 Koniec sesji: zamykanie pozycji", lines, notify.AMBER if failed else notify.GREY)

    ACTIVE_LEG = ("new", "accepted", "pending_new", "partially_filled", "pending_replace", "accepted_for_bidding")

    def guard_orders(self, ny, flat_t, now_utc):
        """Cancel entries that did not fill in time; close a partial fill; close a position whose stop
        and target are no longer working at the broker."""
        st = self.state
        self.resolve_orders(now_utc)
        if ny >= flat_t:
            return
        live = {s: v for s, v in st["entered"].items() if v.get("order_id") and not v.get("done")}
        if not live:
            return
        pos = {p["symbol"]: p for p in self.a.positions()}
        for sym, rec in live.items():
            try:
                self._guard_one(sym, rec, pos, now_utc)
            except (AlpacaError, OSError) as e:          # one symbol failing must not skip the others
                self._error("kontrola zlecenia %s" % sym, e)
        st.save()

    def _guard_one(self, sym, rec, pos, now_utc):
        a = self.s.auto
        o = self.a.order(rec["order_id"])
        if not o:
            return
        status = o.get("status")
        filled = float(o.get("filled_qty") or 0)
        sub = _parse_utc(rec.get("submitted_utc"))
        late = sub is not None and (now_utc - sub).total_seconds() > float(a["entry_timeout_sec"])

        if sym not in pos:
            if status in ("new", "accepted", "pending_new") and late and not rec.get("entry_cancelled"):
                self.a.cancel_order(o["id"])
                rec["entry_cancelled"] = True
                self.n.send("⌛ Anulowane wejście: %s" % sym, ["Limit %s $ nie wypełnił się w %s s." % (
                    rec.get("limit"), a["entry_timeout_sec"])], notify.GREY)
            elif status in ("canceled", "expired", "rejected") and not filled:
                rec["done"], rec["state"] = status, "not_filled"
                self._broker_not_filled(rec["order_id"])     # no shares: gives back its risk and its trade
            elif status in ("canceled", "expired", "rejected") or (status == "filled" and rec.get("seen_position")):
                rec["done"] = status
            return
        rec["seen_position"] = True

        # a partial fill: the bracket's legs are only "held", so those shares have no working stop.
        # Policy: cancel the rest of the entry and close what filled. Rare with small limit orders.
        if status == "partially_filled" or (status in ("canceled", "expired") and filled > 0):
            if status == "partially_filled":
                if sub is not None and (now_utc - sub).total_seconds() < float(a["partial_fill_grace_sec"]):
                    return                         # still filling
                self.a.cancel_order(o["id"])
            self.a.close_position(sym)
            rec["done"] = "częściowe wypełnienie (%g szt.): zamknięte" % filled
            self.n.send("✂️ Częściowe wypełnienie: %s" % sym, [
                "Wypełnione %g z %s szt. bez działającego stopu: resztę anulowałem, pozycję zamykam." % (
                    filled, rec.get("qty"))], notify.AMBER)
            return

        legs = o.get("legs")
        if legs is None:
            if "legs_unknown" not in rec:
                rec["legs_unknown"] = True
                self.log("order %s has no legs field: protection check skipped" % rec["order_id"])
            return
        working = []
        for leg in legs:
            lst = leg.get("status")
            if lst == "replaced" and leg.get("replaced_by"):
                try:
                    lst = (self.a.order(leg["replaced_by"]) or {}).get("status")
                except (AlpacaError, OSError):
                    lst = "held"                    # unknown: give it the benefit of the doubt this tick
            if lst in self.ACTIVE_LEG or (lst == "held" and status == "filled"):
                working.append(leg)
        if working:
            rec.pop("unprotected_since", None)
            return
        since = _parse_utc(rec.get("unprotected_since"))
        if since is None:
            rec["unprotected_since"] = _iso(now_utc)
        elif (now_utc - since).total_seconds() >= 60:
            self.a.close_position(sym)
            rec["done"] = "zamknięte: brak stopu u brokera"
            self._error("pozycja %s bez stopu" % sym, "Stop i cel nie działają u brokera: zamykam pozycję.")

    def report(self, ny, report_t, day):
        """After the close. If building the report keeps failing, give up 60 minutes later so the
        process still ends (the next day's report rebuilds the journal for the missed days)."""
        st = self.state
        if st["reported"] or ny < report_t:
            return
        try:
            if self.report_fn:
                self.report_fn(self, day)
        except Exception:
            if ny < report_t + datetime.timedelta(minutes=60):
                raise
            st["reported"] = "failed"
            st.save()
            raise
        st["reported"] = True
        st.save()

