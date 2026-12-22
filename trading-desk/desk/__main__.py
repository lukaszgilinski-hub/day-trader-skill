import sys

from . import data, paper, study
from .broker import Refused

HELP = """python -m desk data       pobierz prawdziwe ceny
python -m desk backtest   przetestuj wszystkie reguły na przeszłości
python -m desk once       jedno przejście na koncie papierowym Alpaca
python -m desk paper      działaj co godzinę na koncie papierowym Alpaca
(dopisz --dry, żeby ćwiczyć bez Alpaki)"""


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    cmd, dry = (sys.argv[1:] or ["help"])[0], "--dry" in sys.argv
    try:
        if cmd == "data":
            data.download_all()
        elif cmd == "backtest":
            study.main()
        elif cmd == "once":
            paper.once(dry)
        elif cmd == "paper":
            paper.loop(dry)
        else:
            print(HELP)
    except Refused as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        pass


main()
