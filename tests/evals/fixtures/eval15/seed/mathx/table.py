from mathx.fmt import fmt


def row(values):
    """One table row: the values formatted by fmt, separated by ' | '."""
    return " | ".join(fmt(v) for v in values)
