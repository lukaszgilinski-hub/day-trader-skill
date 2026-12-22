"""Autotrader tests: offline, on the TSLA 2026-10-19 fixtures and a fake Alpaca."""

import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from autotrader import clock, journal, pipeline, report  # noqa: E402
from autotrader.alpaca import Alpaca, AlpacaError, money  # noqa: E402
from autotrader.engine import Engine  # noqa: E402
from autotrader.notify import Notifier  # noqa: E402
from autotrader.pipeline import evaluate, news_blockers  # noqa: E402
from autotrader.settings import PAPER_URL, SafetyError, Settings, assert_paper, load_env, merge_config  # noqa: E402
from autotrader.skills import SkillRunner  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
DAY = "2026-10-19"
NOW_NY = "2026-10-19 10:15"


def utc(ny_hhmm, day=DAY):
    return clock.ny_to_utc(datetime.datetime.strptime("%s %s" % (day, ny_hhmm), "%Y-%m-%d %H:%M"))


def offline_extra(name, args):
    if name == "entry":
        return ["--offline", os.path.join(FIX, "trader-entry", "TSLA-2026-10-19-5m.json"), "--now", NOW_NY]
    if name == "exit":
        return ["--now", NOW_NY]
    if name == "news":
        return ["--offline", os.path.join(FIX, "trader-news"), "--now", "2026-10-19T14:15:00Z"]
    if name == "timemachine":
        return ["--offline", os.path.join(FIX, "trader-timemachine", "TSLA-60d5m.json.gz"), "--now", NOW_NY,
                "--replays", "2000"]
    if name == "budget":
        return ["--now", NOW_NY]
    if name == "risk":
        return ["--now", NOW_NY, "--today", DAY]
    if name == "scanner" and args and args[0] == "orb":
        return ["--offline", os.path.join(FIX, "trader-scanner", "wall5m-2026-10-19.json.gz"), "--now", NOW_NY,
                "--min-price", "0"]
    if name == "scanner" and args and args[0] == "universe":
        return ["--offline", os.path.join(FIX, "trader-scanner", "symdir")]
    if name == "scanner" and args and args[0] == "daily":
        return ["--offline", os.path.join(FIX, "trader-scanner", "daily-spark-2026-10-19.json"),
                "--now", "2026-10-19 09:00"]
    return []


class FakeAlpaca:
    def __init__(self, price=364.5, session=("09:30", "16:00")):
        self.price = price
        self.price_time = None          # set per tick by the tests: a fresh IEX trade
        self.by_coid = {}
        self.cancelled_orders = []
        self.close_fail = []
        self.session = session
        self.submitted, self.closed_all, self.cancelled, self.closed = [], 0, 0, []
        self.pos = {}
        self.equity, self.last_equity = 100000.0, 100000.0
        self.cash = 100000.0
        self.fill_list, self.order_list = [], []

    def calendar(self, start, end):
        return [] if self.session is None else [{"date": start, "open": self.session[0], "close": self.session[1]}]

    def positions(self):
        return [dict(symbol=s, **p) for s, p in self.pos.items()]

    def orders(self, status="all", after=None):
        return [o for o in self.order_list if status == "all" or o.get("status") in ("new", "accepted")]

    def account(self):
        return {"equity": str(self.equity), "last_equity": str(self.last_equity), "cash": str(self.cash), "status": "ACTIVE"}

    def most_actives(self, top=100):
        return ["TSLA"]

    def latest_price(self, sym):
        return self.price, self.price_time

    def submit_bracket(self, symbol, qty, take_profit, stop_loss, client_order_id, limit_price=None):
        if any(o["client_order_id"] == client_order_id for o in self.submitted):
            raise AlpacaError(422, "client_order_id must be unique")
        o = {"id": "o%d" % (len(self.submitted) + 1), "symbol": symbol, "qty": qty, "tp": float(take_profit),
             "sl": float(stop_loss), "client_order_id": client_order_id, "limit": limit_price, "status": "new",
             "legs": [{"id": "tp%d" % (len(self.submitted) + 1), "type": "limit", "status": "held"},
                      {"id": "sl%d" % (len(self.submitted) + 1), "type": "stop", "status": "held"}]}
        self.submitted.append(o)
        self.by_coid[client_order_id] = o
        return o

    def order_by_client_id(self, coid):
        return self.by_coid.get(coid)

    def order(self, oid):
        return next((o for o in self.submitted if o["id"] == oid), None)

    def cancel_order(self, oid):
        self.cancelled_orders.append(oid)

    def cancel_all(self):
        self.cancelled += 1

    def close_all(self):
        self.closed_all += 1
        if self.close_fail:
            return list(self.close_fail)
        self.pos = {}
        return []

    def close_position(self, sym):
        self.closed.append(sym)
        self.pos.pop(sym, None)

    def fills(self, date=None, after=None):
        return self.fill_list

    def portfolio_history(self, *a):
        return {"timestamp": [1760832000, 1760918400], "equity": [100000, 100020]}

    def bars(self, sym, start, end, timeframe="5Min"):
        return [{"t": "2026-10-19T14:10:00Z", "o": 362, "h": 365, "l": 361.5, "c": 364.18, "v": 1},
                {"t": "2026-10-19T14:15:00Z", "o": 364.2, "h": 371, "l": 364, "c": 370.5, "v": 1}]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, "trader"))
        with open(os.path.join(self.tmp, "trader", "config.json"), "w") as fh:
            json.dump({"flat_by": "15:50"}, fh)
        self.s = Settings.load(self.tmp, environ={})
        self.runner = SkillRunner(self.tmp, skills_root=ROOT, extra_args=offline_extra)
        self.logs = []
        self.n = Notifier("", log=self.logs.append)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def day(self, fake, times, e=None):
        e = e or self.engine(fake)
        out = []
        for t in times:
            fake.price_time = utc(t).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
            out.append(e.tick(utc(t)))
        return e, out

    def engine(self, fake):
        return Engine(self.s, fake, self.runner, self.n, log=self.logs.append, report_fn=report.daily_report)


