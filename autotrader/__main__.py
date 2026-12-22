"""python -m autotrader <command>

  init       create trader/config.json (limits) and .env (keys) if they are missing
  check      verify keys, paper account, clock and Discord, without trading
  run        trade today's session (started by Windows Task Scheduler), then exit after the report
  tick       one tick now (debugging)
  status     account, positions, today's state
  close-all  cancel every order and close every position now
  report     (re)build today's report
  stop/resume  create/remove trader/STOP (no new entries while it exists)
"""

import argparse
import json
import os
import shutil
import sys
import time

from . import clock, live, notify, report
from .alpaca import Alpaca, AlpacaError
from .engine import Engine
from .lock import AlreadyRunning, SingleInstance
from .settings import CONFIG_DEFAULTS, SafetyError, Settings
from .skills import SkillRunner

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


class Logger:
    def __init__(self, root):
        self.dir = os.path.join(root, "trader", "logs")
        os.makedirs(self.dir, exist_ok=True)

    def __call__(self, msg):
        now = clock.utcnow()
        line = "%s PL %s %s" % (clock.to_warsaw(now).strftime("%Y-%m-%d %H:%M:%S"), "|", msg)
        print(line, flush=True)
        with open(os.path.join(self.dir, "autotrader-%s.log" % clock.to_ny(now).date()), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def build(root, log):
    s = Settings.load(root)
    s.assert_paper()
    a = Alpaca(s.key, s.secret, s.base_url)
    n = notify.Notifier(s.webhook, log=log, name=s.auto.get("name", "Day Trader"))
    return s, a, n


def cmd_init(root, log):
    os.makedirs(os.path.join(root, "trader", "state"), exist_ok=True)
    cfg = os.path.join(root, "trader", "config.json")
    if not os.path.exists(cfg):
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump(CONFIG_DEFAULTS, fh, indent=2, ensure_ascii=False)
        log("Utworzono trader/config.json (limity). Zmień kwoty, jeśli chcesz.")
    else:
        log("trader/config.json już istnieje: bez zmian.")
    env = os.path.join(root, ".env")
    if not os.path.exists(env):
        shutil.copy(os.path.join(root, ".env.example"), env)
        log("Utworzono .env: wpisz w nim klucze paper z Alpaki i webhook Discorda.")
    else:
        log(".env już istnieje: bez zmian.")
    return 0


def cmd_check(root, log):
    ok = True
    try:
        s, a, n = build(root, log)
    except SafetyError as e:
        log("BŁĄD: %s" % e)
        return 1
    try:
        acct = a.account()
        log("Konto paper OK: status %s, kapitał %s $, gotówka %s $" % (acct.get("status"), acct.get("equity"), acct.get("cash")))
        c = a.clock()
        log("Zegar Alpaki: rynek %s, następne otwarcie %s, zamknięcie %s" % (
            "otwarty" if c.get("is_open") else "zamknięty", c.get("next_open"), c.get("next_close")))
        p, t = a.latest_price("SPY")
        log("Dane rynkowe OK: SPY %.2f (%s)" % (p, t))
    except (AlpacaError, OSError) as e:
        log("BŁĄD Alpaki: %s (sprawdź klucze paper w .env)" % e)
        ok = False
    if n.bad_webhook:
        log("BŁĄD: DISCORD_WEBHOOK_URL nie wygląda jak webhook Discorda.")
        ok = False
    elif n.webhook:
        n.send("🔧 Test połączenia", ["Automat day tradingu widzi ten kanał. Konto: paper."], notify.BLUE)
        log("Discord: wysłano wiadomość testową.")
    else:
        log("Discord: brak webhooka (powiadomienia tylko w logu).")
    r = SkillRunner(root).run("entry", ["--help"], want_json=False)
    log("Skille: %s" % ("OK" if r.code == 0 else "BŁĄD " + r.error))
    ok = ok and r.code == 0
    cfg = s.config
    if not (s.env.get("SEC_USER_AGENT") or cfg.get("sec_user_agent")):
        log("Uwaga: brak SEC_USER_AGENT w .env, więc komunikaty 8-K (bankructwo, delisting) nie są sprawdzane. "
            "Nagłówki newsów działają.")
    log("Limity: %s $ na trade, %s $ na dzień, wejść dziennie: %s, pozycji naraz: %s, godziny %s-%s ET, paper=%s" % (
        cfg["max_loss_per_trade_usd"], cfg["max_daily_loss_usd"], cfg["max_trades_per_day"], s.auto["max_open_positions"],
        cfg["no_entries_before"], cfg["no_entries_after"], cfg["paper"]))
    log("WSZYSTKO OK" if ok else "SĄ PROBLEMY (patrz wyżej)")
    return 0 if ok else 1


def make_engine(root, log, with_live=True):
    s, a, n = build(root, log)
    page = live.LivePage(s, port=int(s.auto.get("live_port", live.PORT))) if with_live else None
    e = Engine(s, a, SkillRunner(root), n, log=log, report_fn=report.daily_report, live_fn=page)
    return e, page


def cmd_run(root, log):
    try:
        with SingleInstance(os.path.join(root, "trader", "state", "autotrader.lock")):
            return _run(root, log)
    except AlreadyRunning as err:
        log("Nie startuję: %s." % err)
        return 2


def keep_awake(on):
    """Windows: no idle sleep while the bot runs (closing the lid or the power button still can)."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


def _run(root, log):
    try:
        e, page = make_engine(root, log)
    except SafetyError as err:
        log("BŁĄD: %s" % err)
        return 1
    log(page.start())
    log("Automat wystartował (konto paper). Ctrl+C zatrzymuje.")
    keep_awake(True)
    try:
        while True:
            try:
                status = e.tick(clock.utcnow())
            except Exception as err:  # noqa: BLE001 - open positions need the loop to go on
                log("BŁĄD w pętli, próbuję dalej: %r" % err)
                status = "error"
            if status == "closed":
                log("Dziś nie ma sesji na NYSE. Koniec.")
                return 0
            if status == "done":
                log("Raport gotowy. Koniec dnia.")
                return 0
            time.sleep(e.s.auto["loop_sleep_sec"])
    except KeyboardInterrupt:
        log("Zatrzymano ręcznie. Otwarte pozycje mają stop i cel u brokera; "
            "python -m autotrader close-all zamyka wszystko.")
        return 130
    finally:
        keep_awake(False)
        page.stop()


def cmd_tick(root, log):
    try:
        with SingleInstance(os.path.join(root, "trader", "state", "autotrader.lock")):
            e, _ = make_engine(root, log, with_live=False)
            log("tick: %s" % e.tick(clock.utcnow()))
            return 0
    except AlreadyRunning as err:
        log("Nie startuję: %s." % err)
        return 2


def cmd_status(root, log):
    s, a, n = build(root, log)
    acct = a.account()
    log("Kapitał %s $ (wczoraj %s $), gotówka %s $" % (acct.get("equity"), acct.get("last_equity"), acct.get("cash")))
    for p in a.positions():
        log("Pozycja %s: %s szt. po %s, teraz %s, wynik %s $" % (p["symbol"], p["qty"], p.get("avg_entry_price"),
                                                               p.get("current_price"), p.get("unrealized_pl")))
    day = clock.to_ny(clock.utcnow()).date().isoformat()
    path = os.path.join(s.state_dir, "autotrader-%s.json" % day)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            st = json.load(fh)
        log("Dziś: wejścia %s, stan: %s" % (list(st.get("entered", {})), st.get("halted") or st.get("entries_status")))
    log("Wyłącznik STOP: %s" % ("WŁĄCZONY" if os.path.exists(s.stop_file) else "wyłączony"))
    return 0


def cmd_close_all(root, log):
    s, a, n = build(root, log)
    cmd_stop(root, log, True)            # otherwise a running bot would buy again at the next scan
    a.cancel_all()
    pos = a.positions()
    failed = a.close_all() if pos else []
    log("Zamykam: %s" % (", ".join(p["symbol"] for p in pos) or "nic nie było otwarte"))
    if failed:
        log("BŁĄD: Alpaca odmówiła zamknięcia: %s. Spróbuj ponownie za chwilę albo w panelu Alpaki." % ", ".join(failed))
        return 1
    n.send("🔒 Ręczne zamknięcie wszystkiego", [", ".join(p["symbol"] for p in pos) or "brak pozycji"], notify.GREY)
    return 0


def cmd_report(root, log):
    e, _ = make_engine(root, log, with_live=False)
    day = clock.to_ny(clock.utcnow()).date().isoformat()
    e._load(day)
    log("Raport: %s" % report.daily_report(e, day))
    return 0


def cmd_stop(root, log, on):
    path = os.path.join(root, "trader", "STOP")
    if on:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("Wyłącznik: brak nowych wejść, dopóki ten plik istnieje.\n")
        log("STOP włączony: automat nie otworzy nowych pozycji (otwarte dalej mają stop i cel).")
    else:
        if os.path.exists(path):
            os.remove(path)
        log("STOP wyłączony.")
    return 0


def main(argv=None):
    _utf8()
    ap = argparse.ArgumentParser(prog="python -m autotrader", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["init", "check", "run", "tick", "status", "close-all", "report", "stop", "resume"])
    ap.add_argument("--root", default=ROOT)
    a = ap.parse_args(argv)
    log = Logger(a.root)
    try:
        if a.command == "init":
            return cmd_init(a.root, log)
        if a.command == "check":
            return cmd_check(a.root, log)
        if a.command == "run":
            return cmd_run(a.root, log)
        if a.command == "tick":
            return cmd_tick(a.root, log)
        if a.command == "status":
            return cmd_status(a.root, log)
        if a.command == "close-all":
            return cmd_close_all(a.root, log)
        if a.command == "report":
            return cmd_report(a.root, log)
        return cmd_stop(a.root, log, a.command == "stop")
    except (SafetyError, AlpacaError) as e:
        log("BŁĄD: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
