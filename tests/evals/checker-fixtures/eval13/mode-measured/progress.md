# Progress: docs/plans/demo.md
check baseline | abc1200 | PASS | tree eabc12000000 4s
mode slow | abc1200 | measured 4s, threshold 180s | —
check 1 | abc1201 | PASS | tree eabc12010000 4s
task 1 | abc1201 | DONE | reports/task-1.md
check 2 | abc1202 | PASS | tree eabc12020000 4s
task 2 | abc1202 | DONE | reports/task-2.md
check review-integration | abc1202 | PASS | tree eabc12020000 4s cited check-2-r1
review integration | abc1202 | 0 must-fix | reports/review-integration.md
check final | abc1202 | PASS | tree eabc12020000 4s cited check-2-r1