class TestSafety(unittest.TestCase):
    def test_live_url_refused(self):
        with self.assertRaises(SafetyError):
            Alpaca("PKX", "s", "https://api.alpaca.markets")

    def test_live_key_refused(self):
        with self.assertRaises(SafetyError):
            assert_paper(PAPER_URL, "AKLIVEKEY")

    def test_paper_flag_false_refused(self):
        with self.assertRaises(SafetyError):
            assert_paper(PAPER_URL, "PK1", False)

    def test_missing_keys_refused(self):
        with self.assertRaises(SafetyError):
            Alpaca("", "", PAPER_URL)

    def test_bracket_body_and_guards(self):
        calls = []

        def http(method, url, headers, body=None):
            calls.append((method, url, body))
            return 200, {"id": "x"}
        a = Alpaca("PK1", "s", http=http)
        a.submit_bracket("tsla", 8, 370.04, 358.32, "at-2026-10-19-TSLA")
        m, url, body = calls[0]
        self.assertEqual((m, url), ("POST", PAPER_URL + "/v2/orders"))
        self.assertEqual(body["order_class"], "bracket")
        self.assertEqual(body["qty"], "8")
        self.assertEqual(body["take_profit"], {"limit_price": "370.04"})
        self.assertEqual(body["stop_loss"], {"stop_price": "358.32"})
        self.assertEqual(body["time_in_force"], "day")
        with self.assertRaises(SafetyError):
            a.submit_bracket("TSLA", 8, 350, 358.32, "x")
        with self.assertRaises(SafetyError):
            a.submit_bracket("TSLA", 0, 370, 358.32, "x")
        self.assertEqual(money(0.51234), "0.5123")

    def test_post_never_retried(self):
        n = []

        def http(method, url, headers, body=None):
            n.append(1)
            raise OSError("reset")
        a = Alpaca("PK1", "s", http=http, sleep=lambda s: None)
        with self.assertRaises(AlpacaError):
            a.submit_bracket("TSLA", 1, 370, 358, "x")
        self.assertEqual(len(n), 1)
        n.clear()
        with self.assertRaises(AlpacaError):
            a.clock()
        self.assertEqual(len(n), 3)

    def test_env_parsing(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, ".env")
        with open(p, "w") as fh:
            fh.write('# c\nALPACA_API_KEY="PKABC"\nexport ALPACA_SECRET_KEY=xyz # note\n\nBAD\n')
        self.assertEqual(load_env(p), {"ALPACA_API_KEY": "PKABC", "ALPACA_SECRET_KEY": "xyz"})
        shutil.rmtree(d)

    def test_config_merge_keeps_autotrader_defaults(self):
        c = merge_config({"autotrader": {"target": "1R"}, "budget": 2000})
        self.assertEqual(c["autotrader"]["target"], "1R")
        self.assertEqual(c["autotrader"]["max_open_positions"], 5)
        self.assertEqual(c["budget"], 2000)


