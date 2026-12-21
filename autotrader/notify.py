"""Discord webhook messages (outbound only). Without a webhook, messages go to the log only."""

import json
import re
import urllib.error
import urllib.request

GREEN, RED, BLUE, GREY, AMBER = 0x10B981, 0xEF4444, 0x3B82F6, 0x6B7280, 0xF59E0B
_HOOK = re.compile(r"^https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]+$")


def _post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "autotrader/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


class Notifier:
    def __init__(self, webhook="", log=print, post=None, name="Day Trader"):
        self.name = name
        self.webhook = webhook if webhook and _HOOK.match(webhook.strip()) else ""
        self.bad_webhook = bool(webhook) and not self.webhook
        self.log = log
        self.post = post or _post
        self.sent = []

    def send(self, title, lines=(), color=BLUE):
        text = "\n".join(str(x) for x in lines if x is not None)
        self.log("[discord] %s\n%s" % (title, text))
        self.sent.append((title, text))
        if not self.webhook:
            return False
        payload = {"username": "%s (paper)" % self.name,
                   "embeds": [{"title": title[:256], "description": text[:4000], "color": color}]}
        try:
            status = self.post(self.webhook, payload)
        except OSError as e:
            self.log("discord: %s" % e)
            return False
        if status not in (200, 204):
            self.log("discord: HTTP %s" % status)
            return False
        return True
