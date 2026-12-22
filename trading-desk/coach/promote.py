"""Champion against challenger: a change goes live only if it wins all three tests from the article."""

from desk.backtest import drawdown, luck_bar, tstat


def promote(champion, challenger, trials):
    """Both are returns per bar on the SAME exam bars. `trials` counts every change ever tried."""
    if len(champion) != len(challenger):
        raise ValueError("compare the same bars")
    checks = {
        "beats luck": tstat(challenger) > max(3.0, luck_bar(trials)),
        "beats champion": tstat([b - a for a, b in zip(champion, challenger)]) > 2,
        "drawdown ok": drawdown(challenger) <= 1.2 * drawdown(champion),
    }
    return all(checks.values()), checks
