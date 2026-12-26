"""Language tagging so the feed can drop posts that aren't in English.

Returns an ISO code ('en', 'es', ...), 'non-latin' for text mostly in another script (Arabic, CJK,
Cyrillic...), or 'und' when there isn't enough text to tell. 'und' is always kept: a short caption or
an emoji-only post isn't worth guessing about.
"""
import re
import unicodedata

from langdetect import DetectorFactory, LangDetectException, detect_langs

DetectorFactory.seed = 0  # deterministic results

# Only feeds where strangers' posts show up are filtered. Sources the owner picked (CacheCow channels,
# RSS feeds, Hacker News, ESPN) are never hidden; their short titles are also the least reliable to guess.
FILTERED_SOURCES = {"x", "instagram", "linkedin", "reddit", "bluesky"}


def detect_for(source: str, *parts: str | None) -> str:
    return detect(*parts) if source in FILTERED_SOURCES else "und"
_NOISE = re.compile(r"https?://\S+|[@#]\w+")


# Common English function words: two or more of them is a stronger signal than the statistical guess,
# which mislabels short or ALL-CAPS English as Danish, German or Swahili.
_EN_WORDS = frozenset(
    "the and to of in is it you that this for on with my your are was be have not but what all "
    "so just at as do if we they he she his her our their from will can about an or me i'm it's "
    "don't there when how out up no more one like get".split()
)
_WORD = re.compile(r"[a-z']+")


def detect(*parts: str | None) -> str:
    # NFKC turns styled Unicode letters (𝗯𝗼𝗹𝗱, 𝘪𝘵𝘢𝘭𝘪𝘤, ｆｕｌｌｗｉｄｔｈ) back into plain ones.
    text = _NOISE.sub(" ", unicodedata.normalize("NFKC", " ".join(p for p in parts if p)))
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 12:
        return "und"
    latin = sum(1 for c in letters if c < "ɐ")  # Basic Latin through Latin Extended-B
    if latin / len(letters) < 0.6:
        return "non-latin"
    words = _WORD.findall(text.lower())
    if sum(w in _EN_WORDS for w in words) >= 2:
        return "en"
    if len(letters) < 50:  # too short for a reliable guess between Latin-script languages
        return "und"
    try:
        best = detect_langs(text.lower())[0]
    except LangDetectException:
        return "und"
    return best.lang if best.prob >= 0.95 else "und"
