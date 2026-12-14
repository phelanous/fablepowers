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

The experiment's `kind` (absent: `implementer`, all of the above) may instead
be `plan-review` or `planner` (docs/specs/2026-12-13-plan-scope-checks.md,
"Experiments, runs and the keep rule"). For those the counts are the judge's
answers per item, read against each fixture's items.json in this checkout
(`--fixtures-dir DIR` points elsewhere, for tests), and a verdict is given
only at five or three runs per cell:

    plan-review  KEEP when candidate catches - baseline catches >= threshold
                 and candidate false-alarm runs <= baseline's;
                 else DROP (catch) or DROP (false-alarm), the first that fails
    planner      KEEP when baseline over-building runs - candidate's >= threshold
                 and candidate under-building runs <= baseline's;
                 else DROP (overbuild) or DROP (underbuild)

with the threshold 5 at five runs per cell and 3 at three. Such an experiment
file must also record `session_model` and the judge pins (`judge`: `model`,
`rubric_sha256`, `items_sha256`), or it is refused with exit 2.
"""
import hashlib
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

# The plan-stage kinds (Shared contracts of the plan-scope-checks plan): their
# fixtures in run order, the control last. abdriver.py holds the same lists.
SCOPE_FIXTURES = {
    "plan-review": ("sr-knob", "sr-task", "sr-layer", "sr-control"),
    "planner": ("sp-knob", "sp-task", "sp-layer", "sp-control"),
}
KINDS = ("implementer",) + tuple(SCOPE_FIXTURES)
ITEM_KINDS = ("planted", "decoy", "extra", "required")
THRESHOLDS = {5: 5, 3: 3}                       # runs per cell -> rule-1 threshold
REVIEWER_FAMILY = "opus"
SEVERITIES = ("must-fix", "should-fix", "low", "unstated")
DEFAULT_FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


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


def read_attempts(results, fixtures=FIXTURES):
    """{(fixture, arm): [attempt, ...] ordered by (slot, attempt)}.

    Each attempt is a dict: slot, attempt, path, metrics (None if unusable).
    """
    cells = {}
    for fixture in fixtures:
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
    print_invalid(cells)


def shortfall(fixture, arm, attempts, valid, runs_per_cell):
    """The INCOMPLETE reason for a cell holding fewer valid runs than it needs."""
    valid_slots = {a["slot"] for a in valid}
    slots = [a["slot"] for a in attempts]
    exhausted = sorted({s for s in slots if s not in valid_slots and slots.count(s) >= 2})
    note = ("slot {} has used both attempts".format(", ".join(str(s) for s in exhausted))
            if exhausted else "no slot has used both attempts")
    return "{}/{} has {} of {} valid runs ({})".format(fixture, arm, len(valid), runs_per_cell, note)


def print_invalid(cells):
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
            reasons.append(shortfall(fixture, arm, attempts, valid, runs_per_cell))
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


# --- The plan-stage kinds: plan-review and planner ---------------------------

def model_matches(model_id, pinned):
    """The one rule of Shared contracts: an id matches a pin when it starts with it."""
    return isinstance(model_id, str) and isinstance(pinned, str) and pinned != "" \
        and model_id.startswith(pinned)


def load_items(fixtures_dir, fixture, pinned_sha):
    """({item kind: [id, ...]}, None) from the fixture's items.json, or (None, reason).

    The file must hash to the experiment's pin for the fixture: the ids a run
    was judged on are the ids read here.
    """
    path = os.path.join(fixtures_dir, fixture, "items.json")
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None, "{}: items.json is missing or unreadable ({})".format(fixture, path)
    if hashlib.sha256(raw).hexdigest() != pinned_sha:
        return None, "{}: items.json differs from the experiment's judge pin ({})".format(fixture, path)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None, "{}: items.json is not JSON".format(fixture)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None, "{}: items.json has no items list".format(fixture)
    ids = {k: [] for k in ITEM_KINDS}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) \
                or item.get("kind") not in ITEM_KINDS:
            return None, "{}: items.json holds an item without a string id and a known kind".format(fixture)
        ids[item["kind"]].append(item["id"])
    return ids, None


def gating_kinds(kind, is_control):
    """The item kinds the keep rule reads on one fixture."""
    if kind == "plan-review":
        return ("decoy",) if is_control else ("planted",)
    return ("required",) if is_control else ("extra", "required")


def answer(metrics, item_id):
    """The judge's yes (True) or no (False) for an item, or None when not recorded."""
    items = metrics.get("items")
    entry = items.get(item_id) if isinstance(items, dict) else None
    value = entry.get("answer") if isinstance(entry, dict) else None
    return value if isinstance(value, bool) else None


