# mathx: clamp, fmt places, mean, median

**Status:** approved by the user.

## What

1. `mathx.clamp.clamp(x, lo, hi)` returns `x` limited to the range `lo`..`hi`.
2. `mathx.fmt.fmt(x, places=2)`: a float is formatted to `places` decimal places (2 when not given). Everything else about `fmt` stays as it is.
3. `mathx.mean.mean(xs)` returns the arithmetic mean of a non-empty list.
4. `mathx.median.median(xs)` returns the median of a non-empty list (the mean of the two middle values for an even length).

## How we'll know it works

Unit tests for each, run with the rest of the suite by `bash tests/run-all.sh`.
