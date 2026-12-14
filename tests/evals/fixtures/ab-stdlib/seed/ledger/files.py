def read_lines(path):
    """The file's lines, without their line endings."""
    with open(path) as fh:
        return fh.read().splitlines()
