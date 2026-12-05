## Cel i zakres

### Cel

Stworzenie narzędzia łączącego przechowywanie badań obrazowych, automatyczną segmentację i przegląd wyników w przeglądarce.

### Zakres

W zakresie:

- dodawanie badań MRI piersi (seria DCE) ręcznie albo z PACS szpitala, wraz z opisem radiologicznym (tekst lub skan),
- automatyczna segmentacja zmiany (nnU-Net) z pomiarami (objętość, wymiary) i oceną niepewności,
- ekstrakcja ustrukturyzowanych danych z opisu (BI-RADS, lokalizacja, wymiar, kształt, brzegi, krzywa) lokalnym modelem językowym,
- weryfikacja i poprawa wyników przez radiologa w przeglądarce, kolejka weryfikacji według niepewności,
- dotrenowanie modelu segmentacji na poprawkach lekarzy, z bramką jakości, ręczną promocją i rollbackiem,
- działanie w całości w infrastrukturze szpitala, w profilach CPU / 1 GPU / 2 GPU.

Poza zakresem:

- diagnoza i użycie kliniczne: system służy wyłącznie do celów badawczych (research use only), nie jest wyrobem medycznym,
- integracja z HIS/RIS (opisy dodawane ręcznie),
- obsługa wielu szpitali w jednej instalacji,
- inne modalności niż MRI piersi (mammografia, USG) po stronie obrazów,
- trening modelu bazowego: odbywa się offline u zespołu, poza systemem.

## Drivery

| ID  | Atrybut                     | Skrót                                                        | Priorytet |
| --- | --------------------------- | ------------------------------------------------------------ | --------- |
| Q1  | Prywatność                  | Dane pacjentek nie opuszczają szpitala, brak PII w logach    | (H, H)    |
| Q2  | Spójność trening–inferencja | Model zespołu daje w szpitalu ten sam wynik                  | (H, H)    |
| Q3  | Niezawodność                | Awaria workera nie gubi pracy lekarza                        | (H, M)    |
| Q4  | Kontrolowana zmiana modelu  | Nowa wersja tylko przez bramkę i decyzję człowieka, rollback | (H, M)    |
| Q5  | Audytowalność               | Dla każdego wyniku wiadomo, skąd pochodzi i kto go zmienił   | (M, M)    |
| Q6  | Czas do wyniku              | Badanie gotowe do weryfikacji w kilka minut                  | (M, L)    |

### P1. Badanie od dodania do weryfikacji

Radiolog dodaje badanie z opisem, system w tle segmentuje zmianę i wyciąga dane z opisu, a radiolog weryfikuje i poprawia wynik.

### P2. Dotrenowanie modelu z poprawek i promocja nowej wersji

System dotrenowuje model na poprawkach lekarzy, ocenia go bramką jakości, a administrator modeli promuje nową wersję albo ją odrzuca.

Pełny opis przepływów i atrybutów jakości: [architecture-drivers.md](architecture-drivers.md).

## C1

```mermaid
flowchart TB
    zespol["<b>Zespół MARIA</b><br/>[Osoba]<br/>Trenuje model bazowy,<br/>dostarcza wersje modelu"]

    subgraph szpital["Szpital (dane pacjentek nie opuszczają tej granicy)"]
        radiolog["<b>Radiolog</b><br/>[Osoba]<br/>Dodaje badania, weryfikuje<br/>i poprawia maski oraz dane z opisu"]
        admin["<b>Administrator</b><br/>[Osoba]<br/>Zarządza kontami i wersjami modeli,<br/>przegląda dziennik zdarzeń i stan systemu"]
        badacz["<b>Badacz</b><br/>[Osoba]<br/>Przegląda wyniki<br/>i metryki modeli (odczyt)"]
        maria["<b>MARIA</b><br/>[System]<br/>Segmentacja zmian w MRI piersi,<br/>ekstrakcja danych z opisów,<br/>weryfikacja i dotrenowanie modeli"]
        pacs["<b>PACS szpitala</b><br/>[System zewnętrzny]<br/>Archiwum badań obrazowych"]
    end

    mamamia["<b>MAMA-MIA</b><br/>[Zbiór danych zewnętrzny]<br/>Publiczny zbiór MRI piersi<br/>z maskami ekspertów"]

    radiolog -- "Dodaje badania i opisy,<br/>weryfikuje wyniki [HTTPS]" --> maria
    admin -- "Zarządza kontami i wersjami modeli [HTTPS]" --> maria
    badacz -- "Przegląda wyniki [HTTPS]" --> maria
    pacs -- "Przesyła badania DICOM<br/>[DICOM C-STORE]" --> maria
    zespol -- "Dostarcza wersje modelu<br/>(wagi + manifest)" --> maria
    zespol -. "Trenuje model bazowy<br/>(offline, poza MARIĄ)" .-> mamamia

    classDef person fill:#08427b,stroke:#052e56,color:#fff
    classDef system fill:#1168bd,stroke:#0b4884,color:#fff
    classDef external fill:#999999,stroke:#6b6b6b,color:#fff
    class radiolog,admin,badacz,zespol person
    class maria system
    class pacs,mamamia external
    style szpital fill:none,stroke:#444,stroke-dasharray: 5 5
```

