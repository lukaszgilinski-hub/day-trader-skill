# Autotrader: automatyczny day trading na koncie papierowym (projekt)

Data: 2026-12-19 · Status: zaakceptowany 2026-12-19. Zmiana Łukasza: bez awaryjnego zamknięcia w chmurze (tylko laptop).

## Po co

Łukasz chce działającego projektu day tradingu, który **sam** handluje, zamiast
przechodzić każdy trade ręcznie na czacie. Ma to być osobny projekt (folder
`C:\Projekty AI\Day-Trader`), niezależny od Portfolio-Advisor. Start wyłącznie
na koncie papierowym, przy niskim ryzyku. Sukces po pierwszym miesiącu to
automat, który codziennie działa bez opieki, trzyma się limitów, zamyka
wszystko przed końcem sesji i pokazuje uczciwy wynik (dziennik + raport).
Dopiero na podstawie tego wyniku Łukasz zdecyduje o prawdziwych pieniądzach.

## Cele

- Automat w dni sesyjne NYSE: skan, wybór setupu, plan (stop i cel),
  symulacja, wielkość pozycji, kontrola ryzyka, zlecenie bracket w Alpaca (paper).
- Twarde limity z `trader/config.json`, egzekwowane przez istniejący
  `trader-risk` przed każdym zleceniem, a dodatkowo przez dzienny wynik z konta.
- Wszystkie pozycje zamknięte przed końcem sesji (15:50 ET), także gdy laptop śpi.
- Powiadomienia na osobny kanał Discorda: sygnał, zlecenie, wypełnienie,
  wyjście, podsumowanie dnia, błędy.
- Wieczorny raport HTML: transakcje, P&L, skuteczność, R na trade, krzywa kapitału.
- Wyłącznik awaryjny: plik `trader/STOP` albo `"enabled": false` w configu.

## Poza zakresem (na teraz)

- Prawdziwe pieniądze. Tryb live wymaga osobnej decyzji Łukasza i osobnej zmiany
  (np. zatwierdzanie zleceń przyciskiem na Discordzie).
- Krótka sprzedaż, opcje, margin, krypto, GPW.
- Uczenie strategii / optymalizacja parametrów.

## Czego nie wolno (anty-cele)

- Zlecenie bez stopu, ponad limit straty albo poza oknem wejść.
- Pozycja zostawiona na noc.
- Klucze API w repo, na czacie albo w logach. Repo jest **publiczne**:
  nic z `trader/` (dziennik, stan, config z kwotami) nie trafia do gita.
- Ciche awarie: każdy błąd idzie na Discorda, a automat przestaje otwierać nowe pozycje.

## Ograniczenia

- Sesja NYSE 9:30–16:00 ET, czyli 15:30–22:00 w Polsce (przy zmianach czasu
  przez kilka tygodni w roku o godzinę inaczej; kalendarz i strefy liczy
  istniejący `alerts.py`).
- Darmowe dane: wykresy Yahoo (nieoficjalne, mogą się spóźniać), Alpaca
  market data (feed IEX) dla bieżącej ceny przed zleceniem.
- Laptop z Windows, Python 3.8+. Skille używają tylko biblioteki standardowej
  i autotrader też (urllib), żeby nic nie trzeba było instalować.

## Podejścia

1. **Laptop + awaryjne zamknięcie w chmurze (wybrane, do potwierdzenia)**.
   Daemon na laptopie uruchamiany z Harmonogramu zadań Windows. Precyzyjne
   wejścia co do minuty. GitHub Actions o 15:50 ET zamyka pozycje, gdyby
   laptop był wyłączony. Koszt: jeden dodatkowy workflow i klucze paper w
   GitHub Secrets.
2. **Tylko laptop**. Najprościej, ale uśpiony laptop zostawia pozycję na noc
   (stop i cel stoją u brokera, ale zlecenia „day” wygasają na zamknięciu).
3. **Tylko chmura**. Działa bez laptopa, ale cron GitHuba spóźnia się o
   kilka minut, co psuje wejścia na przebiciu.

Odrzucone: sesje Claude na harmonogramie (drogie przy uruchamianiu co 5 minut,
wolne i bez dostępu do API Alpaki), Antigravity (bez potrzeby LLM w pętli).

