"""Alpaca PAPER account (real prices, pretend money) and an offline stand-in for a dry run."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

PAPER = "https://paper-api.alpaca.markets"
DATA = "https://data.alpaca.markets"
PREFIX = "desk-"


class Refused(Exception):
    pass


def _http(method, url, headers, body=None):
    req = urllib.request.Request(url, method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


def pair(symbol):                      # BTC-USD (Yahoo) -> BTC/USD (Alpaca)
    return symbol.replace("-", "/")


class Alpaca:
    def __init__(self, key, secret, http=_http, sleep=time.sleep):
        if not key or not secret:
            raise Refused("Brak kluczy ALPACA_API_KEY i ALPACA_SECRET_KEY w pliku .env")
        if not key.startswith("PK"):
            raise Refused("To nie jest klucz konta papierowego (powinien zaczynać się od PK). Nie startuję.")
        self.h = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Content-Type": "application/json"}
        self.http, self.sleep = http, sleep

    def _call(self, method, url, body=None, missing=False):
        status, data = self.http(method, url, self.h, body)
        if missing and status == 404:
            return None
        if status not in (200, 201, 204, 207):
            raise OSError("Alpaca %s: %s" % (status, data))
        return data

    def check_own_account(self):
        """The day-trading bot closes everything on its account, so this bot must have one of its own."""
        for o in self._call("GET", PAPER + "/v2/orders?status=all&limit=500") or []:
            if not str(o.get("client_order_id", "")).startswith(PREFIX):
                raise Refused("Na tym koncie Alpaca są obce zlecenia (%s). Załóż osobne konto papierowe."
                              % o.get("symbol"))

    def equity(self):
        return float(self._call("GET", PAPER + "/v2/account")["equity"])

    def position(self, symbol):
        """-> (quantity, average entry price) or None"""
        p = self._call("GET", PAPER + "/v2/positions/" + symbol.replace("-", ""), missing=True)
        return (float(p["qty"]), float(p["avg_entry_price"])) if p else None

    def quote(self, symbol):
        """-> (bid, ask, age in seconds)"""
        q = self._call("GET", DATA + "/v1beta3/crypto/us/latest/quotes?symbols=" + urllib.parse.quote(pair(symbol)))
        q = q["quotes"][pair(symbol)]
        when = datetime.fromisoformat(q["t"][:19] + "+00:00").timestamp()
        return float(q["bp"]), float(q["ap"]), max(0.0, time.time() - when)

    def order(self, symbol, side, qty, client_id):
        """Market order; waits for the fill. -> average fill price, or None if it did not fill."""
        o = self._call("POST", PAPER + "/v2/orders", {
            "symbol": pair(symbol), "side": side, "type": "market", "time_in_force": "ioc",
            "qty": "%.9f" % qty, "client_order_id": client_id})
        for _ in range(15):
            if o.get("status") in ("filled", "canceled", "expired", "rejected"):
                break
            self.sleep(1)
            o = self._call("GET", PAPER + "/v2/orders/" + o["id"])
        return float(o["filled_avg_price"]) if o.get("filled_avg_price") else None


class Dry:
    """No Alpaca, no orders: fills at the last price plus or minus 0.02%, minus the 0.25% fee."""

    def __init__(self, state, prices):
        self.s = state.setdefault("dry", {"cash": 100000.0, "pos": {}})
        self.prices = prices

    def check_own_account(self):
        pass

    def equity(self):
        return self.s["cash"] + sum(q * self.prices[s] for s, (q, _) in self.s["pos"].items())

    def position(self, symbol):
        return self.s["pos"].get(symbol)

    def quote(self, symbol):
        p = self.prices[symbol]
        return p * 0.9998, p * 1.0002, 0.0

    def order(self, symbol, side, qty, client_id):
        bid, ask, _ = self.quote(symbol)
        if side == "buy":
            self.s["cash"] -= qty * ask * 1.0025
            self.s["pos"][symbol] = [qty, ask]
            return ask
        self.s["cash"] += qty * bid * 0.9975
        self.s["pos"].pop(symbol)
        return bid
