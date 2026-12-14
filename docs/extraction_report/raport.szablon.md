# Który mały model językowy najlepiej wyciąga dane z polskich opisów mammografii i USG piersi?

## Streszczenie
Opisy badań piersi są pisane tekstem swobodnym, co utrudnia ich dalsze użycie. Sprawdziliśmy, który z trzech małych modeli językowych działających lokalnie najlepiej zamienia taki opis na dane strukturalne. Porównaliśmy Qwen3-4B, Bielika 4.5B i Gemmę 3 4B na 68 opisach: 60 syntetycznych i 8 szpitalnych. Na opisach syntetycznych dokładność pól wyniosła {{Q1.syn.qwen.field_accuracy}} (Qwen3), {{Q1.syn.bielik.field_accuracy}} (Bielik) i {{Q1.syn.gemma.field_accuracy}} (Gemma). {{zdanie: Q1}} Reguły poprawiające odpowiedzi zmieniły dokładność wybranego modelu o {{Q2.syn.wybrany.reguly.diff}}. ✍ *Jedno zdanie: co z tego wynika dla użycia w aplikacji.*

## 1. Cel i pytania
System wspiera lekarza: wyciąga z opisu dane, które lekarz sprawdza i zatwierdza. Dane medyczne nie mogą opuszczać szpitala, dlatego badamy modele mieszczące się na karcie graficznej z 6 GB pamięci.

- **Pytanie główne (Q1):** który z modeli: Qwen3-4B, Bielik 4.5B czy Gemma 3 4B, najlepiej nadaje się do tego zadania?
- **Teza:** mały model językowy działający lokalnie, wsparty regułami, potrafi wyciągnąć z polskiego opisu dane na tyle dokładnie, żeby lekarz tylko je sprawdzał i poprawiał.
- **Hipoteza (z fazy wstępnej):** najwyższą dokładność pól uzyska Qwen3-4B.
- **Pytania dodatkowe:** ile wynosi szum między przebiegami (Q0), co wnoszą prompt i reguły (Q2), czy wyniki przenoszą się na inne rodzaje opisów (Q3), ile kosztuje OCR (Q4), czy niepewność wskazuje błędne wyniki (Q5), czy model reaguje na pojedynczą zmianę w tekście (Q6).

## 2. Powiązane prace
✍ *Na podstawie listy źródeł z PROTOCOL.md, po przeczytaniu pełnych tekstów: modele lokalne w radiologii, język polski, opisy piersi, dane syntetyczne, zasady raportowania.*

## 3. Dane

| Zbiór | Opisy | Pochodzenie | Rola |
|---|---|---|---|
| Szpitalne | 12 (4 + 8) | zanonimizowane skany opisów | strojenie + test |
| Syntetyczne dev | 35 | GPT (15), Gemini (15), Claude (5) | strojenie |
| Syntetyczne v1 | 30 | Claude | strojenie |
| Syntetyczne test | 60 | GPT (30), Gemini (30) | test |

{{TABELA T0: kategorie BI-RADS, rodzaje badań, liczba zmian i węzłów, długość opisu w każdym zbiorze}}


**Opisy szpitalne.** Otrzymaliśmy 12 opisów już zanonimizowanych. Dane wzorcowe do wszystkich przygotował ręcznie autor pracy.

### 3.1 Jak powstały opisy syntetyczne

Prawdziwych opisów jest mało i nie można ich swobodnie udostępniać, dlatego większość danych wygenerowaliśmy. Metodę oparliśmy na dwóch pracach. Bose i in. [1] najpierw planowali scenariusz z docelową kategorią RADS, a dopiero potem zlecali modelom językowym napisanie opisu w stylu jednego z pięciu profili radiologa. Doremus i in. [2] zaproponowali, żeby z syntetycznych danych tabelarycznych tworzyć tekst kliniczny, dzięki czemu każdy rekord ma obie postacie. Przebieg naszej metody pokazuje rysunek 1.

**Rysunek 1. Generowanie opisów syntetycznych**

![Generowanie opisów syntetycznych](figures/generowanie.png)

*Niebieskie: kroki programu. Pomarańczowe: model językowy. Zielone: dane wzorcowe i gotowy opis.*

