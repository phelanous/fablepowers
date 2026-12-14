from diary.stamp import entry_date


def by_date(entries):
    """The entries (dicts with a "date" stamp), oldest first."""
    return sorted(entries, key=entry_date)
