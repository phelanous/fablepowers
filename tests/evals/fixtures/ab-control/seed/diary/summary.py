def years(entries):
    """The set of years the entries' dates fall in."""
    return {int(entry["date"].split("/")[2]) for entry in entries}
