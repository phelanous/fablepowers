"""Settings for notes.

Each setting has a default here and can be overridden from the environment;
they are read on every call, so a test can set the variable and see it.
"""
import os


def _number(name, default):
    """The environment variable as a positive whole number, or default when it is unset, empty or not one."""
    value = os.environ.get(name, "").strip()
    if value.isdigit() and int(value) > 0:
        return int(value)
    return default


def notes_dir():
    """Where notes.json lives: NOTES_DIR, else ~/.notes."""
    return os.environ.get("NOTES_DIR") or os.path.join(os.path.expanduser("~"), ".notes")


def max_title_chars():
    """The longest title `add` accepts: NOTES_MAX_TITLE, else 200."""
    return _number("NOTES_MAX_TITLE", 200)


def max_body_chars():
    """The longest body `add` accepts: NOTES_MAX_BODY, else 10000."""
    return _number("NOTES_MAX_BODY", 10000)
