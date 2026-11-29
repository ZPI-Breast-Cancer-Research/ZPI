# Ekstrakcja z opisów: wybór modelu językowego

Podsumowanie części badawczej ekstrakcji do raportu końcowego: najważniejsze wyniki, wnioski,
decyzje i decyzje możliwe w przyszłości. Pełna baza wiedzy (hipotezy, konfiguracje, wszystkie
liczby, polecenia) jest w `workers/extraction/experiments/EXPERIMENTS.md`, obliczenia w
`notebook/03_llm_comparison.ipynb` (porównanie modeli) i `notebook/05_postprocessing.ipynb`
(poprawki po modelu).

## Punkt wyjścia

- Moduł zamienia zdjęcie opisu MMG/USG na dane strukturalne: piersi, zmiany, węzły, wniosek z
  BI-RADS. Radiolog sprawdza wynik w aplikacji. Kolejka weryfikacji jest uporządkowana według
  niepewności modelu.
- **Model działa wyłącznie lokalnie** (dane medyczne), na laptopie z GPU 6 GB. To ogranicza
  wybór do modeli ok. 4 mld parametrów w kwantyzacji Q6_K.
- Porównano **Bielik 4.5B** (polski), **Qwen3-4B** i **Gemma 3 4B** na 12 prawdziwych opisach
  i 30 syntetycznych. Każdy model dostał ten sam tekst z OCR. Istotność różnic sprawdzono
  bootstrapem parowanym.

## Najważniejsze wyniki

| model | dokładność pól (`real`) | mocna strona | słaba strona | s / opis |
|---|---|---|---|---|
| Bielik 4.5B | 0,74 [0,69; 0,80] | węzły chłonne, niepewność najlepiej wskazuje błędy | przekłamuje przepisywany tekst | 47 |
| Qwen3-4B | 0,77 [0,69; 0,86] | wierne cytaty, BI-RADS wniosku 12/12, większość pól | pomija prawidłowe węzły | 25 |
| Gemma 3 4B | 0,74 [0,69; 0,79] | – | tworzy nadmiar zmian | 90 |

Po porównaniu sprawdzono dwa sposoby naprawy błędów systematycznych:

| poprawka | Qwen3: węzły F1 | Bielik: słowa spoza tekstu OCR | efekt |
|---|---|---|---|
| reguły w prompcie (v7) | 0,54 → 0,46 | 4,4% → 5,5% | brak |
| reguły w kodzie po modelu | 0,46 → **0,81** | 5,5% → **0,4%** | istotny |

Po poprawkach w kodzie dokładność pól na prawdziwych opisach: Qwen3 0,79, Bielik 0,74. Żadna
różnica między nimi nie jest istotna, także w węzłach (wcześniej Bielik był istotnie lepszy).

Ocena mierzy to, czego używa formularz weryfikacji: typ zmiany porównywany jest po rodzaju
(zmiana ogniskowa, torbiel, zwapnienia, zaburzenie architektoniki), a pewność połączenia
obserwacji, której formularz nie pokazuje, nie wlicza się do wyniku.

## Wnioski i obserwacje

1. **Ogólna dokładność nie rozstrzyga wyboru.** Przy 12 opisach różnice między modelami w
   dokładności pól są nieistotne. Rozstrzygają konkretne, powtarzalne błędy.
2. **Każdy model myli się systematycznie i inaczej.** Qwen3 pomija formułkę „doły pachowe bez
   cech patologii”. Gemma dzieli jedną zmianę na kilka. Bielik w ok. 4% słów gubi polskie znaki,
   robi literówki albo dopisuje słowa. To nie wina ustawień generowania, sprawdzono to testem.
   Błędy systematyczne można poprawiać promptem, więc porównanie mówi więcej o tym, co poprawić,
   niż o tym, który model jest lepszy.
3. **Polski model nie wygrał z założenia.** Bielik rozumie strukturę opisu (węzły), ale słabiej
   przepisuje tekst dosłownie, a tego wymaga schemat (cytaty, lokalizacje, tekst wniosku).
