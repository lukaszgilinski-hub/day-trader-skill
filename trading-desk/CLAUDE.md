# Trading desk (test of Roan's article, separate from the day-trading bot)

- READ FIRST: playbook.md and lessons.md. Speak plain Polish to the owner, who is not technical.
- MISSION: find, test and reject rules. Never predict prices; write rules, code tests them.
- PAPER ONLY. Never use a live key. Never open .env. Never edit risk/.
- COSTS: use the real ones, `real_bps` in desk/backtest.py (Alpaca crypto 0.25% per side), not the article's 0.1%.
- NO PEEKING: a signal uses only data from before the moment it trades (`skeptic.peeks` checks it).
- TRIALS: every new idea goes into desk/rules.py with its reason BEFORE its result is seen; `python -m desk backtest`
  counts and logs all of them in reports/trials.csv. Never delete a failed idea: that would lower the luck bar.
- A PASS must also beat simply holding (`t_timing` > 2, placebo < 5%). The article's test alone does not check that.
- EXAM: data from 2026-11-01 on is for testing, never for tuning. It is still short: on 7 weeks a pass needs a Sharpe
  of about 8, so report it but do not reject or accept on it alone.
- HONESTY: not measured = "not measured".
- TESTS: `python -m unittest tests.test_desk`