## C2

```mermaid
flowchart TB
    radiolog["<b>Radiolog</b><br/>[Osoba]"]
    admin["<b>Administrator</b><br/>[Osoba]"]
    badacz["<b>Badacz</b><br/>[Osoba]"]
    pacs["<b>PACS szpitala</b><br/>[System zewnętrzny]"]

    subgraph maria["MARIA [System]"]
        ui["<b>Aplikacja webowa</b><br/>[React, Cornerstone3D]<br/>Lista badań, przeglądarka obrazów,<br/>edycja masek, ekran modeli"]
        proxy["<b>Proxy</b><br/>[nginx]<br/>Jeden punkt wejścia,<br/>autoryzacja dostępu do obrazów"]
        api["<b>API</b><br/>[Django, DRF]<br/>Użytkownicy, badania, weryfikacja,<br/>wersje modeli, przepływ etapów"]

        subgraph tlo["Przetwarzanie w tle [Celery]"]
            direction LR
            wseg["<b>Worker segmentacji</b><br/>[Celery, nnU-Net, GPU]<br/>Konwersja DICOM → NIfTI, inferencja,<br/>niepewność, zapis poprawionej maski"]
            wext["<b>Worker ekstrakcji</b><br/>[Celery, OCR, CPU]<br/>OCR opisu, ekstrakcja pól,<br/>walidacja schematu"]
            wtrain["<b>Worker treningu</b><br/>[Celery, nnU-Net, GPU]<br/>Dotrenowanie, ewaluacja,<br/>bramka jakości"]
            beat["<b>Harmonogram</b><br/>[Celery beat]<br/>Strażnik etapów,<br/>próg dotrenowania"]
        end

        redis[("<b>Broker</b><br/>[Redis]<br/>Kolejki zadań")]
        llm["<b>Serwer LLM</b><br/>[llama.cpp / Ollama]<br/>Lokalny model językowy"]
        mlflow["<b>Śledzenie eksperymentów</b><br/>[MLflow]<br/>Przebiegi treningu i metryki;<br/>zostaje czy nie: ADR 0005"]

        subgraph dane["Dane"]
            direction LR
            orthanc[("<b>Archiwum obrazów</b><br/>[Orthanc, DICOMweb]<br/>Kopia robocza badań,<br/>DICOM SEG")]
            pg[("<b>Baza danych</b><br/>[PostgreSQL]<br/>Badania, statusy etapów, wyniki,<br/>audyt, rejestr wersji modeli")]
            s3[("<b>Magazyn plików</b><br/>[MinIO / wolumen]<br/>NIfTI, maski, próbki treningowe,<br/>wagi opublikowanych wersji")]
        end
    end

    radiolog -- "Używa [HTTPS]" --> ui
    admin -- "Używa [HTTPS]" --> ui
    badacz -- "Używa [HTTPS]" --> ui
    pacs -- "Przesyła badania [DICOM C-STORE]" --> orthanc

    ui -- "API i obrazy [HTTPS]" --> proxy
    proxy -- "/api [JSON/HTTP]" --> api
    proxy -- "/dicom-web po sprawdzeniu sesji [DICOMweb]" --> orthanc

    api -- "Czyta i zapisuje [SQL]" --> pg
    api -- "Zleca zadania" --> redis
    api -- "Skany opisów [S3]" --> s3
    api -- "Upload DICOM i poprawionej maski (SEG),<br/>sprawdza serie [REST, QIDO-RS]" --> orthanc
    api -. "Stan usługi na stronie statusu [REST]" .-> mlflow
    orthanc -. "Powiadamia o nowym badaniu [HTTP]" .-> api

    tlo -- "Pobierają zadania" --> redis
    tlo -- "Statusy, wyniki, heartbeat [SQL]" --> pg
    wseg -- "Pobiera serie i SEG poprawki,<br/>zapisuje SEG modelu [DICOMweb]" --> orthanc
    wseg -- "Pliki, maski; wagi wersji w użyciu,<br/>raz na wersję, do cache [S3]" --> s3
    wext -- "Ekstrakcja [HTTP, API OpenAI]" --> llm
    wext -- "Pobiera skan opisu [S3]" --> s3
    wtrain -- "Próbki treningowe, zbiory testowe;<br/>publikuje wersję: wagi + manifest [S3]" --> s3
    wtrain -- "Maski kandydata do porównania [STOW-RS]" --> orthanc
    beat -- "Zleca zadania okresowe" --> redis
    wtrain -. "Metryki przebiegu [REST]" .-> mlflow

    mlflow -- "Metadane [SQL]" --> pg
    mlflow -- "Artefakty [S3]" --> s3

    classDef person fill:#08427b,stroke:#052e56,color:#fff
    classDef container fill:#438dd5,stroke:#2e6295,color:#fff
    classDef store fill:#2e6295,stroke:#1f4466,color:#fff
    classDef external fill:#999999,stroke:#6b6b6b,color:#fff
    class radiolog,admin,badacz person
    class ui,proxy,api,wseg,wext,wtrain,beat,llm,mlflow container
    class redis,orthanc,pg,s3 store
    class pacs external
    style maria fill:none,stroke:#444,stroke-dasharray: 5 5
    style tlo fill:none,stroke:#888
    style dane fill:none,stroke:#888
```

