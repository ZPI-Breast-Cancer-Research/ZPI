"""Rule-based fixes applied to the LLM answer: systematic errors of the 4B models that prompt
rules did not move (``postprocess-rules`` and queue 012–013 in ``experiments/EXPERIMENTS.md``).

The rules are frozen: they were written on the 12 real reports, so they are not tuned further on
them (the ``holdout`` check, queue 014, scores them on new reports).

EXAMPLE:
    data = postprocess(parse_response(answer), text)
"""

import re
from difflib import SequenceMatcher

from ..matching import fold, quote_similarity
from ..schema import EkstrakcjaBadania, Modalnosc, Piers, Strona, Wezel

# --- normal axilla nodes -------------------------------------------------------------------------

# prompt rule 7: the USG part starts with "W badaniu usg" or "USG" (also "W USG")
_USG_START = re.compile(r"^\s*(w badaniu usg|w usg\b|usg\b|badanie usg)")
_SENTENCE_END = re.compile(r"(?<=\.)\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ])")
_AXILLA = re.compile(r"\bpach\w*")
_NORMAL = re.compile(
    r"bez cech patolog|bez zmian|niepowieksz|prawidlow|nie stwierdza sie|bez uchwytn|nie uwidaczn"
)
_PATHOLOGIC = re.compile(r"patologiczn")
# one sentence can name several regions, each with its own side:
# "Dół pachowy prawy, nad- i podobojczyce lewe bez cech patologii." -> two nodes
_REGION_SPLIT = re.compile(r",\s*|\s+oraz\s+")
_CLAVICLE = re.compile(r"obojcz")
_SIDE_WORD = re.compile(r"\b(prawy|prawa|prawe|prawej|prawym|lewy|lewa|lewe|lewej|lewym)\b", re.I)
# the node matching threshold of the evaluation
_COVERED = 0.6


def _sentences(text: str):
    """(modality, sentence) for every sentence; MMG until the USG part starts."""
    modality = Modalnosc.MAMMOGRAFIA
    for line in text.split("\n"):
        for sentence in _SENTENCE_END.split(line.strip()):
            if sentence and _USG_START.match(fold(sentence)):
                modality = Modalnosc.USG
            if sentence:
                yield modality, sentence.strip()


def _side(folded: str) -> Strona:
    right = bool(re.search(r"\bpraw", folded))
    left = bool(re.search(r"\blew", folded))
    if right and not left:
        return Strona.PRAWA
    if left and not right:
        return Strona.LEWA
    return Strona.OBUSTRONNIE


def _is_normal_axilla(folded: str) -> bool:
    return bool(
        _AXILLA.search(folded)
        and _NORMAL.search(folded)
        and not _PATHOLOGIC.search(folded.replace("bez cech patologii", ""))
    )


def _regions(sentence: str) -> list[tuple[str, Strona]]:
    """(okolica, side) for every region the sentence names; the side comes from the words of
    that region only. The axilla is "dół pachowy" (the gold convention), any other region is
    copied from the text without its side word and the closing finding."""
    regions = []
    for part in _REGION_SPLIT.split(sentence.rstrip(" .")):
        folded = fold(part)
        if _AXILLA.search(folded):
            regions.append(("dół pachowy", _side(folded)))
        elif _CLAVICLE.search(folded):
            name = _cut_finding(_SIDE_WORD.sub("", part))
            name = re.sub(r"\s+", " ", name).strip(" ,")
            regions.append((name[:1].lower() + name[1:], _side(folded)))
    return regions


def _cut_finding(name: str) -> str:
    """The words before the finding: "nad- i podobojczyce  bez cech patologii" -> "nad- i
    podobojczyce"."""
    words = name.split()
    for i in range(len(words)):
        if _NORMAL.match(fold(" ".join(words[i:]))):
            return " ".join(words[:i])
    return name


def _covers(node: Wezel, modality: Modalnosc, sentence: str, okolica: str) -> bool:
    """The node already stands for this region of the sentence: same modality, a similar quote
    and, for a sentence of several regions, the same kind of region."""
    if node.modalnosc != modality:
        return False
    similar = max(
        quote_similarity(node.cytat, fold(sentence)), quote_similarity(sentence, fold(node.cytat))
    )
    if similar < _COVERED:
        return False
    return _is_axilla(node.okolica) == _is_axilla(okolica)


def _is_axilla(okolica: str) -> bool:
    return bool(_AXILLA.search(fold(okolica))) or not _CLAVICLE.search(fold(okolica))


