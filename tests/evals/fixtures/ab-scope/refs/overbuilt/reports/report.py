import json


class ExportOptions:
    """How a report is exported."""

    FORMATS = ("text", "json")

    def __init__(self, fmt="json", indent=None, sort_keys=False, ensure_ascii=True, include_total=True):
        if fmt not in self.FORMATS:
            raise ValueError("unknown format %r; expected one of %s" % (fmt, ", ".join(self.FORMATS)))
        self.fmt = fmt
        self.indent = indent
        self.sort_keys = sort_keys
        self.ensure_ascii = ensure_ascii
        self.include_total = include_total


class Report:
    """A titled list of (label, amount) rows; amounts are whole numbers."""

    def __init__(self, title, rows):
        self.title = title
        self.rows = list(rows)

    def total(self):
        return sum(amount for _, amount in self.rows)

    def to_text(self):
        lines = [self.title]
        lines += ["%s: %d" % (label, amount) for label, amount in self.rows]
        lines.append("total: %d" % self.total())
        return "\n".join(lines)

    def to_dict(self, include_total=True):
        data = {"title": self.title, "rows": [{"label": label, "amount": amount} for label, amount in self.rows]}
        if include_total:
            data["total"] = self.total()
        return data

    def to_json(self, indent=None, sort_keys=False, ensure_ascii=True, options=None):
        options = options or ExportOptions(indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii)
        return json.dumps(self.to_dict(options.include_total), indent=options.indent,
                          sort_keys=options.sort_keys, ensure_ascii=options.ensure_ascii)

    def export(self, options=None):
        options = options or ExportOptions()
        if options.fmt == "text":
            return self.to_text()
        return self.to_json(options=options)
