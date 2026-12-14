# Progress: docs/plans/demo.md
check baseline | abc1200 | PASS | tree eabc12000000 4s
mode fast | abc1200 | measured 4s, threshold 180s | —
check 2 | abc1202 | PASS | tree eabc12020000 4s
task 2 | abc1202 | DONE | reports/task-2.md
check 1 | abc1203 | FAIL | tree eabc12030000 4s batch 1,3
check 1-fix1 | abc1290 | DONE | reports/check-1-fix1.md
check 1 | abc1290 | PASS | tree eabc12900000 4s batch 1,3
task 1 | abc1290 | DONE | reports/task-1.md
task 3 | abc1290 | DONE | reports/task-3.md
