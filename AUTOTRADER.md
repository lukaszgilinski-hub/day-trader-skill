# Autotrader: automatyczny day trading na koncie papierowym

Automat sam handluje przebiciami zakresu otwarcia (ORB) na koncie **paper** w Alpace.
Każdą decyzję podejmują skille `trader-*` z `.claude/skills/`. Automat je tylko
łączy w łańcuch i wysyła zlecenie, które przeszło wszystkie kontrole.

```
9:00 ET   skan dzienny (trader-scanner daily) -> watchlista, "Plan dnia" na Discordzie
co 5 min  skan ORB (trader-scanner orb) na watchliście + 100 najaktywniejszych spółek
          -> trader-entry (świeże przebicie, maks. 10 min)
          -> trader-news (odrzuca halt, bankructwo, delisting, korektę sprawozdań)
          -> trader-exit (stop: środek zakresu, cel: 2R)
          -> blokada pogoni (cena maks. 0,25R ponad wejście)
          -> trader-timemachine (10 000 symulacji: średnie R musi być dodatnie)
          -> trader-budget (wielkość pozycji wg maks. straty)
          -> trader-risk (PASS albo nic)
          -> zlecenie bracket w Alpace: kupno z limitem (cena + 0,05R, maks. wejście + 0,25R)
             + stop-loss + take-profit; niewypełnione po 2 min jest anulowane
15:50 ET  anuluje zlecenia i zamyka wszystkie pozycje
16:10 ET  dziennik, raport HTML z odtworzeniem każdego trade'u, podsumowanie na Discordzie
```

Czas polski: sesja 15:30-22:00 (przez kilka tygodni w marcu i październiku o godzinę wcześniej;
automat liczy wszystko w czasie Nowego Jorku, więc sam się dostosuje).

## Bezpieczniki

- Tylko konto paper: automat odmawia startu, jeśli adres API nie jest `paper-api.alpaca.markets`,
  jeśli w configu `"paper"` nie jest `true` albo jeśli klucz wygląda na klucz live (`AK...`).
- Żadnego zlecenia bez stopu. Stop i cel stoją u brokera od chwili wejścia.
- Limity z `trader/config.json` sprawdza `trader-risk` przed każdym zleceniem, a automat dodatkowo:
  maks. 5 pozycji naraz, maks. 8 wejść dziennie, koniec wejść po dziennej stracie 1500 $,
  jedno zlecenie na spółkę dziennie (Alpaca odrzuca duplikat `client_order_id`).
- Cena do decyzji musi być świeża (maks. 60 s): ostatnia transakcja IEX z Alpaki albo bieżąca świeca z Yahoo.
- Pozycja, której stop i cel zniknęły u brokera, jest zamykana po minucie.
- Zamykanie przed końcem sesji sprawdza odpowiedź Alpaki i ponawia co minutę, dopóki coś jest otwarte.
- Tylko jedna kopia automatu naraz (blokada pliku): drugi start kończy się komunikatem.
- Wyłącznik: `python -m autotrader stop` (albo plik `trader/STOP`). Otwarte pozycje zostają ze stopem i celem.
- Pozycja zostawiona na noc (laptop był wyłączony o 15:50 ET) jest zamykana przy następnym starcie
  i oznaczana jako **poza statystyką**.

## Instalacja na laptopie (Windows)

1. Folder i repo:
   ```
   cd "C:\Projekty AI"
   git clone https://github.com/lukaszgilinski-hub/day-trader-skill Day-Trader
   cd Day-Trader
   ```
2. `python -m autotrader init`: tworzy `trader\config.json` (limity) i `.env` (klucze).
3. Otwórz `.env` w Notatniku i wpisz klucze **paper** z app.alpaca.markets (Paper Trading, API Keys)
   oraz webhook kanału Discorda. Nie wklejaj ich na czat.
   Opcjonalnie `SEC_USER_AGENT` (nazwa i e-mail, tego wymaga amerykański urząd SEC): bez niego automat nie widzi
   komunikatów 8-K o bankructwie, delistingu i korekcie sprawozdań, tylko nagłówki newsów.
4. `python -m autotrader check`: sprawdza konto, zegar, dane, Discorda i skille. Ma się skończyć `WSZYSTKO OK`.
5. Start ręczny w wybrany dzień: dwuklik `setup\start.bat` przed 15:30 czasu polskiego (najlepiej ok. 14:55,
   wtedy zdąży zrobić skan dzienny). Okno zostaw otwarte do ok. 22:10, zamknie się samo po raporcie.
   W weekend i święta automat od razu kończy pracę.
6. Opcjonalnie, gdy zechcesz startu automatycznego:
   `powershell -ExecutionPolicy Bypass -File setup\install_task.ps1` (pon-pt 14:00). Usunięcie:
   `schtasks /Delete /TN "Day-Trader Autotrader" /F`.

Nie trzeba nic instalować przez pip: wszystko to biblioteka standardowa Pythona 3.8+.

## Na co dzień

| polecenie | co robi |
| --- | --- |
| `python -m autotrader run` | handluje dzisiejszą sesję (to samo, co robi Harmonogram) |
| `python -m autotrader status` | kapitał, pozycje, dzisiejsze wejścia |
| `python -m autotrader stop` / `resume` | wyłącznik nowych wejść |
| `python -m autotrader close-all` | zamyka wszystko natychmiast i włącza wyłącznik STOP (`resume` go zdejmuje) |
| `python -m autotrader report` | buduje raport dnia od nowa |

Podgląd:
- **na żywo** w czasie sesji: http://127.0.0.1:8765/ (wykres świecowy z wejściem, stopem i celem,
  stan automatu i ostatnie decyzje; odświeża się co 30 s, dostępny tylko z laptopa),
