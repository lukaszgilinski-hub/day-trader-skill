"""Picks what to improve this week (Thompson sampling). Usage: next_focus.py pick | update <area> <1 or 0>"""

import json
import random
import sys
from pathlib import Path

AREAS = ["new ideas", "entries", "exits", "costs"]
FILE = Path(__file__).resolve().parent.parent / "reports" / "bandit.json"


def pick(stats, rnd=random):
    draws = {a: rnd.betavariate(1 + stats[a]["wins"], 1 + stats[a]["losses"]) for a in AREAS}
    return max(draws, key=draws.get)


def main(argv):
    stats = json.loads(FILE.read_text()) if FILE.exists() else {a: {"wins": 0, "losses": 0} for a in AREAS}
    if argv[0] == "pick":
        print("this week, work on:", pick(stats))
    else:
        stats[argv[1]]["wins" if argv[2] == "1" else "losses"] += 1
        FILE.write_text(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