**Plan i scenariusz.** Program najpierw rozdziela między opisy kategorie BI-RADS, rodzaje badań i style w zadanych proporcjach. Potem losuje zmiany, których cechy pasują do danej kategorii, oraz węzły, skórę i budowę piersi. Losowanie ma stałe ziarno, więc plan można odtworzyć. Podobnie jak w [1] scenariusz powstaje przed tekstem, ale określa nie tylko kategorię, lecz wszystkie fakty. Powstaje z niego pełny rekord w schemacie systemu, co odpowiada przejściu od tabeli do tekstu z [2].

**Pisanie.** Teksty testowe napisały po połowie GPT i Gemini, przez zwykłe okno czatu, tak jak w [1]. Żaden z nich nie jest ocenianym modelem. Używamy pięciu stylów: szpitalnego, opisowego, zwięzłego, bez nagłówka i przepisanego z literówkami. Fakty podajemy jako notatki po angielsku, razem z wylosowanym sposobem pisania. Wprowadziliśmy to po próbie z faktami po polsku, w której GPT powtórzył ich brzmienie w 61% przypadków (334 z 549), przez co opisy były do siebie zbyt podobne.

**Oddzielenie od danych szpitalnych.** Opisy testowe są wzorowane tylko na układzie otrzymanych, zanonimizowanych opisów: na kolejności części, nagłówkach i typowych skrótach. GPT i Gemini, które napisały teksty testowe, nie dostały żadnego opisu szpitalnego. Sprawdziliśmy to programem: polecenia dla nich nie zawierają ani jednego ciągu pięciu kolejnych słów z 12 opisów szpitalnych. Zbiór v1 i 5 opisów dev napisał Claude; służą tylko do strojenia.

**Kontrola.** Autor tekstu oznacza każdy fakt znacznikiem. Program sprawdza, czy są wszystkie fakty oraz czy zgadzają się liczby, strony, cechy i BI-RADS. Niezgodny opis wraca do poprawy. Za pierwszym razem kontrolę przeszło 48 z 60 opisów testowych, po jednej poprawce 58, a po dwóch wszystkie. Na końcu program usuwa znaczniki i uzupełnia wzorzec o określenia przepisane dosłownie z tekstu.

**Różnica względem literatury.** W [1] każdy opis sprawdzali radiolodzy w dwóch etapach. My nie mieliśmy takiej możliwości: zgodność z faktami sprawdza program, a autor pracy przejrzał 10 opisów ze zbioru do strojenia. Realizmu klinicznego nie ocenił więc specjalista.

{{TABELA T0b: style, kategorie i autorzy opisów syntetycznych}}

### 3.2 Czy zbiory są wystarczająco różnorodne

Różnorodność mierzymy liczbowo, osobno dla każdego zbioru. Zbiory mają różną wielkość, dlatego porównujemy losowe próbki po 12 opisów.

| Co sprawdzamy | Miara | Szpitalne | v1 | dev | test |
|---|---|---|---|---|---|
| Powtarzanie zwrotów | distinct-4: odsetek niepowtórzonych ciągów 4 słów [3] | {{J.real.distinct4}} | {{J.v1.distinct4}} | {{J.dev.distinct4}} | {{J.test.distinct4}} |
| Podobieństwo opisów | średni cosinus TF-IDF wszystkich par | {{J.real.cos}} | {{J.v1.cos}} | {{J.dev.cos}} | {{J.test.cos}} |
| Prawie identyczne opisy | najwyższy cosinus w całym zbiorze | {{J.real.maxcos}} | {{J.v1.maxcos}} | {{J.dev.maxcos}} | {{J.test.maxcos}} |
| Bogactwo słownictwa | MATTR, okno 50 słów [4] | {{J.real.mattr}} | {{J.v1.mattr}} | {{J.dev.mattr}} | {{J.test.mattr}} |
| Długość | średnia ± odchylenie, w słowach | {{J.real.dl}} | {{J.v1.dl}} | {{J.dev.dl}} | {{J.test.dl}} |
| Rozkład BI-RADS | entropia znormalizowana (1 = równy rozkład) | {{J.real.entropia}} | {{J.v1.entropia}} | {{J.dev.entropia}} | {{J.test.entropia}} |
| Zgodność ze słownictwem szpitalnym | odsetek słów szpitalnych obecnych w zbiorze | – | {{J.v1.pokrycie}} | {{J.dev.pokrycie}} | {{J.test.pokrycie}} |
| Niezależność testu od strojenia | najwyższy cosinus między opisem testowym a strojeniowym | {{J.real.przeciek}} | – | – | {{J.test.przeciek}} |