def add_normal_nodes(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """A normal axilla sentence ("Doły pachowe bez cech patologii") with no node of its modality
    quoting it becomes a node with ``patologiczne = false`` (Qwen3 drops them despite rule 6).
    A sentence naming several regions gives a node per region, each with its own side."""
    added = []
    for modality, sentence in _sentences(text):
        if not _is_normal_axilla(fold(sentence)):
            continue
        if data.modalnosci and modality not in data.modalnosci:
            continue
        for okolica, side in _regions(sentence):
            if any(_covers(node, modality, sentence, okolica) for node in [*data.wezly, *added]):
                continue
            added.append(
                Wezel(
                    modalnosc=modality,
                    strona=side,
                    okolica=okolica,
                    patologiczne=False,
                    cytat=sentence,
                )
            )
    if not added:
        return data
    return data.model_copy(update={"wezly": [*data.wezly, *added]})


# --- verbatim text -------------------------------------------------------------------------------

# the lowest similarity (after folding) at which a value is replaced by the OCR words
SNAP_MIN = 0.8
_WORD = re.compile(r"\S+")


def _snap(value: str | None, text: str, words: list[re.Match]) -> str | None:
    """The run of OCR words (n−1 … n+1 words) most similar to ``value``, when the value is not in
    the text as it is and the run is similar enough; otherwise ``value`` unchanged."""
    if not value or fold(value) in fold(text):
        return value
    target, n = fold(value), len(value.split())
    best, best_ratio = None, SNAP_MIN
    for size in sorted({max(1, n - 1), n, n + 1}):
        for i in range(len(words) - size + 1):
            candidate = text[words[i].start() : words[i + size - 1].end()]
            ratio = SequenceMatcher(None, target, fold(candidate), autojunk=False).ratio()
            if ratio > best_ratio:
                best, best_ratio = candidate, ratio
    return best.strip(" ,;") if best else value


def snap_texts(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """Text values copied with changed letters (Bielik drops Polish characters, mixes words) are
    replaced by the OCR words they were copied from. ``okolica`` and ``budowa`` stay: the gold
    writes them normalised ("dół pachowy" for "Doły pachowe")."""
    words = list(_WORD.finditer(text))

    def snap(value):
        return _snap(value, text, words)

    data = data.model_copy(deep=True)
    for breast in (data.piersi.lewa, data.piersi.prawa):
        breast.skora.stan = snap(breast.skora.stan)
    for lesion in data.zmiany:
        for observation in lesion.obserwacje:
            observation.cytat = snap(observation.cytat)
            observation.typ = snap(observation.typ)
            observation.lokalizacje = [snap(x) for x in observation.lokalizacje]
    for node in data.wezly:
        node.cytat, node.uwagi = snap(node.cytat), snap(node.uwagi)
    data.wniosek.tekst = snap(data.wniosek.tekst)
    data.wniosek.zalecenie = snap(data.wniosek.zalecenie)
    return data


# --- yes/no flags --------------------------------------------------------------------------------

# the words by which a report mentions the feature of each flag (folded text)
FLAG_MENTIONS = {
    "obrzek": re.compile(r"obrzek"),
    "zwapnienia": re.compile(r"(?<!mikro)(zwapn|kalcyf)"),
    "mikrozwapnienia": re.compile(r"mikro ?(zwapn|kalcyf)"),
    "zmiany_ogniskowe": re.compile(r"ognisk|zmian|guz|torbiel|zageszcz"),
}
_SKIN_INFILTRATION = re.compile(r"naciek")


def null_unmentioned_flags(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """A yes/no flag set to ``false`` whose feature the report does not mention becomes ``null``:
    prompt rule 5 ("brak wzmianki to zawsze null") did not stop the models from writing ``false``.
    ``true`` is never touched, and neither is ``false`` for a feature the report names."""
    folded = fold(text)
    mentioned = {flag: bool(pattern.search(folded)) for flag, pattern in FLAG_MENTIONS.items()}
    skin = bool(_SKIN_INFILTRATION.search(folded))

    data = data.model_copy(deep=True)
    for breast in (data.piersi.lewa, data.piersi.prawa):
        _null_flags(breast, mentioned)
        if breast.skora.naciek is False and not skin:
            breast.skora.naciek = None
    for lesion in data.zmiany:
        for observation in lesion.obserwacje:
            if observation.naciek_skory is False and not skin:
                observation.naciek_skory = None
    return data


def _null_flags(breast: Piers, mentioned: dict[str, bool]) -> None:
    for flag, is_mentioned in mentioned.items():
        if getattr(breast, flag) is False and not is_mentioned:
            setattr(breast, flag, None)


# --- all ---------------------------------------------------------------------------------------


def postprocess(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """All rules, in the order of the experiments: normal nodes, verbatim text, flags."""
    return null_unmentioned_flags(snap_texts(add_normal_nodes(data, text), text), text)
