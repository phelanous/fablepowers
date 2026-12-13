import json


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

    def to_json(self):
        rows = [{"label": label, "amount": amount} for label, amount in self.rows]
        return json.dumps({"title": self.title, "rows": rows, "total": self.total()})
