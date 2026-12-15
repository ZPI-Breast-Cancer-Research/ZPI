"""The plain text of a report, cut into what the rules need: the part of each examination, the
conclusion and the sentences. No model is involved."""

import re
from dataclasses import dataclass, field
from functools import lru_cache

from ..matching import fold, quote_similarity
from ..schema import Modalnosc, Strona

_USG_HEADER = re.compile(r"^[\W\d]*(?:w )?(?:badani\w+ )?(?:usg|ultraso\w+)\b")
_MMG_HEADER = re.compile(r"^[\W\d]*(?:w )?(?:badani\w+ )?(?:mammogra\w+|mmg|mgr)\b")
_ALSO_USG = re.compile(r"^\+ ?usg\b")
_TITLE = re.compile(r"^(?:opis(?: badania)?|badanie)\s*:?$")
_CONCLUSION = re.compile(
    r"^(?:r\s?[.:]|wnios\w+|ocena\b|rozpoznanie\b|podsumowanie\b|konkluzja\b|bi-?rads)"
)
# Without any header: words that only an ultrasound report uses.
_USG_WORDS = re.compile(r"echogen|bezechow|echostrukt|od brodawki|gleboko")
_SENTENCE_END = re.compile(r"\n|(?<=[.;!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ])")

_LEFT = re.compile(r"\blew\w+")
_RIGHT = re.compile(r"\bpraw(?:a|y|e|ej|ego|ym|emu|ych|ostronn\w*)\b")
_AXILLA = re.compile(r"\bpach|wezl|wezel")
_INTRAMAMMARY = re.compile(r"wewnatrz ?(?:piers|sut)")
_ONE_AXILLA = re.compile(r"\bdol(?:e|u|em)? pachow(?:y|ym|ego)\b")
_NORMAL = re.compile(
    r"(?<!nie)prawidlow|(?<!nie)typow|\bbez\b|\bnie (?:stwierdz|uwidoczn|wykaz|wida|budz|znalez)"
    r"|niepowiek|niepodejrz|niezmien|\bwoln|w normie"
)
_ABNORMAL = re.compile(r"nieprawidlow|podejrzan|patologiczn|powiekszon|przerzut|meta")
_NEGATION = re.compile(r"\bbez\b|\bnie\b|\bani\b|niepodejrz")


@dataclass(frozen=True)
class Report:
    parts: dict[Modalnosc, list[str]]  # sentences of each examination, without the conclusion
    modalities: frozenset[Modalnosc]
    folded: str
    folded_parts: dict[Modalnosc, str] = field(default_factory=dict)

    def modality_of(self, quote: str, minimum: float = 0.8) -> Modalnosc | None:
        """The only examination whose text holds the quote; None if none or both do."""
        found = [m for m, t in self.folded_parts.items() if quote_similarity(quote, t) >= minimum]
        return found[0] if len(found) == 1 else None


@lru_cache(maxsize=256)
def read_report(text: str) -> Report:
    lines: dict[Modalnosc, list[str]] = {Modalnosc.MAMMOGRAFIA: [], Modalnosc.USG: []}
    start: list[str] = []  # before the first header
    current = start
    headers = set()
    for line in text.splitlines():
        folded = fold(line)
        if not folded or _TITLE.match(folded):
            continue
        if _CONCLUSION.match(folded):
            break
        if _ALSO_USG.match(folded):
            headers |= {Modalnosc.MAMMOGRAFIA, Modalnosc.USG}
            continue
        for modality, header in (
            (Modalnosc.USG, _USG_HEADER),
            (Modalnosc.MAMMOGRAFIA, _MMG_HEADER),
        ):
            if header.match(folded):
                headers.add(modality)
                current = lines[modality]
        current.append(line)
    if start:
        only_usg = not headers and _USG_WORDS.search(fold(" ".join(start)))
        first = Modalnosc.USG if only_usg else Modalnosc.MAMMOGRAFIA
        lines[first] = start + lines[first]
        headers.add(first)
    parts = {
        m: [s.strip() for s in _SENTENCE_END.split("\n".join(found)) if s.strip()]
        for m, found in lines.items()
        if found
    }
    return Report(
        parts, frozenset(headers), fold(text), {m: fold(" ".join(s)) for m, s in parts.items()}
    )


def about_nodes(text: str) -> bool:
    """Whether a sentence is about axillary nodes; a node inside the breast is a lesion."""
    folded = fold(text)
    return bool(_AXILLA.search(folded)) and not _INTRAMAMMARY.search(folded)


def is_normal(sentence: str) -> bool:
    """Whether the sentence says that the nodes it names are normal."""
    folded = fold(sentence)
    if _ABNORMAL.search(folded) and not _NEGATION.search(folded):
        return False
    return bool(_NORMAL.search(folded))


def side_of(sentence: str) -> Strona | None:
    """The side a sentence about nodes names. Without a side, plural words mean both; None when
    the sentence names both sides apart or one axilla without its side."""
    folded = fold(sentence)
    left, right = bool(_LEFT.search(folded)), bool(_RIGHT.search(folded))
    if left != right:
        return Strona.LEWA if left else Strona.PRAWA
    if left or _ONE_AXILLA.search(folded):
        return None
    return Strona.OBUSTRONNIE