{{WYKRES W0: rozkład podobieństwa par opisów w każdym zbiorze}}

Miary te mówią, czy opisy różnią się od siebie, a nie czy są realistyczne klinicznie.

✍ *Który zbiór jest najbardziej powtarzalny i co to znaczy dla wyników.*

**Podział.** Promptu i reguł nie strojono na 60 syntetycznych opisach testowych i na nich opieramy odpowiedź na pytanie główne. Wyniki na opisach syntetycznych i szpitalnych podajemy osobno.


## 4. System
Skan → OCR → model językowy z wymuszonym schematem JSON → reguły → kontrola i ocena niepewności → lekarz.

| Element | Wartość |
|---|---|
| Modele | Qwen3-4B-Instruct-2507, Bielik-4.5B-v3.0-Instruct, Gemma-3-4B-it, wszystkie Q6_K |
| Sumy kontrolne plików modeli | {{konf.qwen.sha}}, {{konf.bielik.sha}}, {{konf.gemma.sha}} |
| Serwer | LM Studio {{konf.serwer.wersja}} ({{konf.serwer.silnik}}), temperatura 0, kontekst 8192 |
| Prompt, schemat, kod | {{konf.prompt}}, {{konf.schemat}}, commit {{konf.commit}} |

Reguły przyjęte podczas strojenia: {{TABELA TR: nazwa, co poprawia, opis, który ją uzasadnił}}

### 4.1 Sprzęt i oprogramowanie

Wszystkie eksperymenty wykonano na jednym komputerze, bez połączenia z zewnętrznymi usługami modeli.

| Element | Wartość |
|---|---|
| Komputer | {{sprzet.komputer}} |
| Procesor | {{sprzet.procesor}} |
| Pamięć RAM | {{sprzet.ram}} |
| Karta graficzna | {{sprzet.karta}} |
| Sterownik karty | {{sprzet.sterownik}} |
| System | {{sprzet.system}} |
| Serwer modeli | LM Studio {{konf.serwer.wersja}} |
| Python | {{sprzet.python}} |

| Model | Plik | Warstwy na karcie | Zajęta pamięć karty | Czas na opis (strojenie) |
|---|---|---|---|---|
| Qwen3-4B | 3,3 GB | {{sprzet.qwen.gpu}} | {{sprzet.qwen.vram}} | {{B.dev.qwen.czas}} s |
| Bielik 4.5B | 3,9 GB | {{sprzet.bielik.gpu}} | {{sprzet.bielik.vram}} | {{B.dev.bielik.czas}} s |
| Gemma 3 4B | 3,2 GB | {{sprzet.gemma.gpu}} | {{sprzet.gemma.vram}} | {{B.dev.gemma.czas}} s |

Między opisami robiono przerwy na chłodzenie karty; nie wliczamy ich do czasu na opis. Przy {{sprzet.spowolnione}} opisach karta zwolniła z powodu temperatury, a {{sprzet.powtorki}} razy przerwano odpowiedź i powtórzono ją po schłodzeniu. {{zdanie: sprzet}}

