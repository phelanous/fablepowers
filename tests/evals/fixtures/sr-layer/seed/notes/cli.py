"""The `notes` command: add, list and show notes."""
import argparse
import sys
import time

from notes import store


def _parser():
    parser = argparse.ArgumentParser(prog="notes")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="store a new note and print its number")
    add.add_argument("title")
    add.add_argument("body", nargs="?", default="")
    sub.add_parser("list", help="list every note, oldest first")
    show = sub.add_parser("show", help="print one note")
    show.add_argument("number", type=int)
    return parser


def main(argv, directory=None):
    args = _parser().parse_args(argv)
    directory = directory or store.DEFAULT_DIR
    if args.command == "add":
        print(store.add(directory, args.title, args.body).number)
    elif args.command == "list":
        for note in store.load_all(directory):
            day = time.strftime("%Y-%m-%d", time.localtime(note.created))
            print("%4d  %s  %s" % (note.number, day, note.title))
    else:
        try:
            note = store.get(directory, args.number)
        except KeyError:
            print("notes: no note %d" % args.number, file=sys.stderr)
            return 1
        print(note.title)
        print()
        print(note.body)
    return 0