- **w panelu Alpaki** (app.alpaca.markets, także na telefonie),
- **po sesji**: `reports\RRRR-MM-DD.html` i `reports\latest.html` (odtworzenie każdego trade'u
  na świecach dnia, statystyki, dziennik, odrzucone kandydatury z powodem),
- dane do własnej analizy: `trader\journal.csv`, `trader\trades\*.json` (świece, plan, symulacja,
  wypełnienia), logi w `trader\logs\`.

## Stawki (konto paper 100 000 $)

| limit | kwota | po co |
| --- | --- | --- |
| `max_loss_per_trade_usd` | 300 $ | tyle najwyżej traci jeden trade na stopie (0,3% konta; przy luce cenowej może być więcej) |
| `max_daily_loss_usd` | 1500 $ | suma ryzyka wszystkich wejść dnia (1,5% konta), czyli 5 pełnych strat |
| `max_order_usd` | 17 000 $ | maks. wartość jednej pozycji; 5 takich to 85 000 $ |
| `cash_buffer_pct` | 10 | tyle gotówki zostaje zawsze nietknięte |
| `max_trades_per_day` | 8 | maks. liczba wejść dziennie |

Przed każdym zleceniem automat pobiera z Alpaki gotówkę, pozycje i czekające zlecenia i zapisuje je
w `trader/state/portfolio.json`, więc `trader-budget` i `trader-risk` nie wydadzą tych samych pieniędzy dwa razy.

`python -m autotrader init` nie nadpisuje istniejącego `trader/config.json`: przy aktualizacji starszej
instalacji trzeba zmienić te kwoty w pliku.

## Ustawienia (`trader/config.json`)

Limity wspólne ze skillami (`max_loss_per_trade_usd`, `max_daily_loss_usd`, `max_trades_per_day`,
`no_entries_before`, `no_entries_after`, `budget`...) plus sekcja `"autotrader"`:

| klucz | domyślnie | znaczenie |
| --- | --- | --- |
| `enabled` | true | false = brak nowych wejść |
| `max_open_positions` | 5 | ile pozycji naraz |
| `max_candidates_per_scan` | 5 | ile świeżych przebić sprawdzić w jednym skanie |
| `target` | "2R" | cel (1.5R, 2R; przy 1R limit kupna psuje stosunek zysku do ryzyka i zlecenia odpadają) |
| `stop_rule` | "or-mid" | stop: or-mid, or-low, pct:X, atr:K |
| `max_trigger_age_min` | 10 | jak świeże musi być przebicie |
| `max_chase_r` | 0.25 | maks. ucieczka ceny ponad wejście (w R) |
| `min_avg_r` | 0.0 | średnie R z symulacji musi być wyższe |
| `require_edge` | false | dodatkowo P(cel) > P(stop) |
| `liquid_top` | 100 | ile najaktywniejszych spółek dodać do skanu |
| `flatten_minutes_before_close` | 10 | zamknięcie wszystkiego przed końcem sesji |
| `entry_buffer_r` | 0.05 | limit kupna = cena + tyle R |
| `entry_timeout_sec` | 120 | anulowanie niewypełnionego wejścia |
| `partial_fill_grace_sec` | 45 | ile czekać na dokończenie częściowo wypełnionego wejścia |
| `max_price_age_sec` | 60 | maks. wiek ceny użytej do decyzji |

## Testy

```
python -m unittest discover -s tests
```

`tests/test_autotrader.py` odgrywa cały dzień 19.10.2026 offline (prawdziwe dane TSLA, atrapa Alpaki):
wejście, wypełnienie, wyjście na celu, zamknięcie przed końcem, raport, restart w trakcie dnia,
wyłącznik, limit dziennej straty, skrócona sesja, pozycje z poprzedniego dnia, awarie sieci,
zgubiona odpowiedź na zlecenie, odmowa zamknięcia, pozycja bez stopu, częściowe wypełnienia,
stara cena i druga kopia automatu.

## Czy ta strategia zarabia? (test z 22.12.2026)

Uczciwie: test na danych historycznych **nie pokazał przewagi**.

- 60 dni świec 5-minutowych, 400 najpłynniejszych spółek, 9 776 przebić według reguł automatu, z kosztem
  0,03% na każdą stronę: średnio ok. -0,11% na trade (starsze 60% dni: -0,14%, nowsze 40%: -0,07%).
- Prawie 3 lata świec godzinowych (uproszczona wersja, 58 992 przebicia): średnio -0,045% na trade.
- Sprawdzone zamienniki: stop na dole zakresu i według ATR, cel 1R/3R/bez celu, wolumen, luka otwarcia, trend
  spółki i rynku, pora dnia, wybór najsilniejszych spółek. Żaden nie był wyraźnie dodatni w obu próbach.
- Trade'y odrzucane przez `trader-timemachine` wypadały w obu częściach testu 60-dniowego gorzej od przepuszczanych (próba ok. 4 000 przebić), więc zostaje.
- Kandydat na później: kupować tylko, gdy SPY jest nad swoim VWAP. Strata była mniejsza w każdym sprawdzonym
  roku, ale różnica mieści się w granicach przypadku.

Ograniczenia testu: lista spółek jest dzisiejsza (raczej zawyża wyniki), dane z Yahoo, bez newsów i poślizgu na stopie.

## Przejście na prawdziwe pieniądze

Celowo niemożliwe bez zmiany kodu. Najpierw minimum miesiąc na papierze i ocena statystyk
(tylko trade'y „czyste”). Potem osobna decyzja: serwer domowy 24/7 z UPS, osobne klucze live
poza GitHubem, zatwierdzanie zleceń i mniejsze limity na start.

Nie jest to porada inwestycyjna. Większość day traderów traci pieniądze.
