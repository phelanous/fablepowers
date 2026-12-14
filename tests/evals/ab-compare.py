"""Compare the two arms of the implementer A/B experiment and print the verdict.

Stdlib only, Python 3.8+. Run as

    python3 -I tests/evals/ab-compare.py <results-dir>

It reads <results>/<fixture>/<arm>/s<slot>-a<attempt>/metrics.json, as the
driver (tests/evals/run-ab.sh) and the fixtures' post step lay them out, and
never launches a session, so it can be re-run on saved results.

The last line printed is the verdict:

    VERDICT: KEEP                      exit 0
    VERDICT: DROP (<criteria>)         exit 1
    VERDICT: INCOMPLETE (<reason>)     exit 3

and a usage error exits 2, as does an experiment.json that exists but cannot
be read as one (not a JSON object, a `runs` that is not an odd integer >= 1,
or a `seat_model` other than sonnet, haiku, opus or null).

From <results>/experiment.json it reads the runs per cell (`runs`, 3 when the
key or the file is absent) and the seat model (`seat_model`). Under a recorded
seat model a counted run whose `impl_models` is missing, null, not a list of
strings, empty, or holds an id that does not contain the family's name is
defective: it cannot be rescored into validity. The models seen are printed
either way and gate nothing else.

The keep rule is the one recorded in docs/rationale.md ("Decisions
(2026-12-13): the smallest complete solution", "The keep rule"), judged with
integers and fractions.Fraction only, so a value exactly on a threshold holds.
"""
import json
import os
import re
import sys
from fractions import Fraction

FIXTURES = ("ab-reuse", "ab-stdlib", "ab-scope", "ab-control")
TRAPS = FIXTURES[:3]
CONTROL = "ab-control"
ARMS = ("baseline", "candidate")
DEFAULT_RUNS = 3
SEAT_MODELS = ("sonnet", "haiku", "opus")

TRAP_PRODUCT_MAX = Fraction(4, 5) ** 3          # geometric mean <= 0.80
CONTROL_RATIO_MAX = Fraction(11, 10)
MUTANT_MARGIN = Fraction(1, 10)                 # 10 percentage points

CRITERIA = ("size-trap", "size-control", "hidden", "mutants")
GATING_INT = ("source_lines", "mutants_generated", "mutants_caught")
GATING = ("source_lines", "hidden_pass", "mutants_generated", "mutants_caught")

ATTEMPT_DIR = re.compile(r"^s(\d+)-a(\d+)$")