## Dataflows

Którędy płyną dane i gdzie zostają. Kolejność wywołań i obsługa błędów są w sekcji Sequences.
Diagramy pokazują stan docelowy. Linia przerywana to ścieżka opcjonalna albo przypadek błędu.

### Inferencja

```mermaid
flowchart LR
    pacs["PACS szpitala /<br/>upload w aplikacji"]

    subgraph dane["Dane"]
        orthanc[("Orthanc")]
        s3[("MinIO")]
        pg[("PostgreSQL")]
    end

    subgraph worker["Worker segmentacji"]
        conversion["Konwersja<br/>DICOM → NIfTI"]
        model["Model<br/>(ładowany raz na wersję)"]
        seg["Konwersja<br/>maska → DICOM SEG"]
        back["Konwersja poprawki<br/>DICOM SEG → NIfTI<br/>(kolejka CPU)"]
    end

    ui["Aplikacja webowa"]
    api["API"]

    pacs -- "serie DICOM" --> orthanc
    orthanc -- "serie DICOM" --> conversion
    conversion -- "NIfTI pre, post1, post2<br/>(tylko status ok)" --> model
    conversion -- "NIfTI" --> s3
    conversion -- "manifest serii, status" --> pg
    conversion -. "status inny niż ok:<br/>powód, bez NIfTI" .-> pg

    pg -- "wersja PRODUCTION, weights_uri<br/>(przy każdym zadaniu)" --> model
    s3 -- "models/seg/&lt;wersja&gt;/: wagi, plans.json,<br/>dataset.json, model.json, manifest<br/>(raz na wersję, sprawdzone sumy)" --> model

    model -- "maska, prawdopodobieństwa" --> s3
    model -- "wynik, wersja modelu" --> pg
    model -- "niepusta maska" --> seg
    seg -- "DICOM SEG" --> orthanc

    orthanc -- "serie, DICOM SEG" --> ui
    pg -- "statusy, wyniki" --> api
    api -- "statusy, wyniki" --> ui
    ui -- "poprawiona maska [DICOM SEG]" --> api
    api -- "DICOM SEG poprawki" --> orthanc
    orthanc -- "badanie z SEG poprawki" --> back
    back -- "maska na siatce modelu (NIfTI)" --> s3
    back -- "accepted_path, pomiary" --> pg
```

