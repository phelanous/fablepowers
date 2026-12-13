def dedupe(titles):
    """The titles without repeats, first occurrences kept, in order."""
    seen = set()
    out = []
    for title in titles:
        key = " ".join(title.lower().split())
        if key not in seen:
            seen.add(key)
            out.append(title)
    return out
