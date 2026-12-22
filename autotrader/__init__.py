"""Autotrader: automatic opening-range-breakout day trading on an Alpaca PAPER account.

It chains the trader-* skills in .claude/skills (scanner, news, entry, exit,
timemachine, budget, risk) and sends the bracket orders that pass to Alpaca's
paper API. Standard library only. See AUTOTRADER.md.
"""

__version__ = "1.0.0"
