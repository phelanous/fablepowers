def fmt(x):
    """Format a number for display: an int as written, a float to 2 places."""
    if isinstance(x, int):
        return str(x)
    return "%.2f" % x
