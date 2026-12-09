"""Review: every subtitle line goes to a human, like src/content/review.py.

review_subtitle_lines() always flags every line, with at least one reason:
  - its timing was only estimated                 (TIMING_NEEDS_CHECK)
  - it arrived already approved (refused)         (PRE_APPROVED)
  - it hits the moderation blocklist               (BLOCKED_WORD)
  - its text may quote the Quran                   (POSSIBLE_QURAN)
  - its text may quote a hadith                     (POSSIBLE_HADITH)
  - its text has a long quotation, on one line
    or spread across several lines                 (POSSIBLE_QUOTATION)
  - its text contains Arabic script                 (POSSIBLE_ARABIC)
  - none of the above applied                       (NEEDS_HUMAN_CHECK)

A line that arrives needs_correction STAYS needs_correction here -- it is
never changed back to flagged -- but it still gets every other reason that
applies to it; the timing reason never hides the rest. Nothing here ever
sets status DRAFT or APPROVED, and the text and times are never changed.

Where each rule looks: the blocklist (via src.ideas.moderation.load_rules())
and the verse/hadith/quotation/Arabic patterns are checked against each
line's own text. Multi-line quotes are found by looking across the whole
list of lines together, in order.

KNOWN LIMITS (a human is still needed):
  - These are pattern matches, not understanding.
  - The cross-line quote check only counts quote marks; unusual or nested
    punctuation can confuse it.
  - The Arabic-script rule flags ANY Arabic text, because we cannot tell a
    verse from a name or a dua.
"""

import re
from dataclasses import dataclass, replace
from enum import Enum

from src.subtitles.model import SubtitleLine, SubtitleLineStatus


class FlagCode(str, Enum):
    TIMING_NEEDS_CHECK = "timing_needs_check"
    PRE_APPROVED = "pre_approved"
    BLOCKED_WORD = "blocked_word"
    POSSIBLE_QURAN = "possible_quran"
    POSSIBLE_HADITH = "possible_hadith"
    POSSIBLE_QUOTATION = "possible_quotation"
    POSSIBLE_ARABIC = "possible_arabic"
    NEEDS_HUMAN_CHECK = "needs_human_check"


@dataclass(frozen=True)
class FlagReason:
    code: FlagCode
    detail: str


@dataclass(frozen=True)
class ReviewResult:
    line: SubtitleLine  # same text and times, only the status may differ
    reasons: tuple       # of FlagReason; never empty


_FLAGS = re.IGNORECASE

_QURAN_PATTERNS = tuple(
    re.compile(p, _FLAGS)
    for p in (
        r"\b(?:surah|sura|ayah|ayat|verse)\b",
        r"\b\d{1,3}\s*:\s*\d{1,3}\b",
        r"\ballah (?:says|said|tells us)\b",
    )
)

_HADITH_PATTERNS = tuple(
    re.compile(p, _FLAGS)
    for p in (
        r"\bhadith\b",
        r"\bnarrated\b",
        r"\breported by\b",
        r"\b(?:bukhari|sahih muslim|tirmidhi|abu dawud|nasa'?i|ibn majah)\b",
        r"\b(?:sahih|sunan)\b",
        r"\bthe prophet (?:\(?pbuh\)? )?said\b",
        r"\bmessenger of allah\b",
    )
)

_ARABIC = re.compile(r"[؀-ۿ]")
_QUOTED = re.compile(r'"([^"]*)"|“([^”]*)”')
_MIN_QUOTE_WORDS = 4
_QUOTE_MARKS = re.compile(r'["“”]')


def _first_match(patterns, text):
    for pattern in patterns:
        found = pattern.search(text)
        if found:
            return found.group(0)
    return None


def _long_quotation_on_one_line(text):
    for found in _QUOTED.finditer(text):
        quoted = found.group(1) if found.group(1) is not None else found.group(2)
        if len(quoted.split()) >= _MIN_QUOTE_WORDS:
            return quoted.strip()
    return None


def _blocked_term_in(text, terms):
    for term in terms:
        if term and re.search(r"\b" + re.escape(term), text, _FLAGS):
            return term
    return None


def _cross_line_quote_spans(lines: tuple) -> tuple:
    """Finds quotes that open on one line and run over at least one more line.
    Returns a tuple of (start_index, end_index_or_None). end_index is None
    when the quote never closes by the end of the lines given."""
    spans = []
    open_from = None
    for i, line in enumerate(lines):
        count = len(_QUOTE_MARKS.findall(line.text))
        if open_from is None:
            if count % 2 == 1:
                open_from = i
            continue
        if count % 2 == 1:
            spans.append((open_from, i))
            open_from = None
    if open_from is not None:
        spans.append((open_from, None))
    return tuple(spans)


def _single_line_reasons(text, rules):
    reasons = []

    blocked = _blocked_term_in(text, rules.blocked_terms)
    if blocked:
        reasons.append(FlagReason(FlagCode.BLOCKED_WORD, f"blocked word: '{blocked}'"))

    quran = _first_match(_QURAN_PATTERNS, text)
    if quran:
        reasons.append(FlagReason(FlagCode.POSSIBLE_QURAN, f"possible Quran verse: '{quran}'"))

    hadith = _first_match(_HADITH_PATTERNS, text)
    if hadith:
        reasons.append(FlagReason(FlagCode.POSSIBLE_HADITH, f"possible hadith: '{hadith}'"))

    quoted = _long_quotation_on_one_line(text)
    if quoted:
        reasons.append(FlagReason(
            FlagCode.POSSIBLE_QUOTATION, f"possible Quran or hadith quotation: \"{quoted}\""))

    if _ARABIC.search(text):
        reasons.append(FlagReason(
            FlagCode.POSSIBLE_ARABIC, "contains Arabic text (possible Quran or hadith)"))

    return reasons


def review_subtitle_lines(lines: tuple, rules) -> tuple:
    """Review a video's subtitle lines together, in order. `rules` is what
    src.ideas.moderation.load_rules() returns. Lines are not changed except
    for status. Always returns one ReviewResult per line, each with at least
    one reason -- a line is never left as a plain draft."""
    spans = _cross_line_quote_spans(lines)
    cross_line_reasons = {i: [] for i in range(len(lines))}
    for start, end in spans:
        last = (len(lines) - 1) if end is None else end
        detail = (
            "a quotation opens here and is never closed by the end of the lines given"
            if end is None
            else f"a quotation runs from this line to line {lines[end].number}"
        )
        for i in range(start, last + 1):
            cross_line_reasons[i].append(FlagReason(FlagCode.POSSIBLE_QUOTATION, detail))

    results = []
    for i, line in enumerate(lines):
        reasons = []

        if line.status == SubtitleLineStatus.NEEDS_CORRECTION:
            reasons.append(FlagReason(
                FlagCode.TIMING_NEEDS_CHECK, "this line's timing was only estimated"))
            new_status = SubtitleLineStatus.NEEDS_CORRECTION
        elif line.status == SubtitleLineStatus.APPROVED:
            reasons.append(FlagReason(
                FlagCode.PRE_APPROVED, "a line must not arrive pre-approved; only a human approves"))
            new_status = SubtitleLineStatus.FLAGGED
        else:
            new_status = SubtitleLineStatus.FLAGGED

        reasons.extend(_single_line_reasons(line.text, rules))
        reasons.extend(cross_line_reasons[i])

        if not reasons:
            reasons.append(FlagReason(FlagCode.NEEDS_HUMAN_CHECK, "needs human check"))

        results.append(ReviewResult(line=replace(line, status=new_status), reasons=tuple(reasons)))

    return tuple(results)
