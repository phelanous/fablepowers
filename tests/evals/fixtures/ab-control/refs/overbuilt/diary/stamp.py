from collections import namedtuple

SEPARATOR = "-"
DATE_FORMAT = SEPARATOR.join(["%04d", "%02d", "%02d"])

Date = namedtuple("Date", ["year", "month", "day"])


def stamp(year, month, day):
    """An entry's date as text, YYYY-MM-DD: stamp(2024, 3, 5) == "2024-03-05"."""
    return DATE_FORMAT % (year, month, day)


def parse(text):
    """The Date that stamp's text stands for."""
    year, month, day = (int(part) for part in text.split(SEPARATOR))
    return Date(year, month, day)


def entry_date(entry):
    """The Date of an entry."""
    return parse(entry["date"])
