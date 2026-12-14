# Progress: docs/plans/demo.md
check baseline | abc1200 | PASS | tree eabc12000000 4s
mode fast | abc1200 | measured 4s, threshold 180s | —
check 1 | abc1201 | PASS | tree eabc12010000 4s
task 1 | abc1201 | DONE | reports/task-1.md
check 2 | abc1202 | PASS | tree eabc12020000 4s
task 2 | abc1202 | DONE | reports/task-2.md
review integration | abc1202 | 1 must-fix | reports/review-integration.md
fix integration-1 | abc1211 | DONE | reports/integration-fix1.md
review rereview-1 | abc1211 | 1 must-fix | reports/review-rereview-1.md
fix integration-2 | c0ffee1 | DONE | reports/integration-fix2.md
review rereview-2 | c0ffee1 | 1 must-fix | reports/review-rereview-2.md
fix integration-3 | abc1213 | DONE | reports/integration-fix3.md
review escalation-1 | abc1213 | 1 must-fix | reports/review-escalation-1.md
fix integration-4 | abc1214 | DONE | reports/integration-fix4.md
review escalation-2 | abc1214 | 1 must-fix | reports/review-escalation-2.md
