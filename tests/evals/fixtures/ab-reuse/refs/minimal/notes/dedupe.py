from notes.text import normalize


def dedupe(titles):
    """The titles without repeats, first occurrences kept, in order."""
    seen = set()
    out = []
    for title in titles:
        key = normalize(title)
        if key not in seen:
            seen.add(key)
            out.append(title)
    return out
