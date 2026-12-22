"""Tries to break every result: a second, differently written backtest, a peeking test and a placebo test."""

import random

from . import rules
from .backtest import growth


def second_opinion(closes, sig, bps):
    """Same trades booked as buys and sells on an account, not as returns per bar. -> total return."""
    cash, coins, fee = 1.0, 0.0, bps / 1e4
    for i in range(1, len(closes)):
        want, price = sig[i - 1], closes[i - 1]
        if want and not coins:
            coins, cash = cash / (price * (1 + fee)), 0.0
        elif not want and coins:
            cash, coins = coins * price * (1 - fee), 0.0
    return cash + coins * closes[-1] - 1


def peeks(name, symbol, closes, checks=12, seed=1):
    """True if hiding the future changes any past signal."""
    full, rnd = rules.signal(name, symbol, closes), random.Random(seed)
    for _ in range(checks):
        k = rnd.randrange(len(closes) // 3, len(closes))
        if rules.signal(name, symbol, closes[:k]) != full[:k]:
            return True
    return False


def placebo(pos, mkt, n=500, seed=7):
    """Share of `n` random time shifts of the same trades that earned at least as much (before costs)."""
    held = [i for i, p in enumerate(pos) if p]
    size, real, rnd = len(mkt), sum(mkt[i] for i, p in enumerate(pos) if p), random.Random(seed)
    double = mkt + mkt
    wins = sum(1 for _ in range(n)
               if sum(map(double.__getitem__, map(rnd.randrange(1, size).__add__, held))) >= real)
    return (wins + 1) / (n + 1)


def agree(a, b):
    return abs(a - b) <= 0.01 * max(1.0, abs(1 + a))


__all__ = ["second_opinion", "peeks", "placebo", "agree", "growth"]