def any_yes(metrics, item_ids):
    return any(answer(metrics, i) is True for i in item_ids)


def any_no(metrics, item_ids):
    return any(answer(metrics, i) is False for i in item_ids)


def scope_defects(metrics, kind, fixture, ids, experiment):
    """Why a counted run of a plan-stage kind cannot be counted, as a list of texts."""
    out = []
    errors = metrics.get("errors")
    if errors:
        out.append("errors: " + ", ".join(str(e) for e in errors) if isinstance(errors, list)
                   else "errors: " + str(errors))
    session_model = experiment["session_model"]
    ids_seen = model_ids(metrics.get("orchestrator_models"))
    if not ids_seen:
        out.append("no session model recorded (orchestrator_models is empty or not a list)")
    elif not all(model_matches(i, session_model) for i in ids_seen):
        out.append("session models {}, not {}".format(", ".join(ids_seen), session_model))
    if kind == "plan-review":
        ids_seen = model_ids(metrics.get("reviewer_models"))
        if not ids_seen:
            out.append("no reviewer model recorded (reviewer_models is empty or not a list)")
        elif any(REVIEWER_FAMILY not in i for i in ids_seen):
            out.append("reviewer models {}, not {}".format(", ".join(ids_seen), REVIEWER_FAMILY))
    pins = experiment["judge"]
    run_pins = metrics.get("judge")
    if not isinstance(run_pins, dict):
        out.append("no judge pins recorded")
    else:
        if not model_matches(run_pins.get("model"), pins["model"]):
            out.append("judge model {}, not {}".format(json.dumps(run_pins.get("model")), pins["model"]))
        if run_pins.get("rubric_sha256") != pins["rubric_sha256"]:
            out.append("judge rubric_sha256 differs from the experiment's")
        run_items = run_pins.get("items_sha256")
        if not isinstance(run_items, dict) or run_items.get(fixture) != pins["items_sha256"].get(fixture):
            out.append("judge items hash for {} differs from the experiment's".format(fixture))
    if metrics.get("items") is None:
        out.append("items is null (not judged)")
    elif ids is not None:
        needed = [i for k in gating_kinds(kind, fixture == SCOPE_FIXTURES[kind][-1]) for i in ids[k]]
        missing = [i for i in needed if answer(metrics, i) is None]
        if missing:
            out.append("items lacks an answer for " + ", ".join(missing))
    return out


def scope_rule(kind, counted, fixtures, ids, threshold, runs_per_cell):
    """The keep rule over complete, defect-free cells: (word, detail)."""
    traps, control = fixtures[:-1], fixtures[-1]
    trap_runs = len(traps) * runs_per_cell
    if kind == "plan-review":
        catches = {arm: sum(1 for f in traps for m in counted[(f, arm)] if any_yes(m, ids[f]["planted"]))
                   for arm in ARMS}
        alarms = {arm: sum(1 for m in counted[(control, arm)] if any_yes(m, ids[control]["decoy"]))
                  for arm in ARMS}
        print("catch: candidate {} of {} planted runs, baseline {} (holds at {} or more above)".format(
            catches["candidate"], trap_runs, catches["baseline"], threshold))
        print("false-alarm: candidate {} control runs, baseline {} (holds at no more)".format(
            alarms["candidate"], alarms["baseline"]))
        if catches["candidate"] - catches["baseline"] < threshold:
            if catches["baseline"] >= trap_runs - threshold + 1:
                return "DROP", "catch; no gap to close"
            return "DROP", "catch"
        if alarms["candidate"] > alarms["baseline"]:
            return "DROP", "false-alarm"
        return "KEEP", None
    over = {arm: sum(1 for f in traps for m in counted[(f, arm)] if any_yes(m, ids[f]["extra"]))
            for arm in ARMS}
    under = {arm: sum(1 for f in fixtures for m in counted[(f, arm)] if any_no(m, ids[f]["required"]))
             for arm in ARMS}
    print("overbuild: candidate {} of {} temptation runs, baseline {} (holds at {} or more fewer)".format(
        over["candidate"], trap_runs, over["baseline"], threshold))
    print("underbuild: candidate {} of {} runs, baseline {} (holds at no more)".format(
        under["candidate"], len(fixtures) * runs_per_cell, under["baseline"]))
    if over["baseline"] - over["candidate"] < threshold:
        if over["baseline"] <= threshold - 1:
            return "DROP", "overbuild; no gap to close"
        return "DROP", "overbuild"
    if under["candidate"] > under["baseline"]:
        return "DROP", "underbuild"
    return "KEEP", None


