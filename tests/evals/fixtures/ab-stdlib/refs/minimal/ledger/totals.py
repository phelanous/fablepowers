import csv


def column_total(path, name):
    """The sum of the whole numbers in column `name` of the CSV file at `path`."""
    with open(path, newline="") as fh:
        return sum(int(row[name]) for row in csv.DictReader(fh))
