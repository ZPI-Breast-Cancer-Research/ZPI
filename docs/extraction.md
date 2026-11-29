# Ekstrakcja z opisów: wybór modelu językowego

Podsumowanie części badawczej ekstrakcji do raportu końcowego: najważniejsze wyniki, wnioski,
decyzje i decyzje możliwe w przyszłości. Pełna baza wiedzy (hipotezy, konfiguracje, wszystkie
liczby, polecenia) jest w `workers/extraction/experiments/EXPERIMENTS.md`, obliczenia w
`notebook/03_llm_comparison.ipynb`.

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
6. **Sprzęt jest realnym ograniczeniem badań.** Konsumencki laptop nie wytrzymywał długiego
   obciążenia GPU. Obliczenia muszą zapisywać postęp po każdym opisie.

## Podjęte decyzje

| decyzja | uzasadnienie |
|---|---|
| LLM tylko lokalnie | dane medyczne nie opuszczają infrastruktury |
| kwantyzacja Q6_K dla wszystkich modeli | Bielik q8_0 z kontekstem 8k nie mieści się w 6 GB VRAM; równe warunki porównania |
| ocena według formularza weryfikacji | metryka ma mierzyć to, co trafia do lekarza: typ zmiany po rodzaju, pola niewidoczne w formularzu poza wynikiem |
| jedna konwencja pól tak/nie: `null`, gdy opis milczy | system przenosi dane z opisu, nie dopowiada; puste pole jest widoczne dla lekarza |
| Gemma 3 4B odrzucona | nadmiar zmian, najsłabsza na danych syntetycznych, najwolniejsza |
| wybór Bielik – Qwen3 odłożony | brak istotnej różnicy w dokładności; oba błędy wyglądają na naprawialne |

## Możliwe przyszłe decyzje

| jeśli… | to… |
|---|---|
| reguła o prawidłowych węzłach naprawi Qwen3 | **Qwen3 modelem produkcyjnym** (obecny kierunek): 2× szybszy, wierne cytaty |
| reguła o dosłownym przepisywaniu naprawi Bielika | ponowne porównanie; Bielik wygrywa korelacją niepewności z błędami, ważną dla kolejki weryfikacji |
| żadna poprawka promptu nie wystarczy | większy model (np. Bielik 11B) na mocniejszym sprzęcie albo serwerze uczelni |
| z weryfikacji w aplikacji uzbiera się kilkaset poprawionych opisów | fine-tuning LoRA wybranego modelu; do tego czasu rozbudowa danych syntetycznych |
| radiolog uzna, że brak wzmianki w opisie MMG oznacza brak cechy | zmiana konwencji na `false`, aktualizacja złotego standardu i promptu, ponowna ocena |
