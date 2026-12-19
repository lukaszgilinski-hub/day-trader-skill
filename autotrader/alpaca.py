"""Alpaca REST client (paper only), standard library. The HTTP function is injectable for tests."""

import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from .settings import DATA_URL, PAPER_URL, SafetyError, assert_paper


class AlpacaError(Exception):
    def __init__(self, status, message, body=None):
        super().__init__("Alpaca HTTP %s: %s" % (status, message))
        self.status = status
        self.body = body


def urllib_http(method, url, headers, body=None, timeout=20):
    """-> (status, parsed JSON or text). Network errors raise OSError."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            raw = r.read().decode("utf-8")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        status = e.code
    try:
        return status, (json.loads(raw) if raw else None)
    except ValueError:
        return status, raw


def money(x):
    """Alpaca wants prices as strings; sub-$1 prices may have 4 decimals, others 2."""
    x = float(x)
    return ("%.4f" % x) if x < 1 else ("%.2f" % x)


class Alpaca:
    def __init__(self, key, secret, base_url=PAPER_URL, data_url=DATA_URL, http=None, retries=2, sleep=time.sleep):
        assert_paper(base_url, key)
        if not key or not secret:
            raise SafetyError("ALPACA_API_KEY and ALPACA_SECRET_KEY are missing (put them in .env).")
        self.base = base_url.rstrip("/")
        self.data = data_url.rstrip("/")
        self.headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json"}
        self.http = http or urllib_http
        self.retries = retries
        self.sleep = sleep

    # ------------------------------------------------------------ plumbing
    def _call(self, method, url, body=None, ok=(200, 201, 204, 207)):
        last = None
        for attempt in range(self.retries + 1):
            try:
                status, data = self.http(method, url, self.headers, body)
            except OSError as e:          # network: retry reads; never blindly retry an order POST
                last = AlpacaError("network", str(e))
                if method == "POST":
                    raise last
                self.sleep(1.5 * (attempt + 1))
                continue
            if status in ok:
                return data
            msg = data.get("message") if isinstance(data, dict) else str(data)[:200]
            err = AlpacaError(status, msg, data)
            if status in (429, 500, 502, 503, 504) and method != "POST":
                last = err
                self.sleep(1.5 * (attempt + 1))
                continue
            raise err
        raise last

    def _get(self, path, params=None, data_api=False):
        url = (self.data if data_api else self.base) + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return self._call("GET", url)

    # ------------------------------------------------------------ account
    def clock(self):
        return self._get("/v2/clock")

    def calendar(self, start, end):
        return self._get("/v2/calendar", {"start": start, "end": end})

    def account(self):
        return self._get("/v2/account")

    def positions(self):
        return self._get("/v2/positions") or []

    def orders(self, status="all", after=None, limit=500):
        p = {"status": status, "limit": limit, "nested": "true", "direction": "asc"}
        if after:
            p["after"] = after
        return self._get("/v2/orders", p) or []

    def fills(self, date):
        """FILL activities for one New York date (YYYY-MM-DD), oldest first."""
        out, token = [], None
        for _ in range(20):
            p = {"date": date, "direction": "asc", "page_size": 100}
            if token:
                p["page_token"] = token
            page = self._get("/v2/account/activities/FILL", p) or []
            out.extend(page)
            if len(page) < 100:
                break
            token = page[-1].get("id")
        return out

    def portfolio_history(self, period="3M", timeframe="1D"):
        return self._get("/v2/account/portfolio/history", {"period": period, "timeframe": timeframe})

    # ------------------------------------------------------------ orders
    def submit_bracket(self, symbol, qty, take_profit, stop_loss, client_order_id):
        qty = int(qty)
        if qty <= 0:
            raise SafetyError("quantity must be a positive whole number of shares")
        if not stop_loss or float(stop_loss) <= 0:
            raise SafetyError("no stop-loss: refused")
        if float(stop_loss) >= float(take_profit):
            raise SafetyError("stop-loss %s must be below take-profit %s" % (stop_loss, take_profit))
        body = {
            "symbol": symbol.upper(),
            "qty": str(qty),
            "side": "buy",
            "type": "market",
            "time_in_force": "day",
            "order_class": "bracket",
            "take_profit": {"limit_price": money(take_profit)},
            "stop_loss": {"stop_price": money(stop_loss)},
            "client_order_id": client_order_id,
        }
        return self._call("POST", self.base + "/v2/orders", body)

    def close_position(self, symbol):
        return self._call("DELETE", self.base + "/v2/positions/%s" % urllib.parse.quote(symbol.upper()))

    def cancel_all(self):
        return self._call("DELETE", self.base + "/v2/orders")

    def close_all(self):
        return self._call("DELETE", self.base + "/v2/positions?cancel_orders=true")

    # ------------------------------------------------------------ market data
    def latest_price(self, symbol):
        d = self._get("/v2/stocks/%s/trades/latest" % urllib.parse.quote(symbol.upper()), {"feed": "iex"},
                      data_api=True)
        t = (d or {}).get("trade") or {}
        if not t.get("p"):
            raise AlpacaError("data", "no latest trade for %s" % symbol)
        return float(t["p"]), t.get("t")

    def most_actives(self, top=100):
        d = self._get("/v1beta1/screener/stocks/most-actives", {"by": "volume", "top": int(top)}, data_api=True)
        return [x["symbol"] for x in (d or {}).get("most_actives", []) if x.get("symbol")]

    def bars(self, symbol, start_iso, end_iso, timeframe="5Min"):
        """[{t, o, h, l, c, v}] from Alpaca's IEX feed (free)."""
        out, token = [], None
        for _ in range(10):
            p = {"timeframe": timeframe, "start": start_iso, "end": end_iso, "feed": "iex", "limit": 10000,
                 "adjustment": "raw"}
            if token:
                p["page_token"] = token
            d = self._get("/v2/stocks/%s/bars" % urllib.parse.quote(symbol.upper()), p, data_api=True) or {}
            out.extend(d.get("bars") or [])
            token = d.get("next_page_token")
            if not token:
                break
        return out