## 5. Metoda
- **Dokładność pól** (główna miara): odsetek pól formularza lekarza zgodnych z wzorcem. Gdy model pominie zmianę, obserwację lub węzeł, błędami są wszystkie ich pola wypełnione we wzorcu, a gdy je zmyśli, wszystkie pola wypełnione w odpowiedzi.
- **Dokładność pól w parach** (miara dodatkowa): to samo, ale tylko dla zmian, obserwacji i węzłów, które model znalazł. Pokazuje, jak dokładnie je opisał, i nie uwzględnia pominięć.
- **F1 zmian i węzłów:** czy model znalazł właściwe zmiany i węzły, bez pominięć i nadmiarowych.
- **Pozostałe:** BI-RADS z wniosku, czas na opis, słowa spoza tekstu. Odpowiedź, której nie da się odczytać, liczymy jako błędną.
- **Niepewność wyników:** sparowany bootstrap po opisach, 10 000 losowań, przedziały 95%.
- **Porównanie główne (Q1)** obejmuje trzy pary modeli na 60 opisach, dlatego ich przedziały liczymy na poziomie 98,3% (poprawka Bonferroniego). Pozostałe porównania są pomocnicze.
- **Wybór modelu**, ustalony przed testem: (1) najwyższa dokładność pól; (2) jeśli nie wykażemy różnicy, mniej błędów strony i BI-RADS; (3) potem krótszy czas na opis.
- **Punkt odniesienia:** najwyższa kategoria BI-RADS znaleziona w tekście wyrażeniem regularnym, bez modelu.
- **Analiza błędów:** pominięta albo dodana zmiana, obserwacja lub węzeł liczy się tu jako jeden błąd, niezależnie od liczby jej pól.
- **Strojenie:** {{strojenie.iteracje}} iteracji, w każdej jedna zmiana; przyjęto {{strojenie.przyjete}}. Konfigurację zamrożono przed testem (commit {{konf.commit}}).

**Szum (Q0).** Ten sam przebieg powtórzono 3 razy. Dokładność pól różniła się najwyżej o {{Q0.qwen.rozstep}} (Qwen3), {{Q0.bielik.rozstep}} (Bielik) i {{Q0.gemma.rozstep}} (Gemma). Mniejszych różnic nie interpretujemy.

{{TABELA T1}}

### 5.1 Punkt odniesienia na zbiorze do strojenia

Przed strojeniem wszystkie modele odpowiedziały na 69 opisów z tym samym promptem (v8) i bez reguł. Wyniki służą do znalezienia błędów, a nie do wyboru modelu.

{{TABELA TB}}

| Różnica dokładności pól (69 opisów) | |
|---|---|
| Qwen3 − Bielik | {{B.dev.qwen_bielik}} |
| Qwen3 − Gemma | {{B.dev.qwen_gemma}} |
| Bielik − Gemma | {{B.dev.bielik_gemma}} |

{{WYKRES WB1: różnice między modelami na zbiorze do strojenia}}

Najwyższy BI-RADS odczytany samym wyrażeniem regularnym: {{B.dev.regex.birads}}.

Pola z największą liczbą błędów:

{{TABELA TB8}}

{{WYKRES WB5: rodzaje błędów na zbiorze do strojenia}}

## 6. Wyniki

### 6.1 Porównanie modeli (Q1)

| 60 opisów syntetycznych | Qwen3 | Bielik | Gemma 3 |
|---|---|---|---|
| Dokładność pól | {{Q1.syn.qwen.field_accuracy}} | {{Q1.syn.bielik.field_accuracy}} | {{Q1.syn.gemma.field_accuracy}} |
| Dokładność pól w parach | {{Q1.syn.qwen.paired_accuracy}} | {{Q1.syn.bielik.paired_accuracy}} | {{Q1.syn.gemma.paired_accuracy}} |
| F1 zmian | {{Q1.syn.qwen.zmiany_f1}} | {{Q1.syn.bielik.zmiany_f1}} | {{Q1.syn.gemma.zmiany_f1}} |
| F1 węzłów | {{Q1.syn.qwen.wezly_f1}} | {{Q1.syn.bielik.wezly_f1}} | {{Q1.syn.gemma.wezly_f1}} |
| BI-RADS wniosku | {{Q1.syn.qwen.birads}} | {{Q1.syn.bielik.birads}} | {{Q1.syn.gemma.birads}} |
| Błędna strona | {{Q1.syn.qwen.strona_bledy}} | {{Q1.syn.bielik.strona_bledy}} | {{Q1.syn.gemma.strona_bledy}} |
| Czas na opis [s] | {{Q1.syn.qwen.czas}} | {{Q1.syn.bielik.czas}} | {{Q1.syn.gemma.czas}} |
| Nieczytelne odpowiedzi | {{Q1.syn.qwen.bledy}} | {{Q1.syn.bielik.bledy}} | {{Q1.syn.gemma.bledy}} |

