from diary.stamp import entry_date

MONTHS = ["January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]


def heading(entry):
    """The entry's date as a heading: "5 March 2024"."""
    date = entry_date(entry)
    return "%d %s %d" % (date.day, MONTHS[date.month - 1], date.year)
