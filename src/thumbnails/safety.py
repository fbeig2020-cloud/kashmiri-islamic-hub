"""Safety review for thumbnails: every thumbnail always ends FLAGGED.

Unlike content (STORY-004), a thumbnail is a visual asset, so the checks
here differ from src/content/review.py in what they look at, but the shape
is the same: nothing here ever leaves a thumbnail unreviewed, and nothing
here ever approves one. Only a human sets NEEDS_REDESIGN.

Where each rule looks:
  - the blocklist (src/ideas/moderation_rules.json, via
    src.ideas.moderation.load_rules()) is checked against the thumbnail's
    title and theme -- imported, not copied, so STORY-001's list stays the
    single source of truth.
  - the clickbait list is thumbnail-specific and lives here.
  - the Quran/hadith citation patterns mirror the shapes used in
    src/content/review.py (STORY-004), applied to the thumbnail's own text
    (title + theme), because a thumbnail never carries any other text.
  - the structural checks look at the raw SVG markup itself, to catch
    anything that could later smuggle in a real picture (<image>, a script,
    an embedded object, or a link to the outside).
  - the irrelevance check compares the thumbnail's own text against the
    content item's title and theme it was supposedly made from.

KNOWN LIMITS (a human is still needed):
  - These are pattern and substring matches, not understanding.
  - The citation pattern (number:number) also matches clock times like 10:30.
  - The Arabic-script rule flags ANY Arabic text, because we cannot tell a
    verse from a name or a dua.
  - Nothing here can tell a drawn face from a decorative shape; the
    structural checks only catch raster images, scripts, embedded objects
    and outside links, not a geometric pattern an AI drew to look like a
    face.
"""

import re
from dataclasses import dataclass
from enum import Enum

from src.ideas.moderation import load_rules

_SVG_NAMESPACE = "http://www.w3.org/2000/svg"


class FlagCode(str, Enum):
    INAPPROPRIATE = "inappropriate"
    CLICKBAIT = "clickbait"
    BLOCKED_WORD = "blocked_word"
    POSSIBLE_QURAN = "possible_quran"
    POSSIBLE_HADITH = "possible_hadith"
    POSSIBLE_ARABIC_TEXT = "possible_arabic_text"
    POSSIBLE_IRRELEVANT = "possible_irrelevant"
    PRE_PUBLISH_REVIEW = "pre_publish_review"


@dataclass(frozen=True)
class FlagReason:
    code: FlagCode
    detail: str


@dataclass(frozen=True)
class SafetyReviewResult:
    reasons: tuple  # of FlagReason; never empty


_FLAGS = re.IGNORECASE

# "banned" removed: a real lesson title like "What is banned in Ramadan"
# should not be treated as clickbait.
_CLICKBAIT_PHRASES = (
    "shocking",
    "you won't believe",
    "you wont believe",
    "won't believe",
    "wont believe",
    "must watch",
    "must see",
    "gone wrong",
    "number 7 will",
    "this will shock you",
    "secret nobody tells you",
    "doctors hate",
    "exposed",
)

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
        r"\b(?:bukhari|sahih muslim|tirmidhi|abu dawud|nasa'?i|ibn majah)\b",
        r"\b(?:sahih|sunan)\b",
        r"\bthe prophet (?:\(?pbuh\)? )?said\b",
        r"\bmessenger of allah\b",
    )
)

_ARABIC = re.compile(r"[؀-ۿ]")

# Structural SVG checks: anything that could carry a raster image, run code,
# embed a foreign object, or point outside the file.
_FORBIDDEN_TAGS = re.compile(r"<\s*(image|script|foreignObject)\b", re.IGNORECASE)
_HREF_ATTR = re.compile(r"\b(?:href|xlink:href)\s*=", re.IGNORECASE)
_SRC_ATTR = re.compile(r"\bsrc\s*=", re.IGNORECASE)
_URL_FUNC = re.compile(r"url\s*\(", re.IGNORECASE)

_WORD = re.compile(r"[a-zA-Z]{3,}")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "your", "you",
    "are", "was", "were", "has", "have", "had", "not", "but", "its",
})