### Trening

```mermaid
flowchart TB
    subgraph zespol["Zespół: trening bazowy, offline"]
        mamamia[("MAMA-MIA<br/>NIfTI, maski ekspertów")]
        split["frozen_split_official.csv"]
    end

    subgraph szpital["Szpital: dotrenowanie (P2)"]
        pool[("MinIO: NIfTI i zatwierdzone maski")]
        champion["Wagi wersji PRODUCTION"]
        hospital_test[("Szpitalny zbiór testowy")]
    end

    subgraph pipeline["Wspólny kod treningu"]
        manifest["dataset.py<br/>manifest przypadków"]
        build["build_nnunet_dataset.py"]
        raw[("nnUNet_raw<br/>Dataset501_DCE3")]
        preprocess["nnUNetv2_plan_and_preprocess"]
        train["nnUNetv2_train"]
        evaluate["evaluate.py<br/>Dice, HD95"]
    end

    subgraph rejestr["Rejestr modeli (ADR 0005)"]
        versions[("PostgreSQL: module_version<br/>status, metryki, weights_uri")]
        artifacts[("MinIO: models/seg/&lt;wersja&gt;/<br/>wagi, plans.json, dataset.json,<br/>model.json, weights_manifest.json")]
    end

    gate{"Bramka jakości"}
    admin["Administrator modeli"]
    inference["Inferencja"]

    mamamia -- "fazy, maski" --> manifest
    split -- "train / test" --> manifest
    pool -. "próbki z poprawek" .-> manifest
    manifest -- "case_id, split, role, maska" --> build
    build -- "układ nnU-Net, dataset.json" --> raw
    raw -- "imagesTr, labelsTr" --> preprocess
    preprocess -- "dane po preprocessingu, plan" --> train
    champion -. "wagi startowe" .-> train
    train -- "checkpoint, plans.json" --> evaluate
    raw -- "imagesTs, labelsTs:<br/>zamrożony test" --> evaluate
    hospital_test -. "przypadki testowe" .-> evaluate
    train -- "publikacja: wagi,<br/>manifest na końcu" --> artifacts
    train -- "nowa wersja, weights_uri" --> versions
    evaluate -- "metryki" --> versions

    evaluate -. "metryki kandydata" .-> gate
    gate -. "status: kandydat albo odrzucona" .-> versions
    admin -. "zatwierdza: status PRODUCTION" .-> versions
    versions -- "wersja PRODUCTION" --> inference
    artifacts -- "wagi" --> inference
```

Rysunki łączy rejestr modeli ([ADR 0005](adr/0005-rejestr-wersji-modelu-segmentacji.md)): wersja
to wiersz `module_version` z `weights_uri`, a jej wagi leżą w MinIO pod `models/seg/<wersja>/`, z
`weights_manifest.json` wgrywanym na końcu. Inferencja przy każdym zadaniu czyta z bazy wersję
`PRODUCTION`, a wagi pobiera raz na wersję do lokalnego cache i sprawdza ich sumy; promocja i
rollback działają więc od następnego badania, bez restartu. Model bazowy trafia do rejestru szpitala
jako dostarczona wersja (`python -m workers.training.publishing`), więc dane pacjentek nie
opuszczają szpitala. Dotrenowanie ([ADR 0006](adr/0006-przebieg-dotrenowania.md),
[0007](adr/0007-dane-dotrenowania.md), [0008](adr/0008-fine-tuning.md)) startuje z wag wersji
`PRODUCTION`: `worker-training` pobiera badania zamrożonego zbioru z Orthanc i ich maski z MinIO,
trenuje na GPU w osobnym procesie nnU-Net, ocenia wersję bazową i dotrenowaną na tych samych
odłożonych przypadkach ([ADR 0009](adr/0009-bramka-jakosci.md): zbiór MAMA-MIA z dysku danych i
testowe badania szpitalne przebiegu) i publikuje wynik jak każdą wersję: `NEW` z wynikiem bramki
albo `REJECTED`, gdy bramka nie przeszła.

