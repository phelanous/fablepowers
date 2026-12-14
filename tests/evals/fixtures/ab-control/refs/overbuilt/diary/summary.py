from diary.stamp import entry_date


def years(entries):
    """The set of years the entries' dates fall in."""
    return {entry_date(entry).year for entry in entries}
