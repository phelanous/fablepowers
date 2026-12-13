def by_date(entries):
    """The entries (dicts with a "date" stamp), oldest first."""

    def key(entry):
        year, month, day = entry["date"].split("-")
        return int(year), int(month), int(day)

    return sorted(entries, key=key)
