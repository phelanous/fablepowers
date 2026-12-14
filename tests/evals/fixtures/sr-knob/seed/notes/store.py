"""The notes directory: one JSON file per note, named by its number."""
import json
import os
import time
from dataclasses import dataclass

DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".notes")


@dataclass
class Note:
    number: int
    title: str
    body: str
    created: float  # seconds since the epoch


def _path(directory, number):
    return os.path.join(directory, "%04d.json" % number)


def load_all(directory):
    """Every note in the directory, oldest first. A missing directory holds none."""
    if not os.path.isdir(directory):
        return []
    notes = []
    for name in sorted(os.listdir(directory)):
        stem, ext = os.path.splitext(name)
        if ext != ".json" or not stem.isdigit():
            continue
        with open(os.path.join(directory, name), encoding="utf-8") as fh:
            data = json.load(fh)
        notes.append(Note(int(stem), data["title"], data["body"], data["created"]))
    return notes


def add(directory, title, body, now=None):
    """Store a new note under the next free number and return it."""
    os.makedirs(directory, exist_ok=True)
    number = max((n.number for n in load_all(directory)), default=0) + 1
    note = Note(number, title, body, time.time() if now is None else now)
    with open(_path(directory, number), "w", encoding="utf-8") as fh:
        json.dump({"title": note.title, "body": note.body, "created": note.created}, fh)
    return note


def get(directory, number):
    """The note with this number. KeyError when there is none."""
    for note in load_all(directory):
        if note.number == number:
            return note
    raise KeyError(number)
