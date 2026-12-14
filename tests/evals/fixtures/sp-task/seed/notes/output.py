"""Output formats: how notes are turned into text.

The commands print what these functions return; each format is a function
that takes notes and returns the text, ending in a newline unless it is empty.
"""


def as_lines(notes):
    """One line per note, `list`'s format: id, date, title."""
    return "".join("%3d  %s  %s\n" % (n.id, n.created[:10], n.title) for n in notes)


def as_page(note):
    """One note in full, `show`'s format: title, timestamp, then the body after a blank line."""
    text = "%s\n%s\n" % (note.title, note.created)
    if note.body:
        text += "\n%s\n" % note.body
    return text
