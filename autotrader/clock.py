"""New York time without tzdata (Windows has none): reuses trader-alerts' US DST rule."""

import datetime
import importlib.util
import os

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "trader_alerts_clock", os.path.join(_HERE, ".claude", "skills", "trader-alerts", "alerts.py"))
_alerts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_alerts)


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def to_ny(utc):
    """naive UTC -> naive New York time."""
    return _alerts.to_eastern(utc)


def ny_to_utc(local):
    return _alerts.eastern_to_utc(local)


def to_warsaw(utc):
    """naive UTC -> naive Warsaw time (EU rule: last Sunday of March/October, 01:00 UTC)."""
    y = utc.year

    def last_sunday(month):
        d = datetime.datetime(y, month, 31 if month in (3, 10) else 30, 1, 0)
        return d - datetime.timedelta(days=(d.weekday() + 1) % 7)
    summer = last_sunday(3) <= utc < last_sunday(10)
    return utc + datetime.timedelta(hours=2 if summer else 1)


def hm(text):
    h, m = str(text).split(":")[:2]
    return datetime.time(int(h), int(m))


def at(day, text):
    """date + 'HH:MM' -> naive datetime."""
    return datetime.datetime.combine(day, hm(text))


def pl(utc):
    """'HH:MM' in Polish time, for messages."""
    return to_warsaw(utc).strftime("%H:%M")