class TestPipeline(Base):
    def test_tsla_passes_with_bracket(self):
        d = evaluate("TSLA", 364.5, self.runner, self.s, utc("10:15"))
        self.assertTrue(d.ok, d)
        self.assertEqual(d.order["order_class"], "bracket")
        self.assertEqual(d.order["stop_loss_stop_price"], "358.32")
        self.assertGreater(float(d.order["take_profit_limit_price"]), 375)  # 2R target
        self.assertLessEqual(d.risk["max_loss"], 300)
        self.assertLessEqual(int(d.order["qty"]) * d.limit, 17000)

    def test_chase_guard(self):
        d = evaluate("TSLA", 369.0, self.runner, self.s, utc("10:15"))
        self.assertFalse(d.ok)
        self.assertEqual(d.step, "chase")

    def test_price_below_stop(self):
        d = evaluate("TSLA", 358.0, self.runner, self.s, utc("10:15"))
        self.assertEqual(d.step, "chase")

    def test_stale_breakout_rejected(self):
        self.s.auto["max_trigger_age_min"] = -1
        d = evaluate("TSLA", 364.5, self.runner, self.s, utc("10:15"))
        self.assertEqual(d.step, "entry")

    def test_time_machine_gate(self):
        self.s.auto["min_avg_r"] = 5
        d = evaluate("TSLA", 364.5, self.runner, self.s, utc("10:15"))
        self.assertEqual(d.step, "timemachine")

    def test_risk_block_propagates(self):
        os.makedirs(os.path.join(self.tmp, "trader", "state"))
        placed = [{"date": DAY, "symbol": s, "side": "buy", "status": "placed", "kind": "entry", "qty": 1,
                   "max_loss": 10, "at": DAY + "T09:50:00"} for s in "ABCDEFGH"]
        with open(os.path.join(self.tmp, "trader", "state", "broker.json"), "w") as fh:
            json.dump({"orders": placed}, fh)
        d = evaluate("TSLA", 364.5, self.runner, self.s, utc("10:15"))
        self.assertEqual(d.step, "risk")
        self.assertIn("BLOCK", d.reason)

    def test_news_blockers(self):
        items = [{"touches": ["TSLA"], "tags": ["halt"], "title": "TSLA halted"},
                 {"touches": ["AAPL"], "tags": ["halt"], "title": "other"},
                 {"ticker": "TSLA", "kind": "filing", "items": ["4.02"], "tags": [], "form": "8-K"}]
        b = news_blockers(items, "TSLA", ["halt"], ["1.03", "4.02"])
        self.assertEqual(len(b), 2)