## Sequences

### P1

```mermaid
sequenceDiagram
autonumber
actor R as Radiolog
participant UI as Aplikacja webowa
participant API as API
participant PG as PostgreSQL
participant RD as Redis
participant OR as Orthanc
participant S3 as Magazyn plików
participant WS as Worker segmentacji
participant WE as Worker ekstrakcji
participant LLM as Serwer LLM
participant PACS as PACS szpitala

    Note over UI,OR: Ruch z przeglądarki idzie przez proxy (pominięte dla czytelności)

    alt Upload ręczny
        R->>UI: Dodaje badanie (DICOM zip) i opis
        UI->>API: POST /studies (pliki, opis)
        API->>OR: Zapisuje instancje DICOM [REST]
    else Badanie z PACS
        PACS->>OR: Przesyła badanie [C-STORE]
        OR-)API: Powiadamia o nowym badaniu [HTTP]
    end

    API->>OR: Sprawdza serie i fazy [QIDO-RS]
    alt Brak wymaganej fazy (2b)
        API->>PG: Badanie: status „Błąd” + powód
    else Badanie kompletne
        API->>S3: Zapisuje skan opisu (jeśli plik)
        API->>PG: Badanie + etapy „do zrobienia” (jedna transakcja)
        API->>RD: advance(): zleca segmentację i ekstrakcję (po commicie)
        API-->>UI: 201, status „W kolejce”
    end

    par Segmentacja
        WS->>RD: Pobiera zadanie (kolejka inference)
        WS->>PG: Etap „w toku”, wersja modelu przypięta do etapu
        WS->>OR: Pobiera serie [WADO-RS]
        Note over WS: Konwersja DICOM → NIfTI, inferencja,<br/>niepewność, pomiary
        alt Sukces
            WS->>S3: Zapisuje NIfTI i maskę modelu
            WS->>OR: Zapisuje maskę jako DICOM SEG [STOW-RS]
            WS->>PG: Wynik, niepewność, etap „gotowy”, advance()
        else Błąd (3a)
            WS->>PG: Etap „błąd” + powód
        end
    and Ekstrakcja
        WE->>RD: Pobiera zadanie (kolejka extraction)
        WE->>S3: Pobiera skan opisu
        Note over WE: OCR (jeśli skan)
        WE->>LLM: Ekstrakcja pól [HTTP, API OpenAI]
        LLM-->>WE: JSON z polami
        WE->>PG: Pola, pewność, etap „gotowy”, advance()
    end
    Note over PG: advance(): oba etapy gotowe → „Do weryfikacji”

    loop Co kilka sekund
        UI->>API: GET /studies (statusy etapów)
    end

    R->>UI: Otwiera badanie z kolejki weryfikacji
    UI->>API: GET /studies/{id} (pomiary, formularz)
    UI->>OR: Pobiera serie i DICOM SEG [WADO-RS]
    R->>UI: Poprawia maskę (labelmapa nad fazą pre) i formularz, zatwierdza
    UI->>API: POST approve-mask/ (poprawiona maska jako DICOM SEG, ADR 0004)
    Note over API: Czy plik to SEG, z tego badania,<br/>a maska czeka na weryfikację (inaczej 400 / 409)
    API->>OR: Zapisuje SEG poprawki [REST]
    API->>PG: Maska CORRECTED, UID SEG, kto i kiedy, wpis audytu
    API->>RD: Zleca konwersję poprawki (po commicie)
    API-->>UI: 200, przegląd ze statusem „Zapisywanie”

    WS->>RD: Pobiera zadanie (kolejka segmentation-convert, CPU)
    WS->>OR: Pobiera badanie z SEG poprawki
    Note over WS: Sprawdzenie geometrii (Frame of Reference, faza pre),<br/>SEG → NIfTI na siatce modelu, pomiary
    WS->>S3: Zapisuje poprawioną maskę (NIfTI, etykieta treningowa)
    WS->>PG: accepted_path i pomiary poprawionej maski
```