def _thumbnail_text(title, theme):
    return f"{title} {theme}"


def _first_match(patterns, text):
    for pattern in patterns:
        found = pattern.search(text)
        if found:
            return found.group(0)
    return None


def _clickbait_phrase_in(text):
    lowered = text.lower()
    for phrase in _CLICKBAIT_PHRASES:
        if phrase in lowered:
            return phrase
    return None


def _blocked_term_in(text, terms):
    # Same rule as src/ideas/moderation.py: a term matches at the START of a
    # word, so "kill" catches "killing" but not "skill".
    for term in terms:
        if term and re.search(r"\b" + re.escape(term), text, _FLAGS):
            return term
    return None


def _has_forbidden_structure(svg_text):
    if _FORBIDDEN_TAGS.search(svg_text):
        return True
    if _HREF_ATTR.search(svg_text):
        return True
    if _SRC_ATTR.search(svg_text):
        return True
    # The xmlns namespace declaration is a required, harmless part of every
    # SVG; strip it before checking for url(...), which is otherwise how an
    # external image is referenced from CSS-style attributes.
    without_namespace = svg_text.replace(_SVG_NAMESPACE, "")
    if _URL_FUNC.search(without_namespace):
        return True
    return False


def _significant_words(text):
    return {w.lower() for w in _WORD.findall(text) if w.lower() not in _STOPWORDS}


def _is_irrelevant(thumbnail_text, content_title, content_theme):
    thumbnail_words = _significant_words(thumbnail_text)
    source_words = _significant_words(f"{content_title} {content_theme}")
    if not source_words:
        return False
    return thumbnail_words.isdisjoint(source_words)


def review_thumbnail_safety(title, theme, svg_text, content_title=None, content_theme=None, rules=None):
    """Review one thumbnail. Always returns a SafetyReviewResult with at
    least one reason -- a thumbnail is never left as a plain draft.

    title/theme are the thumbnail's own text. content_title/content_theme
    are the content item it was made from, used only for the irrelevance
    check; when omitted, the thumbnail's own title/theme are used (so the
    check never raises for a caller that has no separate content record).
    """
    rules = rules if rules is not None else load_rules()
    content_title = content_title if content_title is not None else title
    content_theme = content_theme if content_theme is not None else theme

    reasons = []
    text = _thumbnail_text(title, theme)

    if _has_forbidden_structure(svg_text):
        reasons.append(FlagReason(
            FlagCode.INAPPROPRIATE,
            "SVG contains a raster image, script, embedded object or outside link"))

    clickbait = _clickbait_phrase_in(text)
    if clickbait:
        reasons.append(FlagReason(FlagCode.CLICKBAIT, f"clickbait phrase: '{clickbait}'"))

    blocked = _blocked_term_in(text, rules.blocked_terms)
    if blocked:
        reasons.append(FlagReason(FlagCode.BLOCKED_WORD, f"blocked word: '{blocked}'"))

    quran = _first_match(_QURAN_PATTERNS, text)
    if quran:
        reasons.append(FlagReason(FlagCode.POSSIBLE_QURAN, f"possible Quran citation: '{quran}'"))

    hadith = _first_match(_HADITH_PATTERNS, text)
    if hadith:
        reasons.append(FlagReason(FlagCode.POSSIBLE_HADITH, f"possible hadith reference: '{hadith}'"))

    if _ARABIC.search(text):
        reasons.append(FlagReason(
            FlagCode.POSSIBLE_ARABIC_TEXT,
            "contains Arabic script; may be a Quran verse, a human must check"))

    if _is_irrelevant(text, content_title, content_theme):
        reasons.append(FlagReason(
            FlagCode.POSSIBLE_IRRELEVANT,
            "thumbnail text shares no words with the content title or theme"))

    if not reasons:
        reasons.append(FlagReason(
            FlagCode.PRE_PUBLISH_REVIEW, "needs human review before publishing"))

    return SafetyReviewResult(reasons=tuple(reasons))
