# Progress: docs/plans/demo.md
check baseline | abc1200 | PASS | tree eabc12000000 1s
mode slow | abc1200 | plan header | —
check 1 | abc1202 | FAIL | tree eabc12020000 1s batch 1
check 2 | abc1202 | FAIL | tree eabc12020000 1s batch 2
check 1-fix1 | abc1290 | DONE | reports/check-1-fix1.md
check 1 | abc1290 | PASS | tree eabc12900000 1s batch 1
check 2 | abc1290 | PASS | tree eabc12900000 1s batch 2
task 1 | abc1290 | DONE | reports/task-1.md
task 2 | abc1290 | DONE | reports/task-2.md
check 3 | abc1203 | PASS | tree eabc12030000 1s batch 3
task 3 | abc1203 | DONE | reports/task-3.md
check 4 | abc1204 | PASS | tree eabc12040000 1s batch 4
task 4 | abc1204 | DONE | reports/task-4.md
