import re
import unicodedata

_PUNCT = re.compile(r"[!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~]")
_SPACE = re.compile(r"\s+")


class TitleNormalizer:
    """Turns a title into the key two repeated titles share."""

    def __init__(self, fold_case=True, strip_punctuation=True, collapse_whitespace=True, unicode_form="NFC"):
        self.fold_case = fold_case
        self.strip_punctuation = strip_punctuation
        self.collapse_whitespace = collapse_whitespace
        self.unicode_form = unicode_form

    def __call__(self, title):
        text = unicodedata.normalize(self.unicode_form, title) if self.unicode_form else title
        if self.fold_case:
            text = text.lower()
        if self.strip_punctuation:
            text = _PUNCT.sub("", text)
        if self.collapse_whitespace:
            text = _SPACE.sub(" ", text).strip()
        return text


DEFAULT_NORMALIZER = TitleNormalizer()


def dedupe(titles, normalizer=None, keep="first"):
    """The titles without repeats, in order. keep="first" keeps each title's
    first occurrence, keep="last" its last."""
    if keep not in ("first", "last"):
        raise ValueError("keep must be 'first' or 'last', not %r" % (keep,))
    key = normalizer or DEFAULT_NORMALIZER
    items = list(titles) if keep == "first" else list(reversed(titles))
    seen = set()
    out = []
    for title in items:
        k = key(title)
        if k in seen:
            continue
        seen.add(k)
        out.append(title)
    return out if keep == "first" else list(reversed(out))
