"""Per-day engine state, written atomically so a restart picks up where it stopped."""

import json
import os

FIELDS = {
    "session": None,          # {"open": "09:30", "close": "16:00"} or "closed"
    "carry_checked": False,
    "carry_closed": [],       # symbols held overnight and closed at start: excluded from stats
    "premarket_done": False,
    "watchlist": [],
    "last_slot": None,
    "entered": {},            # symbol -> details of the bracket order sent
    "skipped": [],            # last decisions, for the report
    "known_positions": {},    # symbol -> qty seen at the last tick
    "halted": None,           # reason new entries stopped for the day
    "flattened": False,
    "flatten_at": None,
    "reported": False,
    "errors": [],             # error keys already sent to Discord
}


class DayState(dict):
    def __init__(self, path, data=None):
        super().__init__({k: (v.copy() if isinstance(v, (dict, list)) else v) for k, v in FIELDS.items()})
        if data:
            self.update(data)
        self.path = path

    @classmethod
    def load(cls, state_dir, day):
        path = os.path.join(state_dir, "autotrader-%s.json" % day)
        data = None
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        return cls(path, data)

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(dict(self), fh, indent=2, default=str)
        os.replace(tmp, self.path)