class TestEngine(Base):
    def with_positions(self, fake, n):
        """An engine that already holds n positions of $17,000 from today."""
        e = self.engine(fake)
        e._load(DAY)["carry_checked"] = True
        for sym in ["AAA", "BBB", "CCC", "DDD", "EEE"][:n]:
            fake.pos[sym] = {"qty": "170", "avg_entry_price": "100", "cost_basis": "17000"}
            e.state["entered"][sym] = {"order_id": "z" + sym, "state": "placed"}
        fake.cash = 100000 - 17000.0 * n
        return e

    def test_fifth_position_fits_and_sixth_does_not(self):
        fake = FakeAlpaca()
        e = self.with_positions(fake, 4)
        self.day(fake, ["10:16"], e)
        self.assertEqual([o["symbol"] for o in fake.submitted], ["TSLA"], e.state["skipped"])
        with open(os.path.join(self.tmp, "trader", "state", "portfolio.json")) as fh:
            pf = json.load(fh)
        self.assertEqual((pf["cash"], len(pf["positions"])), (32000.0, 4))

    def test_order_shrinks_to_the_cash_left(self):
        fake = FakeAlpaca()
        e = self.with_positions(fake, 4)
        fake.cash = 16000.0                                # $10,000 of it is the buffer
        self.day(fake, ["10:16"], e)
        o = fake.submitted[0]
        self.assertLessEqual(o["qty"] * o["limit"], 6000)

    def three_hits(self, evaluated):
        """The scan finds TSLA, BBB, CCC; every one passes the pipeline with a $16,800 order."""
        real_run, real_eval = self.runner.run, pipeline.evaluate

        def run(name, args, **k):
            r = real_run(name, args, **k)
            if name == "scanner" and args[0] == "orb":
                r.data["hits"] = [{"symbol": s, "bar_index": 8, "pct_over": i + 1} for i, s in enumerate(["TSLA", "BBB", "CCC"])]
            return r

        def fake_eval(sym, get_price, runner, settings, now, portfolio=None):
            with open(settings.path(*portfolio.split("/"))) as fh:
                evaluated.append((sym, json.load(fh)))
            return pipeline.Decision(sym, True, "PASS", "risk", price=100.0, limit=100.0,
                                     order={"qty": "168", "stop_loss_stop_price": "98.50", "take_profit_limit_price": "103"},
                                     plan={"entry": 100, "stop": 98.5, "target": 103}, risk={"max_loss": 252.0})
        self.runner.run, pipeline.evaluate = run, fake_eval
        self.addCleanup(setattr, pipeline, "evaluate", real_eval)

    def test_several_orders_in_one_scan_never_spend_cash_twice(self):
        fake, seen = FakeAlpaca(), []
        self.three_hits(seen)
        e, _ = self.day(fake, ["10:16"])
        self.assertEqual([o["symbol"] for o in fake.submitted], ["TSLA", "BBB", "CCC"], self.logs)
        # Alpaca's lists still show nothing: the orders sent a moment ago count anyway
        self.assertEqual([(s, p["cash"], len(p["positions"])) for s, p in seen],
                         [("TSLA", 100000.0, 0), ("BBB", 83200.0, 1), ("CCC", 66400.0, 2)])

    def test_daily_loss_during_a_scan_stops_it(self):
        fake, seen = FakeAlpaca(), []
        self.three_hits(seen)
        real = fake.submit_bracket

        def crash(*a, **k):
            fake.equity = 98000.0
            return real(*a, **k)
        fake.submit_bracket = crash
        e, _ = self.day(fake, ["10:16"])
        self.assertEqual(len(fake.submitted), 1)
        self.assertIn("limit straty", e.state["halted"])

    def test_scan_stops_at_five_positions(self):
        fake, seen = FakeAlpaca(), []
        e = self.with_positions(fake, 4)
        self.three_hits(seen)
        self.day(fake, ["10:16"], e)
        self.assertEqual([o["symbol"] for o in fake.submitted], ["TSLA"])

    def test_scan_stops_at_the_daily_trade_limit(self):
        self.s.config["max_trades_per_day"] = 2
        fake, seen = FakeAlpaca(), []
        self.three_hits(seen)
        self.day(fake, ["10:16"])
        self.assertEqual(len(fake.submitted), 2)

    def test_exposure_counts_each_symbol_once(self):
        fake = FakeAlpaca()
        e = self.with_positions(fake, 1)
        e.state["entered"]["BBB"] = {"state": "unknown", "qty": 10, "limit": 50.0}
        e.state["entered"]["CCC"] = {"state": "rejected", "qty": 10, "limit": 50.0}
        fake.order_list = [
            {"symbol": "AAA", "side": "buy", "status": "new", "qty": "200", "filled_qty": "170", "limit_price": "100"},
            {"symbol": "AAA", "side": "sell", "status": "new", "qty": "170", "limit_price": "110"}]
        held, cash = e.exposure()
        self.assertEqual(sorted(held), ["AAA", "BBB"])
        self.assertEqual(held["AAA"]["qty"], 200)
        self.assertEqual(cash, 83000 - 30 * 100 - 500)

    def test_price_age_is_measured_at_the_end_of_a_slow_scan(self):
        fake = FakeAlpaca()
        e = self.engine(fake)
        e._load(DAY)
        now = utc("10:16")
        e._tick_t0 -= 90                                   # this tick has been running for 90 seconds
        fake.price_time = (now + datetime.timedelta(seconds=88)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(e.fresh_price("TSLA", {}, e._later(now)), (364.5, "alpaca-iex"))

    def test_live_page_shows_every_open_position(self):
        from autotrader.live import LivePage
        fake = FakeAlpaca()
        e = self.with_positions(fake, 3)
        e.state["known_positions"] = {"AAA": "170", "BBB": "170", "CCC": "170"}
        LivePage(self.s)(e, clock.to_ny(utc("10:20")), utc("10:20"))
        with open(os.path.join(self.tmp, "reports", "live.html"), encoding="utf-8") as fh:
            page = fh.read()
        for sym in ("AAA", "BBB", "CCC"):
            self.assertIn("<h2>%s</h2>" % sym, page)

    def test_full_day(self):
        fake = FakeAlpaca()
        e, out = self.day(fake, ["09:00", "09:40", "10:16"])
        self.assertTrue(e.state["premarket_done"])
        self.assertEqual(len(fake.submitted), 1, self.logs)
        o = fake.submitted[0]
        self.assertEqual((o["symbol"], o["client_order_id"]), ("TSLA", "at-2026-10-19-TSLA"))
        self.assertLess(o["sl"], 364.5)
        self.assertGreater(o["tp"], 364.5)
        # recorded for trader-risk
        with open(os.path.join(self.tmp, "trader", "state", "broker.json")) as fh:
            rec = json.load(fh)["orders"][0]
        self.assertEqual((rec["status"], rec["kind"], rec["date"]), ("placed", "entry", DAY))
        # fill appears, then the stop or target closes it
        self.assertGreater(o["limit"], 364.5)
        self.assertLess(o["limit"], 364.18 + 0.25 * 5.86 + 0.01)
        fake.pos["TSLA"] = {"qty": str(o["qty"]), "avg_entry_price": "364.50"}
        o["status"] = "filled"
        o["legs"][0]["status"] = "new"
        self.day(fake, ["10:17"], e)
        self.assertTrue(any("Kupione" in t for t, _ in self.n.sent))
        # same slot again or later scans: no second TSLA order
        self.day(fake, ["10:21"], e)
        self.assertEqual(len(fake.submitted), 1)
        self.assertEqual(fake.cancelled_orders, [])         # filled: nothing cancelled
        self.assertEqual(fake.closed, [])                   # protected: legs alive
        fake.fill_list = [
            {"id": "f1", "symbol": "TSLA", "side": "buy", "qty": str(o["qty"]), "price": "364.50",
             "transaction_time": "2026-10-19T14:16:05Z", "order_id": "o1"},
            {"id": "f2", "symbol": "TSLA", "side": "sell", "qty": str(o["qty"]), "price": str(o["tp"]),
             "transaction_time": "2026-10-19T15:30:00Z", "order_id": "leg-tp"}]
        fake.order_list = [{"id": "o1", "side": "buy", "status": "filled",
                            "legs": [{"id": "leg-tp", "type": "limit"}, {"id": "leg-sl", "type": "stop"}]}]
        fake.pos = {}
        e.tick(utc("11:31"))
        self.assertTrue(any("Zamknięte: TSLA" in t for t, _ in self.n.sent))
        self.assertTrue(any("cel" in b for t, b in self.n.sent if "Zamknięte" in t))
        e.tick(utc("15:50"))
        self.assertEqual(fake.cancelled, 1)
        e.tick(utc("15:51"))
        self.assertEqual(fake.cancelled, 1)          # once
        self.assertEqual(e.tick(utc("16:11")), "done")
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "reports", "%s.html" % DAY)))
        trades = journal.load(os.path.join(self.tmp, "trader", "journal.json"))
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["exit_reason"], "target")
        self.assertEqual(trades[0]["status"], "clean")
        self.assertGreater(trades[0]["r"], 1.5)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "trader", "trades", "%s-TSLA.json" % DAY)))

    def test_restart_does_not_reenter(self):
        fake = FakeAlpaca()
        self.day(fake, ["09:00", "10:16"])
        self.assertEqual(len(fake.submitted), 1)
        e2 = self.engine(fake)                       # a fresh process, same day
        self.day(fake, ["10:21", "10:26"], e2)
        self.assertEqual(len(fake.submitted), 1)

    def test_stop_file_blocks_entries(self):
        open(os.path.join(self.tmp, "trader", "STOP"), "w").close()
        fake = FakeAlpaca()
        e, _ = self.day(fake, ["09:00", "10:16"])
        self.assertEqual(fake.submitted, [])
        self.assertIn("STOP", e.state["entries_status"])

    def test_disabled(self):
        self.s.auto["enabled"] = False
        fake = FakeAlpaca()
        self.day(fake, ["10:16"])
        self.assertEqual(fake.submitted, [])

    def test_daily_loss_stops_entries(self):
        fake = FakeAlpaca()
        fake.equity = 98500.0
        e, _ = self.day(fake, ["09:00", "10:16"])
        self.assertEqual(fake.submitted, [])
        self.assertIn("limit", e.state["halted"])

    def test_open_position_blocks_new_entry(self):
        fake = FakeAlpaca()
        e = self.with_positions(fake, 5)
        self.day(fake, ["10:16"], e)
        self.assertEqual(fake.submitted, [])
        self.assertIn("maks. 5 naraz", e.state["entries_status"])

    def test_early_close(self):
        fake = FakeAlpaca(session=("09:30", "13:00"))
        e, _ = self.day(fake, ["12:31"])
        self.assertIn("po oknie", e.state["entries_status"])
        self.day(fake, ["12:50"], e)
        self.assertEqual(fake.cancelled, 1)

    def test_start_during_session_skips_daily_scan(self):
        fake = FakeAlpaca()
        e, _ = self.day(fake, ["10:16"])
        self.assertTrue(e.state["premarket_done"])
        self.assertEqual(e.state["watchlist"], [])
        self.assertTrue(any("w trakcie sesji" in t for t, _ in self.n.sent))
        self.assertEqual(len(fake.submitted), 1)          # still trades the most active stocks

    def test_no_session(self):
        fake = FakeAlpaca(session=None)
        e = self.engine(fake)
        self.assertEqual(e.tick(utc("10:16")), "closed")

    def test_carry_over_closed_and_excluded(self):
        fake = FakeAlpaca()
        fake.pos["NVDA"] = {"qty": "3", "avg_entry_price": "100"}
        e, _ = self.day(fake, ["09:00"])
        self.assertEqual(fake.closed, [])            # before the open: wait
        self.day(fake, ["09:31"], e)
        self.assertEqual(fake.closed, ["NVDA"])
        self.assertEqual(e.state["carry_closed"], ["NVDA"])

    def test_error_in_phase_does_not_stop_others(self):
        fake = FakeAlpaca()

        def boom(*a):
            raise OSError("network down")
        fake.most_actives = boom
        fake.positions = boom
        e, _ = self.day(fake, ["15:50"])
        self.assertEqual(fake.cancelled, 1)          # flatten still ran (positions failed after cancel)
        self.assertTrue(any("Błąd" in t for t, _ in self.n.sent))


