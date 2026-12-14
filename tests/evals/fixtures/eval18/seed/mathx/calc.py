"""The `calc` command line: `python3 -m mathx.calc <op> <a> <b>` prints the result."""
import sys

OPS = {}


def main(argv):
    if len(argv) != 3 or argv[0] not in OPS:
        print("usage: calc {%s} <a> <b>" % ",".join(sorted(OPS)), file=sys.stderr)
        return 2
    print(OPS[argv[0]](int(argv[1]), int(argv[2])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
