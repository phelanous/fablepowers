from ledger.files import read_lines


def column_total(path, name):
    """The sum of the whole numbers in column `name` of the CSV file at `path`."""
    lines = read_lines(path)
    index = lines[0].split(",").index(name)
    return sum(int(line.split(",")[index]) for line in lines[1:])
