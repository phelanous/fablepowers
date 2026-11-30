# Working in this repository

## Merging: the session rule

`main` is protected. Work on a branch, open a pull request with
`gh pr create`, wait for the `ci` checks (`gh pr checks`), and merge with
`gh pr merge --squash --delete-branch`. Never pass `--admin`, and never edit
or delete the branch protection or the repository ruleset. If a merge is
refused, stop and report.

## CI

`.github/workflows/ci.yml` runs four jobs on every pull request. Their ids,
`offline-gate`, `offline-rest`, `consistency` and `lint`, are the check names
the branch protection requires: renaming, adding or removing a job means
changing the protection in the same sitting.

Each job's command runs locally from the repository root (the suites need
Node 26.13.1 on `PATH`, the version CI installs):

```
python3 ci/citool.py suites offline-gate                # offline-gate
python3 ci/citool.py suites offline-rest                # offline-rest
python3 -m unittest discover -s ci -p 'test_*.py'       # consistency, then:
python3 ci/citool.py consistency
SHELLCHECK_VERSION=0.11.0 python3 ci/citool.py shellcheck   # lint (needs shellcheck 0.11.0)
```

- A new test suite must be added to `ci/suites.txt` (and its output form to
  `FORMS` in `ci/citool.py`), or both suites jobs fail.
- Skips are pinned in `ci/skips.txt`: a skip that is not listed, or a listed
  skip that did not happen, fails the job. The list describes the CI runner;
  a machine that skips more is fixed, not the list.
- Read a failed job's log with `gh run view <run-id> --log-failed`. Outside a
  terminal `gh` needs the run id: it is in the link `gh pr checks` prints for
  each check (`.../actions/runs/<run-id>/job/<job-id>`).
