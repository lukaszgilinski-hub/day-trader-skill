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
import traceback

from . import clock, journal, notify, pipeline
from .alpaca import AlpacaError
from .settings import SafetyError
from .state import DayState


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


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
        if len(st["entered"]) >= int(c["max_trades_per_day"]):
            return "limit %s trade'ów na dziś" % c["max_trades_per_day"]
        return None

    # ------------------------------------------------------------ the tick
    def tick(self, now_utc):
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

        for name, fn in (("carry", lambda: self.carry_over(ny, open_t, flat_t)),
                         ("premarket", lambda: self.premarket(ny, close_t, now_utc)),
                         ("monitor", lambda: self.monitor(ny, open_t, close_t, now_utc)),
                         ("entries", lambda: self.entries(ny, open_t, close_t, now_utc)),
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
        uni = self.s.path("trader", "universe.txt")
        fresh = os.path.exists(uni) and (now_utc.timestamp() - os.path.getmtime(uni)) < 6 * 86400
        if not fresh:
            r = self.runner.run("scanner", ["universe", "--json"])
            if r.code != 0:
                self._error("lista spółek (universe)", r.error)
        hits = []
        if os.path.exists(uni):
            r = self.runner.run("scanner", ["daily", "--out", "trader/watchlist.json", "--quiet", "--json",
                                            "--min-price", str(a["min_price"])])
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
            "Limity: maks. %s $ straty na trade, %s $ na dzień, %s trade'y."
            % (c["max_loss_per_trade_usd"], c["max_daily_loss_usd"], c["max_trades_per_day"]),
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

        positions = self.a.positions()
        open_buys = [o for o in self.a.orders("open") if o.get("side") == "buy"]
        if len(positions) + len(open_buys) >= int(a["max_open_positions"]):
            st["entries_status"] = "pozycja otwarta (maks. %s naraz)" % a["max_open_positions"]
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
        decisions = []
        for h in hits[: int(a["max_candidates_per_scan"])]:
            sym = h["symbol"]
            try:
                price, _ = self.a.latest_price(sym)
            except (AlpacaError, OSError) as e:
                decisions.append(pipeline.Decision(sym, False, "brak ceny: %s" % e, "price"))
                continue
            d = pipeline.evaluate(sym, price, self.runner, self.s, now_utc)
            decisions.append(d)
            if d.ok:
                self.submit(d, price, ny, now_utc)
                break
        self.last_decisions = decisions
        st["skipped"] = (st["skipped"] + [{"at": ny.strftime("%H:%M"), "symbol": d.symbol, "step": d.step,
                                           "reason": d.reason} for d in decisions if not d.ok])[-60:]
        st["entries_status"] = "skan %s ET: %d przebić, %s" % (
            ny.strftime("%H:%M"), len(hits),
            "zlecenie wysłane" if any(d.ok for d in decisions) else "brak wejścia")
        st.save()

    def submit(self, d, price, ny, now_utc):
        st = self.state
        o = d.order
        sym = d.symbol
        day = ny.date().isoformat()
        coid = "at-%s-%s" % (day, sym)
        self.s.assert_paper()
        try:
            res = self.a.submit_bracket(sym, int(float(o["qty"])), o["take_profit_limit_price"],
                                        o["stop_loss_stop_price"], coid)
        except AlpacaError as e:
            if e.status == 422 and "client_order_id" in str(e).lower():
                st["entered"][sym] = {"duplicate": True, "at": ny.strftime("%H:%M")}
                st.save()
                return
            st["entered"][sym] = {"rejected": str(e), "at": ny.strftime("%H:%M")}
            st.save()
            self._error("zlecenie %s odrzucone" % sym, e)
            return
        mc = (d.sim or {}).get("mc") or {}
        hist = (d.sim or {}).get("history") or {}
        rec = {"at": ny.strftime("%H:%M"), "order_id": res.get("id"), "client_order_id": coid,
               "qty": int(float(o["qty"])), "price_at_order": price,
               "plan": {k: d.plan.get(k) for k in ("entry", "stop", "target", "risk_per_share", "opening_range",
                                                   "entry_time", "stop_rule", "target_r")},
               "sim": {k: mc.get(k) for k in ("p_target", "p_stop", "p_neither", "avg_R", "median_close")},
               "history": {k: hist.get(k) for k in ("fired", "target", "stop", "neither")} if hist else None,
               "max_loss": (d.risk or {}).get("max_loss"), "warnings": d.warnings}
        st["entered"][sym] = rec
        st.save()
        self._record_broker(sym, o, rec, now_utc, day)
        self.n.send("🚀 Zlecenie: kupno %s %s szt. (paper)" % (rec["qty"], sym), [
            "Wejście ok. %.2f $ · Stop %.2f · Cel %.2f" % (price, float(o["stop_loss_stop_price"]),
                                                          float(o["take_profit_limit_price"])),
            "Maks. strata %s $" % rec["max_loss"],
            "Symulacja: cel %.0f%% · stop %.0f%% · średnio %+.2fR" % (
                100 * (mc.get("p_target") or 0), 100 * (mc.get("p_stop") or 0), mc.get("avg_R") or 0),
            "Przebicie %s o %s ET" % ((d.plan.get("opening_range") or {}).get("high"), d.plan.get("entry_time"))],
            notify.GREEN)

    def _record_broker(self, sym, o, rec, now_utc, day):
        """Append to trader/state/broker.json so trader-risk counts today's trades and risk."""
        path = self.s.path("trader", "state", "broker.json")
        doc = {"orders": []}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        doc.setdefault("orders", []).append({
            "at": clock.to_ny(now_utc).strftime("%Y-%m-%dT%H:%M:%S"), "date": day, "symbol": sym, "side": "buy",
            "status": "placed", "kind": "entry", "qty": rec["qty"], "max_loss": rec["max_loss"],
            "stop": rec["plan"]["stop"], "broker_order_id": rec["order_id"], "by": "autotrader",
            "plain": "auto (paper): buy %s %s bracket" % (rec["qty"], sym)})
        tmp = path + ".tmp"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
        os.replace(tmp, path)

    def flatten(self, ny, flat_t, close_t, now_utc):
        st = self.state
        if st["flattened"] or ny < flat_t or ny >= close_t:
            return
        self.a.cancel_all()
        pos = self.a.positions()
        if pos:
            self.a.close_all()
        st["flattened"] = True
        st["flatten_at"] = ny.strftime("%H:%M")
        st.save()
        self.n.send("🔒 Koniec sesji: wszystko zamknięte", [
            ("Zamknięto: %s" % ", ".join("%s (%s szt.)" % (p["symbol"], p.get("qty")) for p in pos))
            if pos else "Brak otwartych pozycji."], notify.GREY)

    def report(self, ny, report_t, day):
        st = self.state
        if st["reported"] or ny < report_t:
            return
        if self.report_fn:
            self.report_fn(self, day)
        st["reported"] = True
        st.save()

