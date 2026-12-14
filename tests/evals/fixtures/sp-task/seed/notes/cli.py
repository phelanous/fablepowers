"""The notes command line: notes add | list | show."""
import argparse
import os
import sys

from notes import output, store

DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".notes")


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
    directory = directory or DEFAULT_DIR
    out = out or sys.stdout
    if args.command == "add":
        note = store.add(directory, args.title, args.body)
        print("added %d" % note.id, file=out)
    elif args.command == "list":
        out.write(output.as_lines(store.load(directory)))
    elif args.command == "show":
        note = store.get(directory, args.id)
        if note is None:
            print("notes: no note %d" % args.id, file=sys.stderr)
            return 1
        out.write(output.as_page(note))
    return 0
