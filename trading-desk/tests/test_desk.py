import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from coach.next_focus import AREAS, pick
from coach.promote import promote
from desk import backtest as bt, paper, rules, skeptic
from desk.broker import Alpaca, Dry, Refused
from risk import gate


def walk(n, drift=0.0, seed=3, vol=0.01):
    r, x = random.Random(seed), [100.0]
    for _ in range(n):
        x.append(x[-1] * (1 + r.gauss(drift, vol)))
    return x


class Tests(unittest.TestCase):
    def test_trades_next_bar_and_pays_costs(self):
        pnl, pos, _ = bt.run([100, 110, 121, 121], [1, 1, 0, 0], 10)
        self.assertEqual(pos, [0, 1, 1, 0])
        self.assertAlmostEqual(pnl[1], 0.099)
        self.assertAlmostEqual(pnl[3], -0.001)

    def test_luck_bar_matches_article(self):
        self.assertAlmostEqual(bt.luck_bar(10000), 3.86, places=2)

    def test_tester_can_say_no_and_yes(self):
        def t(closes):
            return bt.tstat(bt.run(closes, rules.above_sma(closes, 50), 10)[0])
        self.assertLess(t(walk(20000)), 3)
        r, x, d = random.Random(1), [100.0], 1               # planted trend: long up and down phases
        for i in range(20000):
            d = -d if i % 500 == 0 else d
            x.append(x[-1] * (1 + d * 0.002 + r.gauss(0, 0.01)))
        self.assertGreater(t(x), 3)

    def test_no_rule_peeks_and_second_backtest_agrees(self):
        x = walk(3000)
        for name in rules.RULES:
            self.assertFalse(skeptic.peeks(name, "SPY", x), name)
            sig = rules.signal(name, "SPY", x)
            total = bt.growth(bt.run(x, sig, 25)[0])
            self.assertTrue(skeptic.agree(total, skeptic.second_opinion(x, sig, 25)), name)

    def test_peeking_is_caught(self):
        rules.RULES["cheat"] = ("1h", lambda x: [int(b > a) for a, b in zip(x, x[1:])] + [0], "")
        try:
            self.assertTrue(skeptic.peeks("cheat", "SPY", walk(500)))
        finally:
            del rules.RULES["cheat"]

    def test_stop_leaves_and_waits_for_reset(self):
        self.assertEqual(bt.with_stop([1, 1, 1, 1, 0, 1], [100, 99, 89, 100, 100, 100], [0.1] * 6), [1, 1, 0, 0, 0, 1])

    def test_gate(self):
        ok = dict(equity=10000, peak=10000, day_start=10000, entry=44000, stop=41000, spread_bps=5, data_age_s=1)
        self.assertAlmostEqual(gate.pre_trade(**ok)[0], 0.016667, places=5)
        self.assertAlmostEqual(gate.pre_trade(**{**ok, "peak": 10753})[0], 0.008333, places=5)
        for bad in ({"peak": 12000}, {"stop": 45000}, {"spread_bps": 80}, {"data_age_s": 999}, {"day_start": 10300},
                    {"spread_bps": -1}, {"equity": math.nan}):
            self.assertEqual(gate.pre_trade(**{**ok, **bad})[0], 0, bad)

    def test_promotion_counts_tries(self):
        r = random.Random(5)
        a = [r.gauss(0, 0.01) for _ in range(5000)]
        b = [x + 0.0005 + r.gauss(0, 0.001) for x in a]
        self.assertEqual(promote(a, b, 10)[0], bt.tstat(b) > 3)
        self.assertFalse(promote(a, a, 10)[0])
        self.assertIn(pick({k: {"wins": 0, "losses": 0} for k in AREAS}), AREAS)

    def _pass(self, state, closes, folder):
        now = 1_800_000_000
        bars = [(now - 3600 * (len(closes) - i), c) for i, c in enumerate(closes)]
        broker = Dry(state, {s: closes[-1] for s in paper.SYMBOLS})
        paper.step(broker, state, {s: bars for s in paper.SYMBOLS}, folder, now, log=lambda *_: None)
        return broker

    def test_paper_buys_holds_stops_and_resets(self):
        with tempfile.TemporaryDirectory() as d:
            up, state = [100 + i * 0.01 + (i % 2) for i in range(1000)], {}
            b = self._pass(state, up, Path(d))
            self.assertTrue(all(b.position(s) for s in paper.SYMBOLS))
            self.assertLess(b.s["pos"]["BTC-USD"][0] * up[-1], 0.301 * 100000)
            state = json.loads(json.dumps(state))
            self._pass(state, up + [up[-1]], Path(d))
            state["marks"]["BTC-USD"]["stop"] = 1e9                       # force the stop
            b = self._pass(state, up + [up[-1]], Path(d))
            self.assertIsNone(b.position("BTC-USD"))
            b = self._pass(state, up + [up[-1]], Path(d))
            self.assertIsNone(b.position("BTC-USD"))                      # stays out until the rule resets
            b = self._pass(state, up + [50], Path(d))
            self.assertFalse(b.s["pos"])
            self.assertFalse(state["marks"]["BTC-USD"]["blocked"])
            self.assertEqual(len((Path(d) / "trades.csv").read_text().splitlines()), 7)

    def test_alpaca_paper_only_and_own_account_only(self):
        with self.assertRaises(Refused):
            Alpaca("AKLIVE", "x")
        with self.assertRaises(Refused):
            Alpaca("PK1", "x", http=lambda *a: (200, [{"client_order_id": "abc", "symbol": "TSLA"}])).check_own_account()

    def test_alpaca_order_waits_for_fill(self):
        calls = []

        def http(method, url, headers, body=None):
            calls.append((method, url, body))
            return (200, {"id": "1", "status": "new"}) if method == "POST" else \
                (200, {"id": "1", "status": "filled", "filled_avg_price": "101.5"})
        a = Alpaca("PK1", "x", http=http, sleep=lambda s: None)
        self.assertEqual(a.order("BTC-USD", "buy", 0.5, "desk-1"), 101.5)
        self.assertEqual(calls[0][2]["symbol"], "BTC/USD")
        self.assertTrue(all(u.startswith("https://paper-api.alpaca.markets/") for _, u, _ in calls))


if __name__ == "__main__":
    unittest.main()
