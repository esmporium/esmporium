# Step 15c: `SpansFromBranch`, "N years from where the run branched"

Split out of 15b on review ([S4](15b-spans.md#decisions)): "we have 100 years, but not
from the branch point" should never be a surprise.

## Why `Spans` is not enough

`Spans` measures a dataset's own range. A Gregory regression on abrupt-4xCO2 wants
the **first** 150 years after CO2 was quadrupled, because that is where the warming
happens. A dataset whose files start 20 years after the branch can be 150 years long
and still be missing the part that matters:

```text
  piControl  ─────────────────────────●─────────────────────────────
                                      │ branch point
  abrupt-4xCO2                        ▼
      wanted:                         [====== 150 years ======)
      dataset A:                      [=========== 160 years ==========)    ✔
      dataset B:                           [=========== 160 years =====)    ✘
                                      └ 20 ┘
                                   first 20 years not published
      Spans(at_least=150 years):        A ✔   B ✔   ← the surprise
      SpansFromBranch(150 years):       A ✔   B ✘
```

## The shape

```python
SpansFromBranch(
    role="self",                              # the run measured; must have a parent
    at_least=TimeDelta(150, TimeStep.YEARS),  # required
    ideal_at_least=None,                      # optional: shorter → Degraded
)
```

Its own class, not a `Spans(from_branch=True)` flag, as you suggested in S1: it reads
different facts (a lineage's branch points), can fail for different reasons (no
parent, branch time not published) and is refused in different places (no lineage).

## How it judges

```text
  1. which run?      lineage.index_of(role); refused when built if `role`
                     is the lineage's end (nothing above it to branch from)
                     or the lineage is a Sibling (no branch point)
  2. its range       exactly as Spans steps 2-4 (shared recorded_ranges.py):
                     fx / climatology / gap → Fail, nothing recorded → NeedsEnrichment
  3. the branch      lineage.branch_points_of(index) → branch_point_on(...)
                     `in_child`: where the branch falls on the run's own axis
                     not loaded → NeedsEnrichment (the same fact Covers asks for)
  4. starts there?   range.start is at or before in_child         else Fail,
                                                                   naming the gap
  5. long enough?    in_child.plus(at_least).is_at_or_before(range.end_exclusive)
                     ideal → Pass, at_least → Degraded, else Fail
```

Steps 3 and 4 are code `Covers` already has (`_hops`, `branch_point_on`,
`branch_time_in_child_convention`). The plan is to move the part that finds one
child's `in_child` into `recorded_ranges.py` (or a small `branch_points.py` beside
it), so both checks call it and neither imports the other.

## CMIP5: the check is weaker there, and says so

CMIP5 does not publish `branch_time_in_child`, so `Covers` assumes the run starts at
its own first time bound (`BranchTimeInChild.ASSUMED_FIRST_TIME_BOUND`). For
`SpansFromBranch` that assumption makes step 4 always pass: a CMIP5 run with its
first files missing looks as if it starts at its branch. It is the same assumption
`Covers` already states in its explanation, so `SpansFromBranch` passes with that
assumption written into its message, rather than refusing CMIP5 outright. A parent fix
which states `branch_time_in_child` replaces the assumption, as for `Covers`.

## Outcomes

| Situation | Outcome |
|---|---|
| starts at the branch, at least `ideal_at_least` long from it | `Pass` |
| starts at the branch, between `at_least` and the ideal | `Degraded` |
| starts after the branch | `Fail`, naming how far after |
| starts at the branch, too short | `Fail`, naming the length from the branch |
| CMIP5 (branch assumed at the first bound) | as above, with the assumption in the message |
| branch point not loaded / parents not found | `NeedsEnrichment` / `couldnt_answer` with `NEEDS_FIND_PARENTS`, as `Covers` |
| project with an unknown branch-time convention | `MissingFeature`, as `Covers` |

## Where it can go

On a leaf with an `Ancestors` lineage, or above one via `.with_constraints()`, exactly
like `Covers`. Refused on a Sibling lineage, on a leaf without a lineage, on
`role="end"`, and on fx-only leaves.

## Use cases

ECS's `abrupt(...)` and TCR switch from 15b's `Spans` to `SpansFromBranch`, with the
same lengths (150 and 80 years). 09 keeps `Spans`: piClim-control is a Sibling, which
has no branch point, and the control only needs enough years to average.

## What changes where

| File | Change |
|---|---|
| `requirements/spans_from_branch.py` (new) | the constraint |
| `requirements/recorded_ranges.py` (or new `branch_points.py`) | "where does this run branch, on its own axis", moved out of `covers.py` |
| `requirements/covers.py` | calls the moved helper; no change in behaviour |
| `tests/unit/requirements/use_cases.py` | ECS and TCR use `SpansFromBranch` |

## Tests

`test_from_branch_passes_a_run_starting_at_its_branch`,
`test_from_branch_fails_a_run_starting_late`, `test_from_branch_too_short`,
`test_from_branch_degrades_below_ideal`, `test_from_branch_cmip5_states_the_assumption`,
`test_from_branch_needs_branch_points`, `test_from_branch_refused_on_a_sibling`,
`test_from_branch_refused_on_the_end`, `test_from_branch_refused_without_lineage`,
and `Covers`'s existing tests unchanged after the move.

## Questions

**C1. Name.** `SpansFromBranch` reads as "spans N years from the branch". Alternatives:
`StartsAtBranch` (names only half the check), `LongFromBranch`. I'd take
`SpansFromBranch`.

**C2. How exact is "starts at the branch"?** Recommended: exact, comparing the first
time *bound* with `in_child`, both of which are whole steps on a natural axis. Not
measured: I have not checked how often a CMIP6 run's first bound differs from its
`branch_time_in_child` by a small amount (a day, half a month) for reasons that are
not missing data. The PR should start with that measurement over the abrupt-4xCO2 and
1pctCO2 runs, and add a tolerance only if real runs need one. Agreed?

**C3. Before or after 16?** It needs nothing from 16 or 17, so 15b → 15c → 16 keeps
the time checks together. I'd keep that order.
