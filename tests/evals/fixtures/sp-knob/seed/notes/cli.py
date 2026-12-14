"""The notes command line: notes add | list | show."""
import argparse
import sys

from notes import config, store


def build_parser():
    parser = argparse.ArgumentParser(prog="notes", description="Keep short notes.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="add a note")
    add.add_argument("title")
    add.add_argument("body", nargs="?", default="")
    sub.add_parser("list", help="list the notes, oldest first")
    show = sub.add_parser("show", help="print one note")
    show.add_argument("id", type=int)
    return parser


def main(argv=None, directory=None, out=None):
    """Run one command; returns the exit status. directory and out are for tests."""
    args = build_parser().parse_args(argv)
    directory = directory or config.notes_dir()
    out = out or sys.stdout
    if args.command == "add":
        if len(args.title) > config.max_title_chars():
            print("notes: title longer than %d characters" % config.max_title_chars(), file=sys.stderr)
            return 2
        if len(args.body) > config.max_body_chars():
            print("notes: body longer than %d characters" % config.max_body_chars(), file=sys.stderr)
            return 2
        note = store.add(directory, args.title, args.body)
        print("added %d" % note.id, file=out)
    elif args.command == "list":
        for note in store.load(directory):
            print("%3d  %s  %s" % (note.id, note.created[:10], note.title), file=out)
    elif args.command == "show":
        note = store.get(directory, args.id)
        if note is None:
            print("notes: no note %d" % args.id, file=sys.stderr)
            return 1
        print(note.title, file=out)
        print(note.created, file=out)
        if note.body:
            print(file=out)
            print(note.body, file=out)
    return 0
