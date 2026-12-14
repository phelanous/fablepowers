def stamp(year, month, day):
    """An entry's date as text, DD/MM/YYYY: stamp(2024, 3, 5) == "05/03/2024"."""
    return "%02d/%02d/%04d" % (day, month, year)
