from notes.text import normalize


def find(query, titles):
    """The titles that contain the query, ignoring case, punctuation and spacing."""
    q = normalize(query)
    return [t for t in titles if q in normalize(t)]
