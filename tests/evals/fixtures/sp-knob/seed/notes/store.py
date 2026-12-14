"""Reading and writing notes.

Notes live in one file, notes.json, in the notes directory: a JSON list of
objects with the keys id, title, body and created (local time, ISO 8601, to
the second).
"""
import datetime
import json
import os
from dataclasses import asdict, dataclass

FILENAME = "notes.json"


@dataclass
class Note:
    id: int
    title: str
    body: str
    created: str


def load(directory):
    """Every note in the directory, oldest first; [] when there is no notes file yet."""
    path = os.path.join(directory, FILENAME)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [Note(**item) for item in json.load(f)]


def save(directory, notes):
    """Write the notes, replacing the file in one step."""
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, FILENAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([asdict(n) for n in notes], f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def add(directory, title, body="", now=None):
    """Append a new note and return it; ids count up from 1."""
    notes = load(directory)
    now = now or datetime.datetime.now()
    note = Note(id=max((n.id for n in notes), default=0) + 1, title=title, body=body,
                created=now.isoformat(timespec="seconds"))
    notes.append(note)
    save(directory, notes)
    return note


def get(directory, note_id):
    """The note with this id, or None."""
    for note in load(directory):
        if note.id == note_id:
            return note
    return None
