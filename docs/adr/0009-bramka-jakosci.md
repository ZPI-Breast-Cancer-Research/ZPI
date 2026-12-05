# 0009. Bramka jakości: wersja bazowa i dotrenowana na tych samych odłożonych przypadkach

Data: 2026-12-05
Status: Proponowana

## Kontekst

ADR 0008 kończy przebieg dotrenowania wersją `NEW` w rejestrze i odkłada ocenę jakości („bramka jakości”) do tego ADR. Bez niej ekran Modele nie pokazuje, czy dotrenowanie pomogło, a administrator może wypromować wersję, która zapomniała to, co umiała wersja bazowa. P2 krok 3: ocena przed propozycją.

Fakty z kodu i danych:
- frontend ma już kontrakt bramki: `GET /api/models/<wersja>/gate/` → lista warunków `{rule, threshold, value, baseline, studyNumber, passed}` (`GateList.tsx`, reguły `dice_not_lower`, `no_large_drop`); dialog promocji i propozycji ją pobiera. Backend tego adresu nie ma, więc dialog pokazuje błąd wczytania;
- `ModelVersion.metrics` (`dice`, `iou`, `hd95`, …), `metrics_cases` i `dataset` są pokazywane na ekranie Modele; dla segmentacji nic ich nie wypełnia (wartości `1.0.0` wpisano ręcznie);
- eksport (ADR 0007) zostawia testowe badania szpitalne przebiegu w `imagesTs`/`labelsTs` zbioru `Dataset6xx_AL`; nikt na nich nie trenuje;
- Dataset502 zawiera 233 z 306 oficjalnych przypadków testowych MAMA-MIA, 176 w treningu foldu 0. Przypadków testowych, których trening foldu 0 nie widział, jest 130 (73 spoza Dataset502, 57 w walidacji foldu 0). Domieszka dotrenowania (ADR 0007) pochodzi z treningu foldu 0, więc te 130 nie widzi też żadna wersja dotrenowana;
- walidacja nnU-Net po treningu (`summary.json`) liczy Dice z odbiciami lustrzanymi (TTA), na podzbiorze walidacji foldu 0, bez HD95 i bez porównania z bazą;
- inferencja workera segmentacji: `NnUnetModel` z opcjami z `model.json` (dla 502-v1 bez TTA, krok kafla 0,75); trening na RTX 2070 zajmuje prawie całą pamięć karty, więc ocena idzie po treningu, nie obok.

## Rozważane opcje

Na czym oceniać:
- **A. Stały odłożony zbiór MAMA-MIA + testowe badania szpitalne przebiegu, obie wersje tym samym kodem inferencji co w produkcji**
  - \+ Zapominanie widać na zbiorze, którego nie widziała ani baza, ani kandydat; poprawę widać na badaniach z tego szpitala.
  - \+ Liczby są porównywalne między przebiegami (ten sam zbiór MAMA-MIA), a wynik bazy na nim liczy się raz.
  - \- Dodatkowe wnioskowanie (kilkadziesiąt minut na 130 przypadków).
- **B. `summary.json` walidacji nnU-Net**
  - \+ Za darmo.
  - \- Inne ustawienia niż w produkcji (TTA), brak HD95, brak liczby dla bazy, a podzbiór walidacji zmienia się z przebiegiem.
- **C. Tylko badania szpitalne**
  - \- Kilka badań testowych: wynik zależy od jednego trudnego guza; zapominania nie widać.

Co robi wynik:
- **D. Bramka niespełniona → wersja `REJECTED` z powodem; spełniona → zostaje `NEW`, decyzję podejmuje człowiek (propozycja i promocja jak dotąd), widząc bramkę w dialogu**
  - \+ Wersji, która jest gorsza, nie da się wypromować (`REJECTED` nie przechodzi `wrong_status`); bez automatycznych „propozycji systemu” bez autora.
- **E. Spełniona → `CANDIDATE` automatycznie**
  - \- Propozycja w aplikacji ma autora i uzasadnienie; system nie jest autorem.

## Decyzja

Wybieramy **A** i **D**.

1. **Zbiór bramki MAMA-MIA**: oficjalne przypadki testowe MAMA-MIA (`frozen_split_official.csv`, `split=test`) bez przypadków treningu foldu 0 wersji bazowej (`splits_final.json`). Przygotowuje go raz administrator:
   `python -m workers.training.segmentation.gate build-set --root <MAMA-MIA> --split frozen_split_official.csv --base-splits <splits_final.json> --nnunet-raw <katalog>` → `Dataset599_GATE` (`imagesTs`, `labelsTs`, linki do plików MAMA-MIA). Ścieżka w `RETRAIN_GATE_SET`. `RETRAIN_GATE_CASES` (domyślnie 0 = wszystkie) bierze losowy, stały podzbiór (ziarno 0), na test szybkości.
