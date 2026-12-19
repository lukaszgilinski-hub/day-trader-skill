# Day-Trader (projekt Łukasza)

Osobny projekt od Portfolio-Advisor. Odpowiadaj po polsku.

- `.claude/skills/trader-*`: 11 skilli day tradingu. Do ręcznej analizy używaj ich (np. /trader-scanner,
  /trader-timemachine, /trader-analyst). Nie przepisuj ich logiki gdzie indziej.
- `autotrader/`: automat, który łączy skille i handluje na koncie **paper** Alpaca. Instrukcja: AUTOTRADER.md.
- Tylko paper. Nie zmieniaj bezpieczników w `autotrader/settings.py` (paper URL, klucze AK, `paper: true`)
  ani nie składaj zleceń na prawdziwym koncie bez wyraźnej zgody Łukasza w tej rozmowie.
- Klucze są w `.env` (poza gitem). Nigdy ich nie wypisuj, nie commituj i nie proś o wklejenie na czat.
- Repo jest publiczne: `trader/`, `reports/` i `.env` zostają lokalnie (.gitignore).
- Testy: `python -m unittest discover -s tests` (offline). Po zmianie w autotraderze uruchom co najmniej
  `python -m unittest tests.test_autotrader`.
- Stan dnia: `trader/state/autotrader-RRRR-MM-DD.json`, logi: `trader/logs/`, dziennik: `trader/journal.csv`.
