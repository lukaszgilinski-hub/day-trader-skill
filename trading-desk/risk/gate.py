"""The wall. Plain code, no AI: every buy passes here. Do not edit after the owner approves it."""

RISK_PER_TRADE = 0.005      # lose at most 0.5% of the account if the stop is hit
MAX_POSITION = 0.30         # and never put more than 30% of the account in one market
MAX_SPREAD_BPS = 50.0
MAX_DATA_AGE_S = 300
DAILY_LOSS = 0.02           # down 2% today: no new trades


def brake(drawdown):
    """0-5% below the best point: full size, 5-10%: half, 10-15%: a quarter, 15%+: stop until a person restarts."""
    return 1.0 if drawdown < 0.05 else 0.5 if drawdown < 0.10 else 0.25 if drawdown < 0.15 else 0.0


def pre_trade(equity, peak, day_start, entry, stop, spread_bps, data_age_s):
    """-> (quantity, "ok") or (0.0, why not)."""
    if not (equity > 0 and peak > 0 and day_start > 0):
        return 0.0, "bad account numbers"
    if not 0 <= data_age_s <= MAX_DATA_AGE_S:
        return 0.0, "stale price"
    if not 0 <= spread_bps <= MAX_SPREAD_BPS:
        return 0.0, "spread too wide"
    if not 0 < stop < entry:
        return 0.0, "bad stop"
    if equity <= day_start * (1 - DAILY_LOSS):
        return 0.0, "daily loss limit"
    scale = brake(1 - equity / peak)
    if scale == 0:
        return 0.0, "15% below the best point: a person must restart it"
    return min(equity * RISK_PER_TRADE * scale / (entry - stop), equity * MAX_POSITION / entry), "ok"