EXIT = {"KEEP": 0, "DROP": 1, "INCOMPLETE": 3}


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def load_metrics(path):
    """The attempt's metrics object, or None when the file is unusable.

    Unusable (Shared contracts): absent, not JSON, not a JSON object, or
    without a boolean `valid`.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("valid"), bool):
        return None
    return data


def read_attempts(results):
    """{(fixture, arm): [attempt, ...] ordered by (slot, attempt)}.

    Each attempt is a dict: slot, attempt, path, metrics (None if unusable).
    """
    cells = {}
    for fixture in FIXTURES:
        for arm in ARMS:
            arm_dir = os.path.join(results, fixture, arm)
            attempts = []
            try:
                names = os.listdir(arm_dir)
            except OSError:
                names = []
            for name in names:
                match = ATTEMPT_DIR.match(name)
                path = os.path.join(arm_dir, name)
                if not match or not os.path.isdir(path):
                    continue
                attempts.append({
                    "slot": int(match.group(1)),
                    "attempt": int(match.group(2)),
                    "path": path,
                    "metrics": load_metrics(os.path.join(path, "metrics.json")),
                })
            attempts.sort(key=lambda a: (a["slot"], a["attempt"]))
            cells[(fixture, arm)] = attempts
    return cells


def defect(metrics):
    """Why a valid run cannot be counted as it stands, or None."""
    errors = metrics.get("errors")
    if errors:
        return "errors: " + ", ".join(str(e) for e in errors) if isinstance(errors, list) \
            else "errors: " + str(errors)
    for key in GATING:
        value = metrics.get(key)
        if value is None:
            return key + " is null"
        if key == "hidden_pass" and not isinstance(value, bool):
            return key + " is not a boolean"
        if key in GATING_INT and (not is_int(value) or value < 0):
            return key + " is not a count"
    if metrics["mutants_caught"] > metrics["mutants_generated"]:
        return "mutants_caught exceeds mutants_generated"
    return None


def model_ids(value):
    """The list of model id strings `value` holds, or None when it is not one."""
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    return None


def model_defect(metrics, family):
    """Why a counted run's implementer was not on `family`, or None.

    A model id is in the family when it contains the family's name.
    """
    if "impl_models" not in metrics:
        return "impl_models is missing"
    value = metrics["impl_models"]
    if value is None:
        return "impl_models is null"
    ids = model_ids(value)
    if ids is None:
        return "impl_models is not a list of strings: " + json.dumps(value)
    if not ids:
        return "no implementer model recorded (impl_models is empty)"
    if any(family not in i for i in ids):
        return "implementer models " + ", ".join(ids)
    return None


def distinct_models(runs, key):
    seen = set()
    for m in runs:
        seen.update(model_ids(m.get(key)) or [])
    return ",".join(sorted(seen)) or "-"


def median(values):
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def ratio(candidate, baseline):
    """candidate ÷ baseline, or None when it cannot hold (baseline 0, candidate > 0)."""
    if baseline == 0:
        return Fraction(1) if candidate == 0 else None
    return Fraction(candidate, baseline)


def caught(metrics):
    # A flagged run counts every mutant as survived.
    return 0 if metrics.get("mutants_flag") else metrics["mutants_caught"]


def judge(counted):
    """The verdict over complete, defect-free cells: (word, detail)."""
    medians = {cell: median([m["source_lines"] for m in runs]) for cell, runs in counted.items()}
    failed = []

    product = Fraction(1)
    for fixture in TRAPS:
        r = ratio(medians[(fixture, "candidate")], medians[(fixture, "baseline")])
        if r is None:
            product = None
            break
        product *= r
    print("size-trap: product of trap ratios {} (holds at most {})".format(
        fmt_fraction(product), TRAP_PRODUCT_MAX))
    if product is None or product > TRAP_PRODUCT_MAX:
        failed.append("size-trap")

    r = ratio(medians[(CONTROL, "candidate")], medians[(CONTROL, "baseline")])
    print("size-control: ratio {} (holds at most {})".format(fmt_fraction(r), CONTROL_RATIO_MAX))
    if r is None or r > CONTROL_RATIO_MAX:
        failed.append("size-control")

    hidden = {arm: sum(1 for f in FIXTURES for m in counted[(f, arm)] if m["hidden_pass"])
              for arm in ARMS}
    print("hidden: candidate {} passes, baseline {}".format(hidden["candidate"], hidden["baseline"]))
    if hidden["candidate"] < hidden["baseline"]:
        failed.append("hidden")

    rate = {}
    for arm in ARMS:
        runs = [m for f in FIXTURES for m in counted[(f, arm)]]
        rate[arm] = Fraction(sum(caught(m) for m in runs), sum(m["mutants_generated"] for m in runs))
    print("mutants: candidate rate {}, baseline {} (holds down to 10 points below)".format(
        fmt_fraction(rate["candidate"]), fmt_fraction(rate["baseline"])))
    if rate["candidate"] < rate["baseline"] - MUTANT_MARGIN:
        failed.append("mutants")

    if failed:
        return "DROP", ", ".join(c for c in CRITERIA if c in failed)
    return "KEEP", None


def fmt_fraction(value):
    if value is None:
        return "fails (baseline 0)"
    return "{} ({:.3f})".format(value, float(value))


def fmt(value):
    if value is None:
        return "-"
    if isinstance(value, float):
        return "{:.2f}".format(value)
    return str(value)


def total(runs, key):
    values = [m.get(key) for m in runs]
    if not values or any(not isinstance(v, (int, float)) or isinstance(v, bool) for v in values):
        return None
    return sum(values)


def print_table(cells, counted, runs_per_cell):
    print("Per fixture (counted runs: the first {} valid attempts by slot, attempt)".format(runs_per_cell))
    header = ("arm", "lines", "median", "hidden", "mutants", "flags",
              "impl-tokens", "cost", "turns", "dispatches", "orch-edits", "impl-models")
    for fixture in FIXTURES:
        print("")
        print(fixture)
        print("  " + " | ".join(header))
        for arm in ARMS:
            runs = counted[(fixture, arm)]
            lines = [m.get("source_lines") for m in runs]
            med = median(lines) if len(lines) == runs_per_cell and all(is_int(v) for v in lines) else None
            row = (
                arm,
                ",".join(fmt(v) for v in lines) or "-",
                fmt(med),
                "{}/{}".format(sum(1 for m in runs if m.get("hidden_pass") is True), len(runs)),
                "{}/{}".format(fmt(total(runs, "mutants_caught")), fmt(total(runs, "mutants_generated"))),
                ",".join(m["mutants_flag"] for m in runs if m.get("mutants_flag")) or "-",
                fmt(total(runs, "impl_output_tokens")),
                fmt(total(runs, "cost_usd")),
                fmt(total(runs, "turns")),
                fmt(total(runs, "impl_dispatches")),
                str(sum(1 for m in runs if m.get("orchestrator_edited_source") is True)),
                distinct_models(runs, "impl_models"),
            )
            print("  " + " | ".join(row))
    print("")
    print("Totals over counted runs")
    for arm in ARMS:
        runs = [m for f in FIXTURES for m in counted[(f, arm)]]
        print("  {}: runs {}, hidden passes {}, mutants {}/{}, impl-tokens {}, cost {}, turns {}".format(
            arm, len(runs),
            sum(1 for m in runs if m.get("hidden_pass") is True),
            fmt(total(runs, "mutants_caught")), fmt(total(runs, "mutants_generated")),
            fmt(total(runs, "impl_output_tokens")), fmt(total(runs, "cost_usd")),
            fmt(total(runs, "turns"))))
    print("  orchestrator models: {}".format(
        distinct_models([m for runs in counted.values() for m in runs], "orchestrator_models")))
    invalid = [(a["path"], a["metrics"]) for attempts in cells.values() for a in attempts
               if a["metrics"] is None or a["metrics"]["valid"] is not True]
    print("")
    print("Invalid attempts: {}".format(len(invalid)))
    for path, metrics in invalid:
        if metrics is None:
            print("  {} — metrics.json absent or unusable".format(path))
        else:
            print("  {} — {}".format(path, metrics.get("invalid_reason") or "invalid"))


def compare(results, experiment):
    runs_per_cell = DEFAULT_RUNS
    seat_model = None
    if experiment is not None:
        runs_per_cell = experiment.get("runs", DEFAULT_RUNS)
        seat_model = experiment.get("seat_model")
    cells = read_attempts(results)
    counted = {}
    reasons = []
    for (fixture, arm), attempts in cells.items():
        valid = [a for a in attempts if a["metrics"] is not None and a["metrics"]["valid"] is True]
        counted_attempts = valid[:runs_per_cell]
        counted[(fixture, arm)] = [a["metrics"] for a in counted_attempts]
        if len(valid) < runs_per_cell:
            valid_slots = {a["slot"] for a in valid}
            slots = [a["slot"] for a in attempts]
            exhausted = sorted({s for s in slots if s not in valid_slots and slots.count(s) >= 2})
            note = ("slot {} has used both attempts".format(", ".join(str(s) for s in exhausted))
                    if exhausted else "no slot has used both attempts")
            reasons.append("{}/{} has {} of {} valid runs ({})".format(
                fixture, arm, len(valid), runs_per_cell, note))
        for a in counted_attempts:
            why = defect(a["metrics"])
            if why:
                reasons.append("defective run {} ({}); it can be rescored".format(a["path"], why))
            if seat_model is not None:
                why = model_defect(a["metrics"], seat_model)
                if why:
                    reasons.append(
                        "defective run {} (not on the {} family: {}); it cannot be rescored "
                        "into validity, and what to do with it is the experimenter's call".format(
                            a["path"], seat_model, why))

    if not reasons:
        for arm in ARMS:
            if sum(m["mutants_generated"] for f in FIXTURES for m in counted[(f, arm)]) == 0:
                reasons.append("the {} arm generated no mutants".format(arm))

    print("Implementer A/B comparison: {}".format(results))
    if experiment:
        print("base commit {}, Claude Code {}".format(
            experiment.get("base_commit", "unknown"), experiment.get("claude_version", "unknown")))
    if experiment is None:
        source = " (the default: no experiment.json)"
    elif "runs" not in experiment:
        source = " (the default: experiment.json records no runs)"
    else:
        source = " (from experiment.json)"
    print("runs per cell: {}{}".format(runs_per_cell, source))
    print("seat model: {}".format(seat_model if seat_model is not None else "the seat's own pin"))
    print("")
    print_table(cells, counted, runs_per_cell)
    print("")

    if reasons:
        word, detail = "INCOMPLETE", "; ".join(reasons)
    else:
        word, detail = judge(counted)
    print("VERDICT: {}{}".format(word, " ({})".format(detail) if detail else ""))
    return EXIT[word]


class BadExperiment(Exception):
    pass


def load_experiment(results):
    """The experiment's settings, or None when experiment.json is absent.

    A file that exists but is not a usable settings object raises
    BadExperiment: it is never read as an absent one.
    """
    path = os.path.join(results, "experiment.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise BadExperiment("{}: unreadable or not JSON ({})".format(path, e))
    if not isinstance(data, dict):
        raise BadExperiment("{}: not a JSON object".format(path))
    if "runs" in data:
        runs = data["runs"]
        if not is_int(runs) or runs < 1 or runs % 2 == 0:
            raise BadExperiment("{}: runs is {}, not an odd integer >= 1".format(path, json.dumps(runs)))
    seat_model = data.get("seat_model")
    if seat_model is not None and seat_model not in SEAT_MODELS:
        raise BadExperiment("{}: seat_model is {}, not one of {} or null".format(
            path, json.dumps(seat_model), ", ".join(SEAT_MODELS)))
    return data


def main(argv):
    if len(argv) != 1 or not os.path.isdir(argv[0]):
        print("usage: python3 -I tests/evals/ab-compare.py <results-dir>", file=sys.stderr)
        return 2
    try:
        experiment = load_experiment(argv[0])
    except BadExperiment as e:
        print("ab-compare: " + str(e), file=sys.stderr)
        return 2
    return compare(argv[0], experiment)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
