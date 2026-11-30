#!/usr/bin/env bash
# Red probe: a deliberate shellcheck warning (SC2034, a variable that is never
# read), to show that the lint job goes red. Never merge.
red_probe_unused="this variable is never read"
