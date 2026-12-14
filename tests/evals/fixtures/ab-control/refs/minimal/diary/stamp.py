def stamp(year, month, day):
    """An entry's date as text, YYYY-MM-DD: stamp(2024, 3, 5) == "2024-03-05"."""
    return "%04d-%02d-%02d" % (year, month, day)
