"""Post-processing of recognized text.

The upstream ``uz-Latn`` / ``uz-Latin-Russian`` outputs of the TinyASR Uzbek model spell the modified letters with
Turkic-style characters (``ö ğ ş ç``) instead of the official Uzbek Latin digraphs (``oʻ gʻ sh ch``). Verified on
FLEURS uz_uz samples, e.g. model "bor-yöği ... bölgani ... kötarila" vs. reference "bor-yo'g'i ... bo'lgani ...
ko'tarila". The conversion below is optional (Settings → Recognition) and only touches those four letters.
"""

from __future__ import annotations

import re

APOSTROPHES = {
    "ascii": "'",       # o'zbek  — what most people type on a keyboard
    "okina": "ʻ",  # oʻzbek  — official orthography (U+02BB MODIFIER LETTER TURNED COMMA)
}

_CAPS_AFTER = re.compile(r"[A-ZÖĞŞÇ]")


def to_standard_uzbek_latin(text: str, apostrophe: str = "ascii") -> str:
    a = APOSTROPHES.get(apostrophe, apostrophe)
    out: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        if ch == "ö":
            out.append("o" + a)
        elif ch == "ğ":
            out.append("g" + a)
        elif ch == "ş":
            out.append("sh")
        elif ch == "ç":
            out.append("ch")
        elif ch in "ÖĞŞÇ":
            # Upper-case digraph: "SH" inside an all-caps word, "Sh" otherwise.
            nxt = text[i + 1] if i + 1 < n else ""
            prv = text[i - 1] if i > 0 else ""
            all_caps = bool(_CAPS_AFTER.match(nxt)) or (prv.isalpha() and prv.isupper())
            if ch == "Ö":
                out.append("O" + a)
            elif ch == "Ğ":
                out.append("G" + a)
            elif ch == "Ş":
                out.append("SH" if all_caps else "Sh")
            else:
                out.append("CH" if all_caps else "Ch")
        else:
            out.append(ch)
    return "".join(out)


def postprocess(text: str, language: str, standard_latin: bool = True, apostrophe: str = "ascii") -> str:
    text = text.strip()
    if standard_latin and language.lower().startswith("uz-lat"):
        text = to_standard_uzbek_latin(text, apostrophe)
    return text