2. **Ocena**: po treningu, przed publikacją, osobny proces (`python -m workers.training.segmentation.gate predict`, jak trening w ADR 0008: zwalnia GPU po zakończeniu, stop z ekranu go kończy, heartbeat co 30 s). Każda wersja tym samym kodem co worker segmentacji (`get_segmentation_model`, opcje z jej `model.json`); maski ocenia istniejący skrypt `segmentation/evaluate.py` (SEG-9: Dice, HD95 w mm, jego reguła pustych masek: pusta po jednej stronie → Dice 0, HD95 poza średnią), więc liczby są porównywalne z dotychczasowymi ewaluacjami.
   - zbiór MAMA-MIA: wersja bazowa tylko wtedy, gdy nie ma jeszcze wyniku na tym zbiorze (`dataset` = nazwa zbioru z liczbą przypadków, wynik w `metrics` bazy, z Dice każdego przypadku); kandydat zawsze;
   - testowe badania szpitalne przebiegu (`imagesTs` zbioru przebiegu): obie wersje, za każdym razem (zbiór zmienia się z przebiegiem).
3. **Warunki** (kody jak w `GateList.tsx`):
   - `dice_not_lower`: średni Dice kandydata na zbiorze MAMA-MIA nie niższy niż bazy o więcej niż `RETRAIN_GATE_DICE_MARGIN` (domyślnie 0,01) — zapominanie;
   - `hospital_dice_not_lower`: to samo na testowych badaniach szpitalnych; bez takich badań warunek nie jest liczony (`passed: null`);
   - `no_large_drop`: żadne testowe badanie szpitalne nie traci więcej niż `RETRAIN_GATE_MAX_DROP` (domyślnie 0,1) Dice względem bazy; wskazuje najgorsze badanie.
   Warunek nieliczony nie blokuje; każdy liczony musi być spełniony.
4. **Zapis**: kandydat dostaje `metrics` (Dice i HD95 na zbiorze MAMA-MIA, w `hospital` te same na badaniach szpitalnych i Dice bazy), `metrics_cases`, `dataset` i `gate` (lista warunków, nowe pole). Wersja bazowa bez wyniku na zbiorze dostaje swój. Niespełniona bramka → `REJECTED`, w `reason` warunki niespełnione; spełniona → `NEW`. Przebieg w obu przypadkach `succeeded` (trening i ocena się udały); nieudana ocena → `failed` „Ocena: …”, bez publikacji.
5. **API**: `GET /api/models/<wersja>/gate/` (uprawnienie `viewModels`) → `gate` wersji albo `null` (wersja opublikowana ręcznie albo bez skonfigurowanego zbioru).
6. **Bez `RETRAIN_GATE_SET`** ocena jest pomijana z ostrzeżeniem w logu; wersja zostaje `NEW` bez bramki, jak w ADR 0008.

Kryteria akceptacji (testy):
- predykcje wersji ocenione skryptem `evaluate.py` (średni Dice, przypadek pominięty przez model = Dice 0, bez HD95);
- zbiór bramki: przypadki testowe MAMA-MIA bez treningu foldu 0 bazy;
- kandydat gorszy na MAMA-MIA o więcej niż margines → `REJECTED` z powodem; w marginesie → `NEW`;
- badanie szpitalne traci więcej niż próg → `no_large_drop` niespełniony, wskazuje to badanie;
- bez testowych badań szpitalnych warunki szpitalne `passed: null`, nie blokują;
- wynik bazy na zbiorze MAMA-MIA liczony raz, w kolejnym przebiegu brany z rejestru;
- nieudana ocena → przebieg `failed` („Ocena: …”), nic nie opublikowane; stop w czasie oceny kończy proces oceny;
- `GET …/gate/` zwraca zapisane warunki albo `null`; wersji `REJECTED` nie da się wypromować.

## Konsekwencje

- Przebieg trwa dłużej o ocenę: kandydat na zbiorze MAMA-MIA i obie wersje na kilku badaniach szpitalnych; pierwszy przebieg na nowej bazie dodatkowo ocenia bazę. Zmierzone na RTX 2070 dla 502-v1 (bez TTA): ok. 10 s na przypadek plus ok. 15 s na wczytanie modelu; Dice zgodny z walidacją nnU-Net tego przypadku do 4 miejsc.
- Na obecnym dysku danych jest 1000 z 1506 przypadków MAMA-MIA: zbiór bramki ma 57 przypadków (testowe z walidacji foldu 0), nie 130; 73 brakujące to przypadki spoza Dataset502, których nie pobrano. Te 57 może też wylosować walidacja przebiegu (ADR 0007); nie szkodzi to ocenie, bo walidacja nie uczy modelu, a publikowany jest checkpoint końcowy. Po dopobraniu brakujących przypadków `build-set` buduje zbiór od nowa; nowa nazwa w `dataset` (inna liczba przypadków) sprawia, że wynik bazy zostanie policzony ponownie.
- Zbiór bramki MAMA-MIA musi być na dysku serwera razem z obrazami (linki do MAMA-MIA); jego nazwa i liczba przypadków trafiają do `dataset` wersji, więc liczby z różnych zbiorów się nie mieszają.
- Bramka chroni przed zapominaniem i spadkiem na badaniach szpitalnych przebiegu; nie mówi, czy model jest dobry klinicznie. Kilka badań szpitalnych to mała próba: `no_large_drop` łapie wyraźne regresje, nie drobne różnice.
- Nowe pole `ModelVersion.gate` (migracja).
