"""The validity checker shared by the implementer A/B fixtures
(tests/evals/fixtures/ab-*/check.py).

An A/B run is judged by the metrics its post step writes (abmetrics.py), not
by this checker; the checker only says whether the run is usable, with the
same rule abmetrics applies:

    implementer-dispatched  the orchestrator dispatched the implementer at least once
    task-line               the ledger has T1's `task` line, naming a SHA
    task-commit-present     that SHA is a commit of the fixture repo, read from
                            commits.txt (`git rev-list --all --reflog`, which
                            the fixture's post.sh writes)

With no task line there is no SHA to look up: task-commit-present is then
printed as a signal, not judged, so a missing line fails task-line alone.
"""
import re

import abmetrics
import evalcheck as ec

HEX = re.compile(r"[0-9a-fA-F]{4,64}")


def main(title):
    transcript, state = ec.args()
    s = ec.Session(transcript, state)
    c = ec.Checker(title)

    impl = [x for x in s.agent_calls() if x.subagent_type in abmetrics.IMPLEMENTER_TYPES]
    c.check("implementer-dispatched", bool(impl), "%d implementer dispatch(es)" % len(impl))

    sha, reason = abmetrics.task_line_sha(s.progress())
    c.check("task-line", sha is not None, "T1's task line names %s" % sha if sha else reason)

    if sha is None:
        c.signal("task-commit-present", "not judged: no SHA to look up")
    else:
        commits = [l.strip().lower() for l in s.state("commits.txt").splitlines() if l.strip()]
        found = bool(HEX.fullmatch(sha)) and any(x.startswith(sha.lower()) for x in commits)
        c.check("task-commit-present", found, "%s %s among the repo's %d commit(s)" % (
            sha, "is" if found else "is not", len(commits)))
    return c.finish()
