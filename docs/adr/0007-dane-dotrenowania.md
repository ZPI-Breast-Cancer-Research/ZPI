# 0007. Dane dotrenowania: stały podział po pacjentce, zamrożony zbiór przebiegu, eksport tym samym kodem co inferencja

Data: 2026-12-04
Status: Proponowana

## Kontekst

ADR 0006 opisuje przebieg dotrenowania (`TrainingRun`), ale nie to, na czym trenuje. P2 wymaga:
- warunek wstępny: część zweryfikowanych badań jest **na stałe** wydzielona jako szpitalny zbiór testowy i nigdy nie trafia do treningu;
- krok 2: trening na poprawkach z domieszką danych MAMA-MIA;
- krok 3: ocena na szpitalnym zbiorze testowym i na zbiorze testowym MAMA-MIA (bramka: osobny ADR);
- driver „Podział danych”: przydział badania do treningu albo do testu zapada raz i nigdy się nie zmienia; badanie może być wyłączone z treningu;
- Q2: ten sam preprocessing w treningu i w inferencji; Q1: dane nie opuszczają szpitala; Q5: dla wersji widać, na jakich danych powstała.

Fakty z kodu:
- zatwierdzona maska leży w buckecie `masks` (`SegmentationResult.accepted_path`), na siatce wejścia modelu: przy zatwierdzeniu bez zmian to maska modelu (`accepted_path = generated_path`), przy poprawce maska poprawiona po konwersji z DICOM SEG (ADR 0004); do czasu konwersji `accepted_path` jest pusty;
- **wejściowe NIfTI (`pre`, `post1`, `post2`) nie są nigdzie zapisywane**: `segmentation.run` konwertuje DICOM z Orthanc w katalogu tymczasowym (`convert_study`), w wyniku zostają tylko `input_series_ids`;
- `Study` zna tylko `orthanc_path`; `PatientID` jest w Orthanc (`list_studies`), nie w bazie;
- jedna pacjentka może mieć kilka badań (historia pacjentki, #154, #166);
- zbiór do treningu bazowego to manifest CSV (`case_id, split, pre, post1, post2, label`, `workers/training/segmentation/dataset.py`), z którego `build_nnunet_dataset.py` buduje katalog nnU-Net; numer i nazwa zbioru są tam stałe (`Dataset501_DCE3`);
- licznik „nowych poprawek” na ekranie Modele liczy poprawki od daty utworzenia najnowszej wersji, niezależnie od tego, czy jakikolwiek trening ich użył;
- Dataset502 (model bazowy) zawiera 233 z 306 oficjalnych przypadków testowych MAMA-MIA; tych, których nie widział trening foldu 0, jest 130;
- #150 (cofnięty w #151) przydzielał rolę z hasha `study_id` w chwili treningu, osobno dla każdego badania, i zamrażał zbiór w `TrainingCase`.

## Rozważane opcje

Przydział do treningu i testu:
- **A. Zapisany w bazie, raz, po pacjentce**: rola `train` / `test` / `excluded` w wierszu badania; badania tej samej pacjentki dostają tę samą rolę; nowa pacjentka losowo (hash), z udziałem testu `RETRAIN_HOLDOUT_PCT`
  - \+ Rola nie zmieni się przy zmianie ustawień ani kodu; widać ją i można ją zaudytować.
  - \+ Brak wycieku między badaniami jednej pacjentki (wcześniejsze w treningu, późniejsze w teście).
  - \- Potrzebny `PatientID` z Orthanc w chwili przydziału.
- **B. Liczony z hasha `study_id` za każdym razem, jak w #150**
  - \+ Bez nowej kolumny.
  - \- Zmiana procentu albo funkcji przesuwa badania między treningiem a testem, czyli łamie driver.
  - \- Badania jednej pacjentki trafiają na różne strony.
- **C. Wybór ręczny przez administratora**
  - \+ Pełna kontrola, np. zbalansowany zbiór testowy.
  - \- Wymaga pracy przy każdym nowym badaniu; bez niej zbiór testowy nie rośnie.

Wejściowe obrazy do eksportu:
- **D. Ponowna konwersja DICOM z Orthanc przy eksporcie, tym samym `convert_study`**
  - \+ Jedna implementacja preprocessingu (Q2), nic nowego w magazynie.
  - \- Eksport pobiera badania z Orthanc (minuty na badanie); trzeba sprawdzić, że wyszła ta sama siatka co przy segmentacji.
- **E. Zapisywanie NIfTI wejścia w MinIO przy segmentacji**
  - \+ Szybki eksport.
  - \- Kopia obrazów każdego badania (setki MB) tylko na wypadek treningu; zmiana w workerze segmentacji; stare badania i tak wymagają D.

## Decyzja

Wybieramy **A** i **D**.

1. **Rola badania** (`Study.training_role`: `train`, `test`, `excluded`, pusta do czasu przydziału).
   - Przydział zapada przy zamrażaniu zbioru przebiegu (pkt 3) dla zweryfikowanych badań bez roli. Nic nie czyta roli wcześniej, więc to ten sam efekt co przydział przy zatwierdzeniu, a jedno zapytanie do Orthanc obsługuje wszystkie badania.
   - Badania łączy pacjentka (`PatientID` z Orthanc): jeśli któreś jej badanie ma już rolę `train` albo `test`, nowe dostaje tę samą; inaczej `test`, gdy `sha256(PatientID) mod 100 < RETRAIN_HOLDOUT_PCT` (domyślnie 20), w przeciwnym razie `train`. `PatientID` nie trafia do bazy.
   - Raz przydzielona rola się nie zmienia. Jedyny wyjątek: administrator może oznaczyć badanie jako `excluded` (np. błędna seria, zgoda); z `excluded` nie ma powrotu, żeby badanie testowe nie trafiło kiedyś do treningu. Zmiana trafia do dziennika.
   - Bez odpowiedzi z Orthanc badanie zostaje bez roli i czeka na następny przebieg.
2. **Co jest przypadkiem treningowym albo testowym**: maska `APPROVED` albo `CORRECTED` z niepustym `accepted_path` (poprawka po konwersji), badanie z rolą `train` albo `test`. Maski puste też (zatwierdzone „brak zmiany”): uczą model, czego nie zaznaczać, a fałszywe zmiany daleko od guza to główny błąd na danych zewnętrznych (AMBL).
3. **Zamrożony zbiór przebiegu** (`TrainingCase`: przebieg, badanie, rola, status maski, `mask_sha256`, `images_sha256`). Start przebiegu (ADR 0006) w tej samej transakcji przydziela role i zapisuje listę przypadków; worker uzupełnia sumy plików, których faktycznie użył. Przypadek usuniętego później badania zostaje w historii bez badania (`study` → `NULL`), więc wersja dalej mówi, na ilu i jakich danych powstała (Q5).
4. **Licznik nowych poprawek** (próg startu, ekran Modele): poprawki (`CORRECTED`, z gotowym plikiem) badań z rolą `train` albo jeszcze bez roli, których nie ma w zbiorze żadnego przebiegu zakończonego sukcesem. Przebieg nieudany albo zatrzymany ich nie zużywa, więc trening można od razu ponowić (P2 2a). Badanie testowe nie zwiększa licznika. Start, po którym żaden przypadek nie trafił do treningu (np. wszystkie nowe poprawki poszły do testu), jest odmawiany i nie zostawia ról.
5. **Eksport** (worker treningu, przed fine-tuningiem):
   - dla każdego przypadku: DICOM z Orthanc → `convert_study` (ten sam kod co inferencja) → sprawdzenie, że serie są te same co `input_series_ids` i że kształt oraz affine zgadzają się z maską; maska z `masks`;
   - niezgodność albo błąd konwersji wyklucza przypadek z tego przebiegu z powodem w `TrainingCase`, nie przerywa przebiegu; zbyt mało przypadków treningowych po wykluczeniach kończy przebieg `failed`;
   - wynik: manifest w formacie `dataset.py` (`case_id` = `study_<id>`, `split` = `train` / `test`) i katalog nnU-Net zbudowany przez `build_nnunet_dataset` z numerem zbioru per przebieg; pliki zostają na dysku maszyny z GPU (Q1), usuwane po zakończeniu przebiegu, w bazie zostają sumy.
6. **Domieszka MAMA-MIA**: przypadki treningowe zbioru modelu bazowego (dla Dataset502 jego `imagesTr`), losowo, `RETRAIN_MAMAMIA_RATIO` (domyślnie 1) na jeden przypadek szpitalny, co najmniej `RETRAIN_MAMAMIA_MIN` (domyślnie 50), z ziarnem równym id przebiegu; lista trafia do manifestu. Walidacja foldu 0: `RETRAIN_BASE_VALIDATION` (domyślnie 50) przypadków z walidacji foldu 0 modelu bazowego. Zbiór testowy MAMA-MIA dla bramki: oficjalne przypadki testowe, których model bazowy nie widział w treningu (130 dla Dataset502), lista w pliku przy wersji. Ich użycie w bramce opisze następny ADR.

Poza tą decyzją: fine-tuning (plany, liczba epok, foldy), bramka jakości, nocne okno.

Kryteria akceptacji (testy):
- start przebiegu: zweryfikowane badania bez roli dostają rolę, a lista przypadków jest zapisana w tej samej transakcji;
- dwa badania jednej pacjentki → ta sama rola, także gdy drugie zostanie zweryfikowane po kilku przebiegach;
- zmiana `RETRAIN_HOLDOUT_PCT` → role już przydzielone się nie zmieniają;
- badanie z rolą `test` nigdy nie trafia do zbioru treningowego i nie zwiększa licznika poprawek;
- `excluded` → badanie nie trafia do żadnego zbioru; nie da się go cofnąć; wpis w dzienniku;
- poprawka w trakcie zapisu (pusty `accepted_path`) → nie trafia do zbioru;
- poprawka użyta w przebiegu zakończonym sukcesem → licznik nowych poprawek ją pomija; w nieudanym albo zatrzymanym → dalej ją liczy;
- Orthanc niedostępny przy przydziale → badanie bez roli, przebieg startuje z tym, co ma rolę;
- eksport: przypadek, którego konwersja daje inną siatkę niż maska → wykluczony z powodem, reszta eksportowana;
- manifest eksportu → `build_nnunet_dataset` buduje z niego katalog nnU-Net.

## Konsekwencje

- Nowa kolumna `Study.training_role` i tabela `training_case`; licznik na ekranie Modele zmienia znaczenie (nie „od ostatniej wersji”, tylko „niewykorzystane”).
- Eksport trwa tyle, ile pobranie i konwersja każdego badania z Orthanc; przy setkach badań to dziesiątki minut na początku przebiegu. Jeśli to za wolno, opcja E wraca jako cache.
- `build_nnunet_dataset` dostaje numer i nazwę zbioru jako parametry (dziś stałe `501`/`DCE3`).
- Wyciek zbioru testowego MAMA-MIA w Dataset502 trzeba opisać w `docs/training.md`; bramka nie może używać przypadków, które model bazowy widział.
- Pierwsze przebiegi będą miały mały szpitalny zbiór testowy (20% kilkudziesięciu badań); bramka musi to uwzględnić (przedziały, nie same średnie).
