"""Review: every piece of produced content goes to a human.

Unlike scripts, content is never left as a plain draft. REQ-011 and REQ-012
mean nothing produced here may be treated as ready without a human looking
at it, so review_content() always returns FLAGGED, with at least one reason:
  - it has missing parts                      (MISSING_PARTS)
  - it hits the moderation blocklist          (BLOCKED_WORD)
  - its text may quote the Quran              (POSSIBLE_QURAN)
  - its text may quote a hadith               (POSSIBLE_HADITH)
  - its text has a long quotation             (POSSIBLE_QUOTATION)
  - its text contains Arabic script           (POSSIBLE_ARABIC)
  - none of the above applied                 (NEEDS_ACCURACY_CHECK)

Nothing here ever sets status DRAFT or APPROVED. Only a human approves.

Where each rule looks: the blocklist (src/ideas/moderation_rules.json, via
src.ideas.moderation.load_rules()) is checked against the content's title,
theme and body. The verse/hadith/quotation/Arabic patterns are checked
against the body text only. All matching ignores upper/lower case.

KNOWN LIMITS (a human is still needed):
  - These are pattern matches, not understanding. A quote with no marker
    word gets no specific reason (it still gets NEEDS_ACCURACY_CHECK).
  - The citation pattern (number:number) also matches clock times like 10:30.
  - The Arabic-script rule flags ANY Arabic text, because we cannot tell a
    verse from a name or a dua.
  - Nothing here checks that a quotation, or anything else, is accurate.
"""

import re
from dataclasses import dataclass, replace
from enum import Enum

from src.content.model import Content, ContentStatus


class FlagCode(str, Enum):
    MISSING_PARTS = "missing_parts"
    BLOCKED_WORD = "blocked_word"
    POSSIBLE_QURAN = "possible_quran"
    POSSIBLE_HADITH = "possible_hadith"
    POSSIBLE_QUOTATION = "possible_quotation"
    POSSIBLE_ARABIC = "possible_arabic"
    NEEDS_ACCURACY_CHECK = "needs_accuracy_check"
    PRE_APPROVED = "pre_approved"  # raised by the pipeline, not by review_content


@dataclass(frozen=True)
class FlagReason:
    code: FlagCode
    detail: str  # human-readable, e.g. "possible Quran verse: 'surah'"


@dataclass(frozen=True)
class ReviewResult:
    content: Content  # same content, with its new status
    reasons: tuple    # of FlagReason; never empty


_FLAGS = re.IGNORECASE

_QURAN_PATTERNS = tuple(
    re.compile(p, _FLAGS)
    for p in (
        r"\b(?:surah|sura|ayah|ayat|verse)\b",
        r"\b\d{1,3}\s*:\s*\d{1,3}\b",  # a citation such as 2:255
        r"\ballah (?:says|said|tells us)\b",
    )
)

_HADITH_PATTERNS = tuple(
    re.compile(p, _FLAGS)
    for p in (
        r"\bhadith\b",
        r"\bnarrated\b",
        r"\breported by\b",
        # "sahih muslim", never a bare "muslim", so ordinary uses of the
        # word Muslim do not flag every item.
        r"\b(?:bukhari|sahih muslim|tirmidhi|abu dawud|nasa'?i|ibn majah)\b",
        r"\b(?:sahih|sunan)\b",
        r"\bthe prophet (?:\(?pbuh\)? )?said\b",
        r"\bmessenger of allah\b",
    )
)

_ARABIC = re.compile(r"[؀-ۿ]")
_QUOTED = re.compile(r'"([^"]*)"|“([^”]*)”')
_MIN_QUOTE_WORDS = 4


def _content_text(content: Content) -> str:
    return "\n".join(content.body)


def _first_match(patterns, text):
    for pattern in patterns:
        found = pattern.search(text)
        if found:
            return found.group(0)
    return None


def _long_quotation(text):
    for found in _QUOTED.finditer(text):
        quoted = found.group(1) if found.group(1) is not None else found.group(2)
        if len(quoted.split()) >= _MIN_QUOTE_WORDS:
            return quoted.strip()
    return None


def _blocked_term_in(text, terms):
    # Same rule as src/ideas/moderation.py: a term matches at the START of a
    # word, so "kill" catches "killing" but not "skill".
    for term in terms:
        if term and re.search(r"\b" + re.escape(term), text, _FLAGS):
            return term
    return None


def review_content(content: Content, rules) -> ReviewResult:
    """Review one content item. `rules` is what src.ideas.moderation.load_rules()
    returns. The original content is not changed. Always returns FLAGGED,
    with at least one reason -- content is never left as a plain draft."""
    reasons = []

    missing = content.missing_parts()
    if missing:
        reasons.append(FlagReason(
            FlagCode.MISSING_PARTS, f"missing parts: {', '.join(missing)}"))

    text = _content_text(content)

    everything = " ".join([content.title, content.theme, text])
    blocked = _blocked_term_in(everything, rules.blocked_terms)
    if blocked:
        reasons.append(FlagReason(FlagCode.BLOCKED_WORD, f"blocked word: '{blocked}'"))

    quran = _first_match(_QURAN_PATTERNS, text)
    if quran:
        reasons.append(FlagReason(FlagCode.POSSIBLE_QURAN, f"possible Quran verse: '{quran}'"))

    hadith = _first_match(_HADITH_PATTERNS, text)
    if hadith:
        reasons.append(FlagReason(FlagCode.POSSIBLE_HADITH, f"possible hadith: '{hadith}'"))

    quoted = _long_quotation(text)
    if quoted:
        reasons.append(FlagReason(
            FlagCode.POSSIBLE_QUOTATION, f"possible Quran or hadith quotation: \"{quoted}\""))

    if _ARABIC.search(text):
        reasons.append(FlagReason(
            FlagCode.POSSIBLE_ARABIC, "contains Arabic text (possible Quran or hadith)"))

    if not reasons:
        reasons.append(FlagReason(
            FlagCode.NEEDS_ACCURACY_CHECK, "needs religious accuracy check by a human"))

    return ReviewResult(content=replace(content, status=ContentStatus.FLAGGED), reasons=tuple(reasons))