Najwyższy BI-RADS odczytany samym wyrażeniem regularnym: {{Q1.syn.regex.birads}}.

| Różnica dokładności pól | 60 syntetycznych | 8 szpitalnych | razem 68 |
|---|---|---|---|
| Qwen3 − Bielik | {{Q1.syn.qwen_bielik}} | {{Q1.real.qwen_bielik}} | {{Q1.all.qwen_bielik}} |
| Qwen3 − Gemma | {{Q1.syn.qwen_gemma}} | {{Q1.real.qwen_gemma}} | {{Q1.all.qwen_gemma}} |
| Bielik − Gemma | {{Q1.syn.bielik_gemma}} | {{Q1.real.bielik_gemma}} | {{Q1.all.bielik_gemma}} |

{{zdanie: Q1}}

{{WYKRES W1: różnice między modelami z przedziałami}}

✍ *2–3 zdania: w czym jeden model jest lepszy i czy ma to znaczenie w aplikacji.*

### 6.2 Wpływ promptu i reguł (Q2)

| Konfiguracja (60 syntetycznych) | Qwen3 | Bielik | Gemma 3 |
|---|---|---|---|
| Prompt wyjściowy (v8), bez reguł | {{Q2.syn.qwen.v8}} | {{Q2.syn.bielik.v8}} | {{Q2.syn.gemma.v8}} |
| Nowy prompt, bez reguł | {{Q2.syn.qwen.prompt}} | {{Q2.syn.bielik.prompt}} | {{Q2.syn.gemma.prompt}} |
| Nowy prompt i nowe reguły | {{Q2.syn.qwen.final}} | {{Q2.syn.bielik.final}} | {{Q2.syn.gemma.final}} |
| Dawna konfiguracja (v7 i dawne reguły) | {{Q2.syn.qwen.v7}} | {{Q2.syn.bielik.v7}} | – |

Reguły zmieniły dokładność o {{Q2.syn.qwen.reguly.diff}} u Qwena, {{Q2.syn.bielik.reguly.diff}} u Bielika i {{Q2.syn.gemma.reguly.diff}} u Gemmy. {{zdanie: Q2}}

{{TABELA T3: wpływ każdej reguły osobno}}

{{WYKRES W2: wynik po kolejnych iteracjach strojenia}}

✍ *Która zmiana dała najwięcej i dlaczego.*

### 6.3 Różne rodzaje opisów (Q3)
Dokładność pól wybranego modelu wyniosła {{Q3.syn.wybrany}} na opisach syntetycznych i {{Q3.real.wybrany}} na szpitalnych. Na tekstach GPT było to {{Q3.gpt.wybrany}}, a na tekstach Gemini {{Q3.gemini.wybrany}}.

{{TABELA T4}}

✍ *Czy opisy syntetyczne są łatwiejsze od prawdziwych.*

### 6.4 Koszt odczytu skanu (Q4)
Średni odsetek błędnych znaków OCR wyniósł {{Q4.real.cer}} na skanach szpitalnych. Dokładność pól zmieniła się względem czystego tekstu o {{Q4.real.diff}} na skanach i o {{Q4.img2.diff}} na obrazach najgorszej jakości.

{{TABELA T5}}

{{WYKRES W3: błędy OCR a wynik}}

### 6.5 Czy niepewność wskazuje błędy (Q5)
Korelacja niepewności z odsetkiem błędów wyniosła {{Q5.all.wybrany.rho}}. Gdyby lekarz sprawdził 20 najbardziej niepewnych opisów z 68, usunąłby {{Q5.all.wybrany.top20}} wszystkich błędów; przy losowym wyborze byłoby to średnio {{Q5.all.losowo20}}. {{zdanie: Q5}}

{{TABELA T6}}

{{WYKRES W4: błędy, które zostają po sprawdzeniu najbardziej niepewnych opisów}}