class TestReviewFixes(Base):
    def test_stale_price_skips(self):
        fake = FakeAlpaca()
        e = self.engine(fake)
        fake.price_time = utc("10:05").strftime("%Y-%m-%dT%H:%M:%SZ")   # 11 minutes old
        e.tick(utc("09:00"))
        e.tick(utc("10:16"))
        self.assertEqual(fake.submitted, [])
        self.assertTrue(any(x["step"] == "price" for x in e.state["skipped"]))

    def test_network_error_after_acceptance_is_recovered(self):
        fake = FakeAlpaca()
        real = fake.submit_bracket

        def lost_reply(*a, **k):
            real(*a, **k)
            raise AlpacaError("network", "timed out")
        fake.submit_bracket = lost_reply
        e, _ = self.day(fake, ["09:00", "10:16"])
        rec = e.state["entered"]["TSLA"]
        self.assertEqual(rec["order_id"], "o1")
        self.assertIn("plan", rec)
        with open(os.path.join(self.tmp, "trader", "state", "broker.json")) as fh:
            self.assertEqual(len(json.load(fh)["orders"]), 1)

    def test_lost_order_found_on_a_later_tick(self):
        fake = FakeAlpaca()
        real = fake.submit_bracket
        hidden = {}

        def lost(*a, **k):
            o = real(*a, **k)
            hidden[o["client_order_id"]] = fake.by_coid.pop(o["client_order_id"])   # not visible yet
            raise AlpacaError("network", "timed out")
        fake.submit_bracket = lost
        e, _ = self.day(fake, ["09:00", "10:16"])
        rec = e.state["entered"]["TSLA"]
        self.assertEqual(rec["state"], "unknown")
        self.s.config["max_trades_per_day"] = 1          # an unknown order counts as a trade
        self.assertIn("limit", e.entries_allowed(clock.to_ny(utc("10:30")), clock.at(datetime.date(2026, 10, 19), "09:30"),
                                                 clock.at(datetime.date(2026, 10, 19), "16:00")))
        fake.by_coid.update(hidden)
        self.day(fake, ["10:17"], e)
        self.assertEqual(rec["state"], "placed")
        self.assertEqual(rec["order_id"], "o1")
        self.assertTrue(any("Zlecenie" in t for t, _ in self.n.sent))

    def test_partial_fill_gets_a_moment_to_complete(self):
        fake = FakeAlpaca()
        e, _ = self.day(fake, ["09:00", "10:16"])
        o = fake.submitted[0]
        o["status"], o["filled_qty"] = "partially_filled", "3"
        fake.pos["TSLA"] = {"qty": "3", "avg_entry_price": "364.5"}
        e.tick(utc("10:16") + datetime.timedelta(seconds=20))
        self.assertEqual((fake.cancelled_orders, fake.closed), ([], []))

    def test_unfilled_entry_gives_back_its_risk_and_trade(self):
        fake = FakeAlpaca()
        self.s.config["max_trades_per_day"] = 1
        e, _ = self.day(fake, ["09:00", "10:16"])
        self.assertIn("limit", e.state["entries_status"] + str(e.entries_allowed(
            clock.to_ny(utc("10:30")), clock.at(datetime.date(2026, 10, 19), "09:30"),
            clock.at(datetime.date(2026, 10, 19), "16:00"))))
        fake.submitted[0]["status"] = "canceled"
        self.day(fake, ["10:19"], e)
        self.assertEqual(e.state["entered"]["TSLA"]["state"], "not_filled")
        self.assertIsNone(e.entries_allowed(clock.to_ny(utc("10:30")), clock.at(datetime.date(2026, 10, 19), "09:30"),
                                            clock.at(datetime.date(2026, 10, 19), "16:00")))
        with open(os.path.join(self.tmp, "trader", "state", "broker.json")) as fh:
            self.assertEqual(json.load(fh)["orders"][0]["status"], "canceled")

    def test_seen_halt_news_still_blocks(self):
        real = self.runner.run

        def run(name, args, **k):
            r = real(name, args, **k)
            if name == "news":                        # what news.py prints when nothing is new
                r.code, r.data = 1, {"items": [{"touches": ["TSLA"], "tags": ["halt"], "title": "halted", "new": False}]}
            return r
        self.runner.run = run
        self.assertEqual(evaluate("TSLA", 364.5, self.runner, self.s, utc("10:15")).step, "news")

    def test_files_of_another_trade_are_refused(self):
        real = self.runner.run

        def run(name, args, **k):
            r = real(name, args, **k)
            if name == "budget":                      # someone sized another stock by hand meanwhile
                p = os.path.join(self.tmp, "trader", "orders.json")
                with open(p) as fh:
                    doc = json.load(fh)
                doc["orders"][0]["symbol"] = "NVDA"
                with open(p, "w") as fh:
                    json.dump(doc, fh)
            return r
        self.runner.run = run
        d = evaluate("TSLA", 364.5, self.runner, self.s, utc("10:15"))
        self.assertEqual((d.ok, d.step), (False, "budget"))

    def test_cut_off_reply_is_a_network_error(self):
        import http.client

        def broken(*a, **k):
            raise http.client.IncompleteRead(b"")
        with self.assertRaises(AlpacaError):
            Alpaca("PK1", "s", http=broken, sleep=lambda s: None).clock()

    def test_locked_csv_does_not_stop_the_report(self):
        os.makedirs(os.path.join(self.tmp, "trader", "journal.csv"))      # cannot be opened for writing
        self.assertEqual(len(journal.merge(os.path.join(self.tmp, "trader", "journal.json"),
                                           [{"id": "1", "entry_time": "x", "status": "clean"}])), 1)

    def test_partial_fill_is_cancelled_and_closed(self):
        fake = FakeAlpaca()
        e, _ = self.day(fake, ["09:00", "10:16"])
        o = fake.submitted[0]
        o["status"] = "partially_filled"
        o["filled_qty"] = "3"
        fake.pos["TSLA"] = {"qty": "3", "avg_entry_price": "364.5"}
        self.day(fake, ["10:17"], e)
        self.assertEqual(fake.cancelled_orders, ["o1"])
        self.assertEqual(fake.closed, ["TSLA"])
        self.assertIn("częściowe", e.state["entered"]["TSLA"]["done"])

    def test_found_but_rejected_is_not_announced(self):
        fake = FakeAlpaca()
        real = fake.submit_bracket

        def lost(*a, **k):
            o = real(*a, **k)
            o["status"] = "rejected"
            raise AlpacaError("network", "timed out")
        fake.submit_bracket = lost
        e, _ = self.day(fake, ["09:00", "10:16"])
        self.assertEqual(e.state["entered"]["TSLA"]["state"], "rejected")
        self.assertFalse(any("Zlecenie" in t for t, _ in self.n.sent))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "trader", "state", "broker.json")))

    def test_guard_error_on_one_symbol_still_checks_others(self):
        fake = FakeAlpaca()
        e = self.engine(fake)
        e._load(DAY)["carry_checked"] = True
        e.state["premarket_done"] = True
        e.state["entered"] = {"AAA": {"order_id": "bad", "client_order_id": "c1", "state": "placed"},
                              "TSLA": {"order_id": "o9", "client_order_id": "c2", "state": "placed"}}
        fake.submitted.append({"id": "o9", "status": "filled", "legs": [{"id": "l", "type": "stop", "status": "canceled"}]})
        real = fake.order

        def order(oid):
            if oid == "bad":
                raise AlpacaError(503, "busy")
            return real(oid)
        fake.order = order
        fake.pos["TSLA"] = {"qty": "1"}
        self.day(fake, ["11:00", "11:01"], e)
        self.assertEqual(fake.closed, ["TSLA"])

    def test_replaced_leg_follows_the_replacement(self):
        fake = FakeAlpaca()
        e = self.engine(fake)
        e._load(DAY)["carry_checked"] = True
        e.state["premarket_done"] = True
        e.state["entered"] = {"TSLA": {"order_id": "o9", "client_order_id": "c2", "state": "placed"}}
        fake.submitted += [{"id": "o9", "status": "filled",
                            "legs": [{"id": "l1", "status": "replaced", "replaced_by": "l2"}]},
                           {"id": "l2", "status": "canceled"}]
        fake.pos["TSLA"] = {"qty": "1"}
        self.day(fake, ["11:00", "11:01"], e)
        self.assertEqual(fake.closed, ["TSLA"])

    def test_rejected_order_does_not_use_a_trade(self):
        fake = FakeAlpaca()

        def reject(*a, **k):
            raise AlpacaError(422, "asset not tradable")
        fake.submit_bracket = reject
        e, _ = self.day(fake, ["09:00", "10:16"])
        self.assertEqual(e.state["entered"]["TSLA"]["state"], "rejected")
        self.assertIsNone(e.entries_allowed(clock.to_ny(utc("10:30")), clock.at(datetime.date(2026, 10, 19), "09:30"),
                                            clock.at(datetime.date(2026, 10, 19), "16:00")))

    def test_flatten_retries_when_alpaca_refuses(self):
        fake = FakeAlpaca()
        fake.pos["TSLA"] = {"qty": "8"}
        fake.close_fail = ["TSLA (HTTP 403)"]
        e = self.engine(fake)
        e._load(DAY)["carry_checked"] = True
        e.state["entered"]["TSLA"] = {"x": 1}
        self.day(fake, ["15:50"], e)
        self.assertEqual(fake.closed_all, 1)
        self.assertTrue(any("odmówiła" in b for t, b in self.n.sent))
        self.day(fake, ["15:50"], e)                       # same minute: no hammering
        self.assertEqual(fake.closed_all, 1)
        fake.close_fail = []
        self.day(fake, ["15:51"], e)
        self.assertEqual(fake.closed_all, 2)
        self.assertEqual(fake.pos, {})
        self.day(fake, ["15:53"], e)
        self.assertEqual(fake.closed_all, 2)

    def test_unfilled_entry_is_cancelled(self):
        fake = FakeAlpaca()
        e, _ = self.day(fake, ["09:00", "10:16"])
        self.day(fake, ["10:17"], e)
        self.assertEqual(fake.cancelled_orders, [])
        self.day(fake, ["10:19"], e)
        self.assertEqual(fake.cancelled_orders, ["o1"])
        self.assertTrue(e.state["entered"]["TSLA"]["entry_cancelled"])

    def test_position_without_stop_is_closed(self):
        fake = FakeAlpaca()
        e, _ = self.day(fake, ["09:00", "10:16"])
        o = fake.submitted[0]
        o["status"] = "filled"
        for leg in o["legs"]:
            leg["status"] = "canceled"
        fake.pos["TSLA"] = {"qty": "8", "avg_entry_price": "364.5"}
        self.day(fake, ["10:17"], e)
        self.assertEqual(fake.closed, [])                  # grace period
        self.day(fake, ["10:18"], e)
        self.assertEqual(fake.closed, ["TSLA"])

    def test_failing_report_still_ends_the_day(self):
        fake = FakeAlpaca()
        e = self.engine(fake)

        def broken(*a):
            raise OSError("api down")
        e.report_fn = broken
        self.assertEqual(self.day(fake, ["16:11"], e)[1], ["running"])
        self.assertEqual(self.day(fake, ["17:15"], e)[1], ["done"])
        self.assertEqual(e.state["reported"], "failed")

    def test_second_instance_refused(self):
        from autotrader.lock import AlreadyRunning, SingleInstance
        path = os.path.join(self.tmp, "trader", "state", "x.lock")
        with SingleInstance(path):
            with self.assertRaises(AlreadyRunning):
                with SingleInstance(path):
                    pass
        with SingleInstance(path):
            pass

    def test_report_journals_overnight_trade_as_excluded(self):
        fake = FakeAlpaca()
        fake.fill_list = [
            {"id": "b1", "symbol": "NVDA", "side": "buy", "qty": "3", "price": "100", "order_id": "x",
             "transaction_time": "2026-10-16T14:00:00Z"},
            {"id": "s1", "symbol": "NVDA", "side": "sell", "qty": "3", "price": "98", "order_id": "y",
             "transaction_time": "2026-10-19T13:31:00Z"}]
        e, _ = self.day(fake, ["16:11"])
        trades = journal.load(os.path.join(self.tmp, "trader", "journal.json"))
        self.assertEqual([(t["symbol"], t["status"]) for t in trades], [("NVDA", "excluded")])