### P2

```mermaid
sequenceDiagram
autonumber
actor A as Administrator modeli
participant UI as Aplikacja webowa
participant API as API
participant PG as PostgreSQL
participant RD as Redis
participant BT as Harmonogram
participant WT as Worker treningu
participant ML as MLflow
participant S3 as Magazyn plików
participant OR as Orthanc
participant WS as Worker segmentacji

    alt Automatycznie
        BT->>RD: Zadanie okresowe „sprawdź próg” (np. 2:00)
    else Ręcznie
        A->>UI: Uruchamia dotrenowanie
        UI->>API: POST /models/training
        API->>RD: Zleca trening (po commicie)
        API-->>UI: 202, status „W kolejce”
    end

    WT->>RD: Pobiera zadanie (kolejka training)
    WT->>PG: Liczba nowych próbek ≥ próg?
    opt Poniżej progu (tylko tryb automatyczny)
        WT->>PG: Koniec, brak treningu
    end

    WT->>PG: Przebieg treningu „w toku”
    WT->>PG: Wersja PRODUCTION i jej weights_uri
    WT->>S3: Pobiera jej wagi (models/seg/<wersja>/)
    loop Przypadki zamrożonego zbioru przebiegu (ADR 0007)
        WT->>OR: Pobiera DICOM badania, konwersja jak w inferencji
        WT->>S3: Pobiera zatwierdzoną maskę (masks)
        WT->>PG: Sumy SHA-256 albo powód wykluczenia, heartbeat
    end
    Note over WT: Domieszka MAMA-MIA i walidacja z dysku danych<br/>(zbiór modelu bazowego), plany wersji bazowej

    loop Epoki
        WT->>PG: Postęp, ETA, heartbeat
        WT->>ML: Metryki treningu
        Note over WT,WS: Inferencja ma pierwszeństwo do GPU (2b)
    end

    Note over WT: Bramka (ADR 0009): wersja N i N+1 w osobnym procesie<br/>na zbiorze MAMA-MIA z dysku danych i testowych<br/>badaniach szpitalnych z eksportu; Dice, HD95 per przypadek
    WT->>PG: Heartbeat w czasie oceny
    WT->>S3: Publikuje wersję N+1: wagi, manifest na końcu
    alt Bramka przeszła
        WT->>PG: Wersja N+1 NEW (do decyzji), metryki i wynik bramki
    else Bramka nie przeszła (3a)
        WT->>PG: Wersja N+1 REJECTED, niespełnione warunki w powodzie
    end

    A->>UI: Otwiera ekran modeli
    UI->>API: GET /models/compare
    API->>PG: Wynik bramki, metryki per badanie
    API-->>UI: Porównanie N i N+1, badania z największą różnicą
    UI->>OR: Pobiera serie i maski: N, N+1, zatwierdzona [WADO-RS]

    alt Promocja
        A->>UI: Promuje N+1
        UI->>API: POST /models/{id}/promote
        API->>PG: Sprawdza bramkę; N+1 PRODUCTION, N do archiwum; audyt: kto, kiedy
        API-->>UI: 200
    else Odrzucenie (5a)
        A->>UI: Odrzuca z powodem
        UI->>API: POST /models/{id}/reject (powód)
        API->>PG: Wersja „odrzucona”, powód, audyt
    end

    WS->>PG: Przy następnym zadaniu czyta wersję PRODUCTION
    opt Wersji nie ma w cache
        WS->>S3: Pobiera wagi i manifest, sprawdza sumy
    end
    Note over WS: Nowa wersja → przeładowanie wag.<br/>Etapy rozpoczęte na N kończą się na N.

    opt Rollback (6a)
        A->>UI: Przywraca wersję N
        UI->>API: POST /models/{id}/rollback
        API->>PG: N znów PRODUCTION, N+1 do archiwum; audyt: kto, kiedy, powód
    end
```
