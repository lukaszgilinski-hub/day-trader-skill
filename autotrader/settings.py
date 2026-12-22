"""Settings: .env, trader/config.json and the paper-only safety rules."""

import copy
import json
import os

PAPER_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"

# Defaults for the "autotrader" section of trader/config.json.
AUTOTRADER_DEFAULTS = {
    "enabled": True,
    "max_open_positions": 5,
    "scan_every_min": 5,
    "scan_delay_sec": 40,           # wait after a 5-minute bar closes before scanning
    "premarket_at": "09:00",        # New York time
    "liquid_top": 100,              # Alpaca most-actives added to the watchlist
    "min_price": 5.0,
    "max_candidates_per_scan": 5,
    "max_confirm": 40,
    "max_trigger_age_min": 10,      # only fresh breakouts
    "stop_rule": "or-mid",
    "target": "2R",
    "max_chase_r": 0.25,            # skip if the price ran more than this many R past the entry
    "entry_buffer_r": 0.05,         # buy limit = live price + this many R (capped at max_chase_r)
    "entry_timeout_sec": 120,       # cancel an entry that has not filled by then
    "partial_fill_grace_sec": 45,   # a larger order may need a moment to fill completely
    "max_price_age_sec": 60,        # a broker price older than this is not used
    "min_avg_r": 0.0,               # time machine: average R (expectancy) must be ABOVE this
    "require_edge": False,          # also demand P(target first) > P(stop first) (strict at 2R)
    "news_block_tags": ["halt"],
    "news_block_8k_items": ["1.03", "3.01", "4.02"],
    "news_hours": 24,
    "entries_stop_before_close_min": 30,
    "flatten_minutes_before_close": 10,
    "report_after_close_min": 10,
    "loop_sleep_sec": 20,
    "live_port": 8765,              # a second bot in another folder needs another port (e.g. 8766)
    "name": "Day Trader",           # shown on Discord and the pages, to tell two bots apart
}

CONFIG_DEFAULTS = {
    # for a $100,000 paper account: 5 positions x $17,000 leave more than the 10% cash buffer,
    # and 5 full losses of $300 make the daily limit
    "budget": 100000,
    "cash_buffer_pct": 10,
    "max_position_pct": 20,
    "max_order_usd": 17000,
    "min_order_usd": 5,
    "max_loss_per_trade_usd": 300,
    "max_daily_loss_usd": 1500,
    "max_trades_per_day": 8,
    "max_orders_per_day": 20,
    "min_reward_risk": 1.0,
    "require_stop": True,
    "no_entries_before": "09:45",
    "no_entries_after": "15:30",
    "flat_by": "15:50",
    "fractional": False,
    "broker": "alpaca",
    "paper": True,
    "blocked": [],
    "allow_options": False,
    "allow_margin": False,
    "allow_short": False,
    "pdt_guard": False,
    "sec_user_agent": "",
    "autotrader": dict(AUTOTRADER_DEFAULTS),
}


class SafetyError(Exception):
    """A setting that would risk real money or trade without protection."""


def load_env(path):
    """KEY=VALUE lines; # comments; optional quotes; 'export ' prefix. Missing file -> {}."""
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            elif " #" in v:
                v = v.split(" #", 1)[0].rstrip()
            out[k] = v
    return out


class Settings:
    def __init__(self, root, env, config):
        self.root = os.path.abspath(root)
        self.env = env
        self.config = config
        self.auto = config["autotrader"]

    # paths
    def path(self, *parts):
        return os.path.join(self.root, *parts)

    @property
    def trader_dir(self):
        return self.path("trader")

    @property
    def state_dir(self):
        return self.path("trader", "state")

    @property
    def reports_dir(self):
        return self.path("reports")

    @property
    def stop_file(self):
        return self.path("trader", "STOP")

    # secrets
    @property
    def key(self):
        return self.env.get("ALPACA_API_KEY", "")

    @property
    def secret(self):
        return self.env.get("ALPACA_SECRET_KEY", "")

    @property
    def base_url(self):
        return (self.env.get("ALPACA_BASE_URL") or PAPER_URL).rstrip("/")

    @property
    def webhook(self):
        return self.env.get("DISCORD_WEBHOOK_URL", "")

    @classmethod
    def load(cls, root, environ=None):
        environ = os.environ if environ is None else environ
        env = load_env(os.path.join(root, ".env"))
        for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_BASE_URL", "DISCORD_WEBHOOK_URL",
                  "SEC_USER_AGENT"):
            if environ.get(k):
                env[k] = environ[k]
        cfg_path = os.path.join(root, "trader", "config.json")
        user = {}
        if os.path.exists(cfg_path):
            with open(cfg_path, encoding="utf-8") as fh:
                user = json.load(fh)
        return cls(root, env, merge_config(user))

    EFFECTIVE = "trader/state/effective-config.json"
    PORTFOLIO = "trader/state/portfolio.json"

    def write_effective(self):
        """The merged config (file + defaults) for the skills: they read --config, so the engine and
        every skill always apply the same limits. -> path relative to the project root."""
        path = self.path(*self.EFFECTIVE.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.config, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
        return self.EFFECTIVE

    def write_portfolio(self, cash, positions, as_of):
        """The account as trader-budget and trader-risk read it (--portfolio): free cash and what it
        already holds. positions: [{"symbol", "qty", "cost"}]. -> path relative to the project root."""
        path = self.path(*self.PORTFOLIO.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        doc = {"as_of": as_of, "cash": round(cash, 2),
               "positions": [{"symbol": p["symbol"], "shares": p["qty"],
                              "lots": [{"shares": p["qty"], "cost": round(p["cost"], 2)}]} for p in positions]}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
        os.replace(tmp, path)
        return self.PORTFOLIO

    def assert_paper(self):
        """Refuse anything that is not the paper account. Raised before any order."""
        assert_paper(self.base_url, self.key, self.config.get("paper"))


def merge_config(user):
    cfg = copy.deepcopy(CONFIG_DEFAULTS)
    for k, v in (user or {}).items():
        if k == "autotrader" and isinstance(v, dict):
            cfg["autotrader"].update(v)
        else:
            cfg[k] = v
    return cfg


def assert_paper(base_url, key, paper_flag=True):
    if (base_url or "").rstrip("/") != PAPER_URL:
        raise SafetyError("ALPACA_BASE_URL must be %s (paper). Got %r. Live trading is not enabled "
                          "in this project." % (PAPER_URL, base_url))
    if paper_flag is not True:
        raise SafetyError('"paper" in trader/config.json must be true. Live trading is not enabled.')
    if key and key.upper().startswith("AK"):
        raise SafetyError("ALPACA_API_KEY looks like a LIVE key (starts with AK). Use your paper key (PK...).")