## Jak to działa

Nowy pakiet `autotrader/` w repo, który importuje skrypty skilli (tak jak
`tests/_load.py`), więc logika setupów, planu, symulacji, wielkości i ryzyka
jest jedna, ta sama co w skillach.

Dzień (czas ET):

| kiedy | co |
| --- | --- |
| 9:00 | sprawdza, czy dziś jest sesja (kalendarz z `alerts.py` + zegar Alpaki); `scan.py universe` raz w tygodniu, `scan.py daily` → watchlista; `news.py` → odrzuca spółki z wynikami dziś, z haltem albo z 8-K o bankructwie/restatemencie; wiadomość „plan dnia” na Discord |
| 9:45–15:30 co 5 min | `scan.py orb` na watchliście + płynnych spółkach → `entry.py check` → przy triggerze `exit.py plan` (stop or-mid, cel 2R) → `timemachine.py run` (bramka: P(cel) > P(stop) i średnie R > 0) → świeża cena z Alpaki → `size.py` → `check.py`; PASS → zlecenie bracket (market + stop-loss + take-profit) do Alpaki; zapis w `ticket.py result` i w dzienniku |
| cały czas | co minutę stan zleceń i pozycji z Alpaki; wypełnienia i wyjścia → dziennik + Discord; dzienny P&L z konta ≤ −`max_daily_loss_usd` → koniec nowych wejść na dziś |
| 15:50 | anuluje otwarte zlecenia, zamyka wszystkie pozycje (DELETE /v2/positions) |
| 16:10 | raport HTML dnia w `reports/`, podsumowanie na Discord |

Awaryjnie: workflow GitHub Actions dwa razy (19:50 i 20:50 UTC, bo zmiana
czasu), skrypt sprawdza zegar Alpaki i zamyka pozycje tylko 5–15 minut przed
zamknięciem sesji.

Limity startowe (config, do zmiany przez Łukasza): kapitał papierowy 5 000 $,
maks. 50 $ straty na trade, 150 $ na dzień, 3 trade'y dziennie, maks. jedna
pozycja naraz, wejścia 9:45–15:30 ET, `paper: true`.

Bezpieczniki w kodzie, niezależne od configu: odmowa, gdy `paper` nie jest
`true` albo bazowy URL nie jest `paper-api.alpaca.markets`; odmowa bez stopu;
odmowa przy pliku `trader/STOP`; jedno zlecenie na symbol na dzień.

Pliki: `trader/` (stan, dziennik `journal.csv`, config) i `reports/` są w
`.gitignore`. Klucze w `.env` na laptopie (`ALPACA_API_KEY`,
`ALPACA_SECRET_KEY`, `DISCORD_WEBHOOK_URL`, `SEC_USER_AGENT`), poza gitem.

Uruchamianie na laptopie: Harmonogram zadań Windows, codziennie w dni robocze
o 15:00 czasu PL, `python -m autotrader run` (kończy się sam po raporcie).
Ręcznie: `python -m autotrader status`, `... close-all`, `... report`.

## Testy

Bez sieci, na fixture'ach z repo (TSLA 19.10.2026) i atrapie API Alpaki:
cały dzień „na niby” (`--now` / zegar wstrzykiwany) musi dać jedno zlecenie
bracket zgodne z przykładem z README, odmowy przy przekroczonych limitach,
zamknięcie o 15:50 i raport. Istniejące 315 testów dalej przechodzi.

## Decyzje zostawione wykonawcy

- Lista „płynnych spółek” do skanu ORB (np. top N wg wolumenu z `daily`).
- Wygląd raportu HTML i embedów Discorda.
- Szczegóły ponawiania przy błędach sieci (z backoffem, z alertem po N porażkach).

## Zmiana 2026-12-19: bez chmury

Łukasz zrezygnował z awaryjnego zamknięcia w GitHub Actions (to tylko konto
papierowe). Zamiast tego: przy starcie automat zamyka każdą pozycję otwartą
przed dzisiejszą sesją, a dziennik oznacza taki trade jako `excluded`
(„poza statystyką”: laptop był wyłączony przy zamknięciu). Raport i statystyki
liczą tylko trade'y `clean`. Sekcje o GitHub Actions powyżej są nieaktualne.
