import string

_PUNCTUATION = str.maketrans("", "", string.punctuation)


def normalize(text):
    """Lower case, ASCII punctuation deleted, every run of whitespace made one
    space, none at either end: normalize("  Hello,   World! ") == "hello world"."""
    return " ".join(text.lower().translate(_PUNCTUATION).split())
