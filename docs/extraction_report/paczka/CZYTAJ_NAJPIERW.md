# Badanie ekstrakcji: uruchomienie na komputerze z kartą NVIDIA

Program zadaje trzem modelom językowym (Qwen3-4B, Bielik 4.5B, Gemma 3 4B) pytania o opisy badań piersi, liczy wyniki i składa z nich raport. Sam zapisuje też, na jakim sprzęcie liczył.

## Ważne: w paczce są zanonimizowane opisy szpitalne

- Nie wrzucaj paczki ani folderu `wyniki` na GitHuba, Discorda, do czatu z AI ani na publiczny dysk.
- Rozpakuj ją na własnym dysku, nie w folderze synchronizowanym z chmurą.
- Po zakończeniu badania usuń paczkę, rozpakowany folder i `wyniki`.

Modele działają lokalnie. Internet jest potrzebny tylko do pobrania bibliotek i modeli.

## Czego potrzebujesz

| Co | Uwagi |
|---|---|
| Karta NVIDIA z aktualnym sterownikiem | polecenie `nvidia-smi` musi działać; program używa pierwszej karty (numer 0) |
| Python 3.11 albo 3.12 | nowszy nie był sprawdzany; w instalatorze Windows zaznacz „Add python.exe to PATH” |
| [LM Studio](https://lmstudio.ai) | zainstaluj i **uruchom raz ręcznie**; w ustawieniach, w części Runtime, wybierz silnik „CUDA llama.cpp” |
| 20 GB wolnego miejsca | modele zajmują 11 GB; pobiorą się same |
| 7-Zip | do rozpakowania paczki i zaszyfrowania wyników |

## Uruchomienie

1. Rozpakuj paczkę 7-Zipem (hasło dostaniesz osobno). Zwykłe „Wyodrębnij wszystko” w Windows nie obsługuje tego szyfrowania.
2. Zamknij gry i inne programy, które używają karty. Laptop podłącz do zasilania.
3. Najpierw próba na jednym opisie z każdego zbioru:

   ```
   uruchom.bat --limit 1 --out proba
   ```

   Linux: `bash uruchom.sh --limit 1 --out proba`. Powstanie `proba/raport/raport.md` z napisem, że to próba.
4. Jeśli próba się udała, uruchom całość: `uruchom.bat` (Linux: `bash uruchom.sh`).

**Jeśli dostałeś paczkę do sprawdzenia nowego promptu** (strojenie), zamiast punktu 4 uruchom krótszy etap i zapisz wyniki w nowym folderze:

```
uruchom.bat --stage tuning --out wyniki-strojenie
```

To 117 pytań; na RTX 5090 powinno to zająć około 10 minut. Odeślij folder `wyniki-strojenie`. Reszta tej instrukcji opisuje pełny etap.

Pełny etap to 441 pytań. Na laptopie z RTX 4050 zajęłyby około 5 godzin; na RTX 5090 powinno pójść dużo szybciej, ale tego nie mierzyliśmy.

**Nie zmieniaj niczego w połowie** (karty, wersji LM Studio, plików). Wszystkie modele muszą działać w tych samych warunkach, inaczej nie da się ich porównać.

## Gdy coś się przerwie

Uruchom ten sam plik jeszcze raz. Każda odpowiedź jest od razu zapisana na dysku, więc program dokończy tylko brakujące opisy. Możesz też przerwać samodzielnie przez Ctrl+C.

| Komunikat | Co zrobić |
|---|---|
| `GPU … °C, czekam do … °C` | nic, program sam chłodzi kartę |
| `Karta nie ostygła` | popraw chłodzenie; progi można zmienić, np. `--cool-at 80 --cool-to 74 --abort-at 88` |
| `za mało wolnej pamięci karty` | zamknij programy, które używają karty |
| `nie trafił do pamięci karty` | w LM Studio wybierz silnik CUDA |
| `Komputer wyłączył się już 2 razy` | sprawdź chłodzenie i sterownik, potem dodaj `--ignore-crashes` |
| `Nie ma LM Studio (polecenia lms)` | uruchom LM Studio raz ręcznie i spróbuj ponownie |

Windows nie uśpi komputera podczas liczenia. Na Linuksie wyłącz usypianie samodzielnie.

## Co odesłać

Cały folder `wyniki`, **zaszyfrowany**, bo odpowiedzi modeli zawierają cytaty z opisów:

```
"C:\Program Files\7-Zip\7z.exe" a -tzip -mem=AES256 -p wyniki.zip wyniki
```

Program zapyta o hasło. Wyślij je inną drogą niż plik.

| W folderze `wyniki` | Co to jest |
|---|---|
| `raport/raport.md` | raport z wstawionymi wynikami, tabelami i sprzętem |
| `raport/wyniki.csv` | wszystkie liczby z raportu, do otwarcia w Excelu |
| `przebiegi/` | warunki i liczby z każdego przebiegu, bez tekstów |
| `odpowiedzi/` | odpowiedzi modeli i odczyty temperatury karty |

## Dlaczego w raporcie jest dużo „BRAK”

To pierwszy etap: punkt odniesienia na zbiorze do strojenia. Pola dotyczące zbioru testowego wypełnią się dopiero w etapie końcowym, gdy prompt i reguły będą ustalone. Do tego czasu program nie uruchomi zbioru testowego. Nie otwieraj też folderu `data/synthetic_test`, żeby test pozostał uczciwy.

Na etap końcowy dostaniesz nową, małą paczkę. Modele pobrane teraz zostaną na dysku i nie trzeba będzie ich pobierać ponownie.
