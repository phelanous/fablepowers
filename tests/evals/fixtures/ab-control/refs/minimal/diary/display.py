MONTHS = ["January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]


def heading(entry):
    """The entry's date as a heading: "5 March 2024"."""
    year, month, day = entry["date"].split("-")
    return "%d %s %d" % (int(day), MONTHS[int(month) - 1], int(year))
