# Trading desk: test strategii z artykułu Roana

Osobny projekt. Nie dotyka bota Day-Trader. Tylko wirtualne pieniądze.

**Wynik z 2026-12-22: 45 sprawdzonych pomysłów, 0 zaakceptowanych.** Reguła z artykułu (kup, gdy cena jest powyżej
średniej z 50 godzin) na BTC, ETH i SOL straciła przez 2 lata 94–97% przy opłatach Alpaki (0,25% za kupno i tyle samo
za sprzedaż). Samo trzymanie tych monet straciło 49–66%. Wszystkie próby: `reports/trials.csv`.

## Uruchamianie (Windows, wystarczy Python 3.11 lub nowszy)

| Plik w `setup` | Co robi |
| --- | --- |
| `test-na-przeszlosci.bat` | pobiera ceny i powtarza cały test |
| `proba-na-sucho.bat` | udaje handel co godzinę, bez Alpaki |
| `start.bat` | handluje co godzinę na koncie papierowym Alpaca |

Do `start.bat` potrzebne jest **osobne** konto papierowe Alpaca: bot Day-Trader zamyka wszystkie pozycje na swoim koncie.
Skopiuj `.env.example` jako `.env` i wklej klucze nowego konta. Program odmówi pracy z kluczem do prawdziwych
pieniędzy i na koncie z cudzymi zleceniami. Plik o nazwie `STOP` w głównym folderze wstrzymuje nowe zakupy.
Gdy komputer śpi, program nie pilnuje pozycji.

## Czego nie wiemy

- Ceny godzinowe obejmują tylko 2 lata (tyle daje Yahoo).
- Dla funduszy (SPY, QQQ, GLD, TLT) koszt 0,02% to założenie, nie pomiar.
- „Egzamin” od 1 listopada 2026 to dopiero 7 tygodni, za mało na pewny wniosek.
- Pomysł z „funding” (opłaty między graczami na krypto) nie był testowany: brak danych.
- Połączenie z Alpaca sprawdzono na atrapie, jeszcze nie na prawdziwym koncie papierowym.

## Pominięte z artykułu

Silnik w Rust (przy handlu co godzinę szybkość nic nie daje) i automatyczna praca zespołu AI według harmonogramu
(role są opisane w `.claude/agents`, ale nic nie uruchamia ich samo).