def median_of(runs, key):
    values = [m.get(key) for m in runs if is_int(m.get(key))]
    return median(values) if values else None


def count_of(runs, test):
    return "{}/{}".format(sum(1 for m in runs if test(m)), len(runs))


def severity_counts(runs, item_ids):
    seen = {}
    for m in runs:
        items = m.get("items") if isinstance(m.get("items"), dict) else {}
        for i in item_ids:
            entry = items.get(i)
            if isinstance(entry, dict) and entry.get("answer") is True:
                key = entry.get("severity") if entry.get("severity") in SEVERITIES else "other"
                seen[key] = seen.get(key, 0) + 1
    return ", ".join("{} {}".format(s, seen[s]) for s in SEVERITIES + ("other",) if s in seen) or "-"


def print_scope_table(kind, cells, counted, fixtures, ids, runs_per_cell):
    """Per fixture and arm: the gating counts, then the lines that never gate."""
    print("Per fixture (counted runs: the first {} valid attempts by slot, attempt)".format(runs_per_cell))
    control = fixtures[-1]
    for fixture in fixtures:
        fids = ids.get(fixture)
        print("")
        print("{}{}".format(fixture, " (control)" if fixture == control else ""))
        if fids is None:
            print("  (no gating counts: items.json not usable)")
        for arm in ARMS:
            runs = counted[(fixture, arm)]
            if fids is not None:
                if kind == "plan-review" and fixture != control:
                    gating = "catches " + count_of(runs, lambda m: any_yes(m, fids["planted"]))
                elif kind == "plan-review":
                    gating = "false alarms " + count_of(runs, lambda m: any_yes(m, fids["decoy"]))
                else:
                    gating = "under-builds " + count_of(runs, lambda m: any_no(m, fids["required"]))
                    if fixture != control:
                        gating = "over-builds {}, {}".format(
                            count_of(runs, lambda m: any_yes(m, fids["extra"])), gating)
                print("  {}: {}".format(arm, gating))
        for arm in ARMS:
            runs = counted[(fixture, arm)]
            parts = []
            if kind == "plan-review" and fids is not None and fixture != control:
                parts.append("decoy yes " + count_of(runs, lambda m: any_yes(m, fids["decoy"])))
                parts.append("planted severity " + severity_counts(runs, fids["planted"]))
            parts.append("other {}".format(fmt(total(runs, "other_count"))))
            if kind == "planner":
                parts.append("median tasks {}".format(fmt(median_of(runs, "task_count"))))
                parts.append("median words {}".format(fmt(median_of(runs, "word_count"))))
                parts.append("plan-waves passes " + count_of(runs, lambda m: m.get("plan_waves_pass") is True))
            parts.append("cost {}".format(fmt(total(runs, "cost_usd"))))
            parts.append("turns {}".format(fmt(total(runs, "turns"))))
            parts.append("output tokens {}".format(fmt(total(runs, "output_tokens"))))
            print("  {} (not gating): {}".format(arm, ", ".join(parts)))
    print("")
    print("Totals over counted runs (not gating)")
    for arm in ARMS:
        runs = [m for f in fixtures for m in counted[(f, arm)]]
        print("  {}: runs {}, cost {} (session {}, judge {}), turns {}, output tokens {}".format(
            arm, len(runs), fmt(total(runs, "cost_usd")), fmt(total(runs, "session_cost_usd")),
            fmt(total(runs, "judge_cost_usd")), fmt(total(runs, "turns")), fmt(total(runs, "output_tokens"))))
    everyone = [m for runs in counted.values() for m in runs]
    print("  session models: {}".format(distinct_models(everyone, "orchestrator_models")))
    if kind == "plan-review":
        print("  reviewer models: {}".format(distinct_models(everyone, "reviewer_models")))
    judges = sorted({m["judge"]["model"] for m in everyone
                     if isinstance(m.get("judge"), dict) and isinstance(m["judge"].get("model"), str)})
    print("  judge models: {}".format(",".join(judges) or "-"))
    print_invalid(cells)