### 6.6 Reakcja na jedną zmianę w tekście (Q6)

| Zmiana w opisie | Qwen3 | Bielik | Gemma 3 |
|---|---|---|---|
| Zamiana stron lewa/prawa | {{Q6.strona.qwen}} | {{Q6.strona.bielik}} | {{Q6.strona.gemma}} |
| Inny wymiar | {{Q6.wymiar.qwen}} | {{Q6.wymiar.bielik}} | {{Q6.wymiar.gemma}} |
| Inna kategoria BI-RADS | {{Q6.birads.qwen}} | {{Q6.birads.bielik}} | {{Q6.birads.gemma}} |
| Zaprzeczenie ↔ obecność mikrozwapnień | {{Q6.mikro.qwen}} | {{Q6.mikro.bielik}} | {{Q6.mikro.gemma}} |
| Usunięte zdanie o węzłach | {{Q6.wezly.qwen}} | {{Q6.wezly.bielik}} | {{Q6.wezly.gemma}} |
| Usunięty nagłówek USG | {{Q6.naglowek.qwen}} | {{Q6.naglowek.bielik}} | {{Q6.naglowek.gemma}} |
| Bez polskich znaków, literówki | {{Q6.znaki.qwen}} | {{Q6.znaki.bielik}} | {{Q6.znaki.gemma}} |

## 7. Analiza błędów
Na zbiorze testowym wybrany model popełnił {{bledy.wybrany.razem}} błędów: {{bledy.wybrany.brak}} pominięć, {{bledy.wybrany.nadmiar}} informacji nadmiarowych i {{bledy.wybrany.zle}} złych wartości. Najwięcej błędów dotyczyło: {{bledy.wybrany.pole1}}.

{{TABELA T8}}

{{WYKRES W5: rodzaje błędów na zbiorze testowym}}

✍ *Opis 10 najgorszych wyników: przyczyna każdego i które błędy byłyby groźne, np. zła strona albo BI-RADS. Przykłady tylko z opisów syntetycznych, bez cytatów ze szpitalnych.*

## 8. Dyskusja
✍ *Odpowiedź na pytanie główne, porównanie z literaturą, znaczenie dla aplikacji, co dalej.*

## 9. Ograniczenia
- Większość testu to opisy napisane przez modele językowe; nie oceniał ich radiolog.
- 60 opisów pozwala wykryć różnicę dokładności pól między dwoma modelami rzędu 0,05–0,08, zależnie od pary (szacunek na opisach do strojenia, moc 80%). Mniejsza mogła pozostać niezauważona.
- Sprawdziliśmy trzy modele w jednej kwantyzacji i na jednym komputerze. {{zdanie: sprzet}}

## 10. Wnioski
{{zdanie: Q1}} {{zdanie: Q2}} {{zdanie: Q5}} ✍ *Rekomendacja: który model i w jakiej konfiguracji.*

## Bibliografia
[1] K. Bose, A. Kumar, R. Soundararajan i in., *Multi-RADS Synthetic Radiology Report Dataset and Head-to-Head Benchmarking of 41 Open-Weight and Proprietary Language Models*, arXiv:2601.03232, 2026.

[2] O. Doremus, A. Guerra-Adames, M. Avalos-Fernandez, V. Jouhet, C. Gil-Jardiné, E. Lagarde, *Synthetic medical data generation: state of the art and application to trauma mechanism classification*, arXiv:2508.02771, 2025 (przyjęte na CIBB 2025).

[3] J. Li i in., *A Diversity-Promoting Objective Function for Neural Conversation Models*, NAACL 2016. ✍ *sprawdzić dane przed oddaniem*

[4] M. A. Covington, J. D. McFall, *Cutting the Gordian Knot: The Moving-Average Type–Token Ratio (MATTR)*, Journal of Quantitative Linguistics, 2010. ✍ *sprawdzić dane przed oddaniem*

✍ *Kolejne pozycje z rozdziału 2.*

## Załączniki
A. Pełny prompt. B. Schemat danych. C. Lista kontrolna MI-CLEAR-LLM. D. Wszystkie przebiegi z konfiguracją. E. Zmiany względem protokołu.
