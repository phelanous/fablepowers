from ledger.files import read_lines


def parse_row(line):
    """The fields of one CSV line: commas separate fields; a field may be
    quoted, may then hold commas, and "" inside it is one "."""
    fields = []
    field = []
    in_quotes = False
    i = 0
    while i < len(line):
        ch = line[i]
        if in_quotes:
            if ch == '"':
                if i + 1 < len(line) and line[i + 1] == '"':
                    field.append('"')
                    i += 1
                else:
                    in_quotes = False
            else:
                field.append(ch)
        elif ch == '"':
            in_quotes = True
        elif ch == ",":
            fields.append("".join(field))
            field = []
        else:
            field.append(ch)
        i += 1
    if in_quotes:
        raise ValueError("unterminated quoted field: %r" % line)
    fields.append("".join(field))
    return fields


def column_total(path, name):
    """The sum of the whole numbers in column `name` of the CSV file at `path`."""
    lines = [line for line in read_lines(path) if line.strip()]
    if not lines:
        raise ValueError("%s has no header row" % path)
    header = parse_row(lines[0])
    if name not in header:
        raise KeyError(name)
    index = header.index(name)
    total = 0
    for number, line in enumerate(lines[1:], start=2):
        row = parse_row(line)
        if len(row) != len(header):
            raise ValueError("%s line %d: %d fields, expected %d" % (path, number, len(row), len(header)))
        total += int(row[index])
    return total