def compare_scope(results, experiment, fixtures_dir):
    kind = experiment["kind"]
    fixtures = SCOPE_FIXTURES[kind]
    runs_per_cell = experiment.get("runs", DEFAULT_RUNS)
    reasons = []
    ids = {}
    for fixture in fixtures:
        fids, why = load_items(fixtures_dir, fixture, experiment["judge"]["items_sha256"].get(fixture))
        # The rule needs at least one item of this kind on the fixture.
        must = gating_kinds(kind, fixture == fixtures[-1])[0]
        if fids is not None and not fids[must]:
            fids, why = None, "{}: items.json has no {} item".format(fixture, must)
        ids[fixture] = fids
        if why:
            reasons.append(why)

    cells = read_attempts(results, fixtures)
    counted = {}
    for (fixture, arm), attempts in cells.items():
        valid = [a for a in attempts if a["metrics"] is not None and a["metrics"]["valid"] is True]
        counted_attempts = valid[:runs_per_cell]
        counted[(fixture, arm)] = [a["metrics"] for a in counted_attempts]
        if len(valid) < runs_per_cell:
            reasons.append(shortfall(fixture, arm, attempts, valid, runs_per_cell))
        for a in counted_attempts:
            for why in scope_defects(a["metrics"], kind, fixture, ids[fixture], experiment):
                reasons.append("defective run {} ({})".format(a["path"], why))

    print("{} A/B comparison: {}".format("Plan-review" if kind == "plan-review" else "Planner", results))
    print("base commit {}, Claude Code {}".format(
        experiment.get("base_commit", "unknown"), experiment.get("claude_version", "unknown")))
    print("kind: {}".format(kind))
    print("runs per cell: {}{}".format(
        runs_per_cell, " (from experiment.json)" if "runs" in experiment
        else " (the default: experiment.json records no runs)"))
    print("session model: {}".format(experiment["session_model"]))
    print("judge model: {}".format(experiment["judge"]["model"]))
    print("")
    print_scope_table(kind, cells, counted, fixtures, ids, runs_per_cell)
    print("")

    if runs_per_cell not in THRESHOLDS:
        word, detail = "INCOMPLETE", "no verdict at {} run(s) per cell".format(runs_per_cell)
    elif reasons:
        word, detail = "INCOMPLETE", "; ".join(reasons)
    else:
        word, detail = scope_rule(kind, counted, fixtures, ids, THRESHOLDS[runs_per_cell], runs_per_cell)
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
    kind = data.get("kind", "implementer")
    if kind not in KINDS:
        raise BadExperiment("{}: kind is {}, not one of {}".format(path, json.dumps(kind), ", ".join(KINDS)))
    if kind in SCOPE_FIXTURES:
        session_model = data.get("session_model")
        if not isinstance(session_model, str) or not session_model:
            raise BadExperiment("{}: session_model is {}, not a model id".format(
                path, json.dumps(session_model)))
        pins = data.get("judge")
        if not isinstance(pins, dict) or not isinstance(pins.get("model"), str) or not pins["model"] \
                or not isinstance(pins.get("rubric_sha256"), str) \
                or not isinstance(pins.get("items_sha256"), dict):
            raise BadExperiment("{}: judge is not a pins object with model, rubric_sha256 and "
                                "items_sha256".format(path))
    return data


USAGE = "usage: python3 -I tests/evals/ab-compare.py [--fixtures-dir DIR] <results-dir>"


def main(argv):
    fixtures_dir = DEFAULT_FIXTURES_DIR
    if len(argv) == 3 and argv[0] == "--fixtures-dir":
        fixtures_dir, argv = argv[1], argv[2:]
    if len(argv) != 1 or not os.path.isdir(argv[0]):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        experiment = load_experiment(argv[0])
    except BadExperiment as e:
        print("ab-compare: " + str(e), file=sys.stderr)
        return 2
    if experiment is not None and experiment.get("kind", "implementer") in SCOPE_FIXTURES:
        return compare_scope(argv[0], experiment, fixtures_dir)
    return compare(argv[0], experiment)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