4. **Konwencję wyznacza to, jak wynik jest używany.** Pola tak/nie: `true`, gdy opis cechę
   stwierdza; `false`, gdy jej zaprzecza; `null`, gdy o niej milczy. Formularz pokazuje wtedy
   puste pole, zamiast faktu, którego w opisie nie ma. Złoty standard trzyma się tej reguły,
   modele często wpisują `false` tam, gdzie opis milczy.
5. **Dane syntetyczne są użyteczne, ale łatwiejsze.** Dają o 4–9 pp wyższe wyniki, ale
   odtwarzają te same błędy i podobny ranking. Nadają się do szybkiego testowania poprawek, nie do
   oceny końcowej. Ich skany są czystsze od prawdziwych (CER OCR 1,1% wobec 3,8%).
6. **Małe modele nie słuchają dodatkowych reguł.** Trzy nowe reguły w prompcie nie zmieniły
   żadnego z błędów, choć przykład w prompcie pokazywał dokładnie pomijany przypadek. Te same
   błędy usunęły proste reguły w kodzie: dopisanie prawidłowego węzła ze zdania o dołach
   pachowych i podmiana przekłamanego tekstu na najbliższy fragment tekstu z OCR. Dla modeli tej
   wielkości poprawki w kodzie są skuteczniejsze niż dopisywanie instrukcji.
7. **Wynik po poprawkach jest optymistyczny.** Reguły powstały po obejrzeniu błędów na tych samych
   12 opisach, na których są oceniane, a dane syntetyczne powtarzają te same formułki. Za regułami
   przemawia to, że wszystkie dopisane węzły są poprawne i że korzystają tylko z ogólnych
   sformułowań i tekstu źródłowego. Rozstrzygający będzie test na nowych opisach.
8. **Sprzęt jest realnym ograniczeniem badań.** Konsumencki laptop nie wytrzymywał długiego
   obciążenia GPU. Obliczenia muszą zapisywać postęp po każdym opisie.

## Podjęte decyzje

| decyzja | uzasadnienie |
|---|---|
| LLM tylko lokalnie | dane medyczne nie opuszczają infrastruktury |
| kwantyzacja Q6_K dla wszystkich modeli | Bielik q8_0 z kontekstem 8k nie mieści się w 6 GB VRAM; równe warunki porównania |
| ocena według formularza weryfikacji | metryka ma mierzyć to, co trafia do lekarza: typ zmiany po rodzaju, pola niewidoczne w formularzu poza wynikiem |
| jedna konwencja pól tak/nie: `null`, gdy opis milczy | system przenosi dane z opisu, nie dopowiada; puste pole jest widoczne dla lekarza |
| Gemma 3 4B odrzucona | nadmiar zmian, najsłabsza na danych syntetycznych, najwolniejsza |
| prompt v7 zostaje | bez wpływu na wynik, ale zapisuje konwencje złotego standardu |
| błędy systematyczne poprawiane w kodzie po modelu | reguły w prompcie nie działały, reguły w kodzie tak |
| **Qwen3-4B wybrany (wstępnie)** | po poprawkach nie jest istotnie gorszy w niczym, 1,5–2× szybszy, wiernie przepisuje tekst bez poprawek; nie jest wykazany jako lepszy |
| Bielik 4.5B modelem zapasowym | lepiej wskazuje swoje błędy niepewnością (ważne dla kolejki weryfikacji) |

## Możliwe przyszłe decyzje

| jeśli… | to… |
|---|---|
| test na nowych prawdziwych opisach potwierdzi wynik | Qwen3 zostaje modelem produkcyjnym na stałe |
| na nowych opisach Bielik okaże się istotnie lepszy albo reguły przestaną działać | powrót do Bielika z poprawką tekstu; reguły do przeglądu |
| kolejność kolejki weryfikacji okaże się ważniejsza niż szybkość | ponowne rozważenie Bielika (lepsza korelacja niepewności z błędami) |
| reguły w kodzie nie wystarczą na nowych opisach | większy model (np. Bielik 11B) na mocniejszym sprzęcie albo serwerze uczelni |
| z weryfikacji w aplikacji uzbiera się kilkaset poprawionych opisów | fine-tuning LoRA wybranego modelu; do tego czasu rozbudowa danych syntetycznych |
| radiolog uzna, że brak wzmianki w opisie MMG oznacza brak cechy | zmiana konwencji na `false`, aktualizacja złotego standardu i promptu, ponowna ocena |