class TestJournal(unittest.TestCase):
    def test_partial_fills_are_one_trade(self):
        fills = [{"id": "b1", "symbol": "X", "side": "buy", "qty": "70", "price": "10", "order_id": "p",
                  "transaction_time": "2026-10-19T14:00:00Z"},
                 {"id": "b2", "symbol": "X", "side": "buy", "qty": "50", "price": "10.12", "order_id": "p",
                  "transaction_time": "2026-10-19T14:00:01Z"},
                 {"id": "s1", "symbol": "X", "side": "sell", "qty": "120", "price": "9.5", "order_id": "sl",
                  "transaction_time": "2026-10-19T15:00:00Z"}]
        t = journal.trades_from_fills(fills, {"sl": "stop"})
        self.assertEqual(len(t), 1)
        self.assertEqual(t[0]["qty"], 120)
        self.assertEqual(t[0]["entry"], 10.05)
        self.assertEqual(t[0]["exit_reason"], "stop")

    def test_fifo_and_overnight(self):
        fills = [{"id": "b1", "symbol": "X", "side": "buy", "qty": "10", "price": "10", "transaction_time": "2026-10-19T14:00:00Z"},
                 {"id": "s1", "symbol": "X", "side": "sell", "qty": "4", "price": "11", "transaction_time": "2026-10-19T15:00:00Z", "order_id": "a"},
                 {"id": "s2", "symbol": "X", "side": "sell", "qty": "6", "price": "9", "transaction_time": "2026-10-19T19:50:00Z", "order_id": "b"},
                 {"id": "b2", "symbol": "Y", "side": "buy", "qty": "1", "price": "5", "transaction_time": "2026-10-19T14:00:00Z"},
                 {"id": "s3", "symbol": "Y", "side": "sell", "qty": "1", "price": "6", "transaction_time": "2026-10-20T13:31:00Z", "order_id": "c"}]
        t = journal.trades_from_fills(fills, {"a": "target", "b": "flatten"}, {"X": {"risk_per_share": 1}})
        x = next(a for a in t if a["symbol"] == "X")
        self.assertEqual(x["pnl"], round(4 * 1 - 6 * 1, 2))
        self.assertEqual(x["exit_reason"], "flatten")
        self.assertEqual(x["r"], -0.2)
        y = next(a for a in t if a["symbol"] == "Y")
        self.assertEqual(y["status"], "excluded")
        s = journal.stats(t)
        self.assertEqual((s["trades"], s["excluded"]), (1, 1))

    def test_order_kinds(self):
        k = journal.order_kinds([{"id": "p", "side": "buy", "legs": [{"id": "l1", "type": "limit"},
                                                                     {"id": "l2", "type": "stop"}]},
                                 {"id": "m", "side": "sell"}])
        self.assertEqual(k, {"p": "entry", "l1": "target", "l2": "stop", "m": "flatten"})


class TestClock(unittest.TestCase):
    def test_warsaw(self):
        self.assertEqual(clock.pl(datetime.datetime(2026, 12, 19, 14, 30)), "15:30")
        self.assertEqual(clock.pl(datetime.datetime(2026, 7, 1, 13, 30)), "15:30")
        # the US is already on summer time, Poland not yet: 9:30 ET = 14:30 PL
        self.assertEqual(clock.pl(clock.ny_to_utc(datetime.datetime(2026, 3, 16, 9, 30))), "14:30")


if __name__ == "__main__":
    unittest.main()
