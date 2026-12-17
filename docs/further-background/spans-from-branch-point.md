# Step 15c: `SpansFromBranchPoint`, "N years from where the run branched"

**As built** in [#97](https://github.com/esmporium/esmporium/pull/97), with two changes decided before the build: the branch point is read from the run's **own** header (`branch_time_in_child` on its own axis, `CatalogueEntry.own_branch`), so no lineage and no parent are needed and the lineage refusals below were dropped; and the start is compared exactly on the dated axis once the time bounds are read, to the month where only filenames are. `enrich_by_id` gained `parent_fixes` so a fix reaches the check without finding parents.

Split out of 15b on review ([S4](spans.md#decisions)): "we have 100 years, but not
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
      SpansFromBranchPoint(150 years):       A ✔   B ✘
```

## The shape

```python
SpansFromBranchPoint(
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
  4. starts there?   range.start == in_child, exactly (C2)       else Fail,
                                                                   naming the gap and
                                                                   suggesting a ParentFix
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
`SpansFromBranchPoint` that assumption makes step 4 always pass: a CMIP5 run with its
first files missing looks as if it starts at its branch. It is the same assumption
`Covers` already states in its explanation, so `SpansFromBranchPoint` passes with that
assumption written into its message, rather than refusing CMIP5 outright. A parent fix
which states `branch_time_in_child` replaces the assumption, as for `Covers`.

## Outcomes

| Situation | Outcome |
|---|---|
| starts at the branch, at least `ideal_at_least` long from it | `Pass` |
| starts at the branch, between `at_least` and the ideal | `Degraded` |
| first bound ≠ branch point, by any amount (late data, or a wrong `branch_time_in_child`; a 1-day offset included) | `Fail`, naming the gap, saying a `ParentFix` stating `branch_time_in_child` corrects a wrong header |
| starts at the branch, too short | `Fail`, naming the length from the branch |
| CMIP5 (branch assumed at the first bound) | as above, with the assumption in the message |
| branch point not loaded / parents not found | `NeedsEnrichment` / `couldnt_answer` with `NEEDS_FIND_PARENTS`, as `Covers` |
| project with an unknown branch-time convention | `MissingFeature`, as `Covers` |

## Where it can go

On a leaf with an `Ancestors` lineage, or above one via `.with_constraints()`, exactly
like `Covers`. Refused on a Sibling lineage, on a leaf without a lineage, on
`role="end"`, and on fx-only leaves.

## Use cases

ECS's `abrupt(...)` and TCR switch from 15b's `Spans` to `SpansFromBranchPoint`, with the
same lengths (150 and 80 years). 09 keeps `Spans`: piClim-control is a Sibling, which
has no branch point, and the control only needs enough years to average.

## What changes where

| File | Change |
|---|---|
| `requirements/spans_from_branch_point.py` (new) | the constraint |
| `requirements/recorded_ranges.py` (or new `branch_points.py`) | "where does this run branch, on its own axis", moved out of `covers.py` |
| `requirements/covers.py` | calls the moved helper; no change in behaviour |
| `fixes/parents.py` | `PARENT_FIXES` gains `branch_time_in_child` corrections where the right value can be shown from the data (CMIP6 cases measured for C2) |
| `tests/unit/requirements/use_cases.py` | ECS and TCR use `SpansFromBranchPoint` |

## Tests

`test_from_branch_point_passes_a_run_starting_at_its_branch`,
`test_from_branch_point_fails_a_run_starting_late`,
`test_from_branch_point_one_day_off_fails`, `test_from_branch_point_message_suggests_a_parent_fix`,
`test_from_branch_point_parent_fix_corrects_branch_time`, `test_from_branch_point_too_short`,
`test_from_branch_point_degrades_below_ideal`, `test_from_branch_point_cmip5_states_the_assumption`,
`test_from_branch_point_needs_branch_points`, `test_from_branch_point_refused_on_a_sibling`,
`test_from_branch_point_refused_on_the_end`, `test_from_branch_point_refused_without_lineage`,
and `Covers`'s existing tests unchanged after the move.

## Decisions

| | Question | Decided |
|---|---|---|
| C1 | Name | `SpansFromBranchPoint`: more specific than `SpansFromBranch` |
| C2 | How exact is "starts at the branch point"? | Exact, no tolerance. A mismatch is `Fail`, naming the gap and suggesting a `ParentFix` (measured below) |
| C3 | Order | 15b → 15c → 16: 15c needs nothing from 16 or 17, and keeps the time checks together |

## Questions

None open for step 15c.

## Measurement behind C2

Measured 2026-12-17 (details in
[ground-truth.md](esgf-measurements-2026-12.md#branch-point-vs-first-time-bound)): CMIP6 Amon
`tas`, abrupt-4xCO2 and 1pctCO2, one run per model and experiment (r1i1p1f1 where
published), first file's header and first time bound. 122 of 135 runs read; 13 failed
on unreachable data nodes.

```text
  111 / 122  first bound == branch_time_in_child, exactly            ✔
    2 / 122  1 day after          KIOST-ESM (bounds start on day 1)   small offset
    9 / 122  decades to millennia apart, 5 models:                    header wrong
             CESM2 abrupt-4xCO2     btic = -182500 (negative)
             CMCC-CM2-HR4  (both)   btic = 0, data starts 1913
             FGOALS-f3-L   (both)   btic = 2310, data starts 1850
             MCM-UA-1-0    (both)   btic = 1533000, btip = 0  (swapped?)
             NorCPM1       (both)   btic = 91251,   btip = 0  (swapped?)
    0 / 122  data genuinely starting late
```

In all 9 large cases the run's files cover its full standard length from the first
file (e.g. CMCC-CM2-HR4 is 1913-01 to 2063-12, 150 years), so it is the header's
`branch_time_in_child` that is wrong, not the data that is missing. Not proved for
each, but no other reading fits a 150-year run starting 63 years "after" its branch.

What that means for the check:

- **No tolerance.** The first bound has to equal `in_child` exactly. Real runs either
  match exactly or are far off; the one small offset (KIOST-ESM, 1 day) is one model,
  and it is raised to the user like any other mismatch and needs a fix. A tolerance
  would mean deciding how close is "close enough" per axis and calendar, which could
  quietly pass runs it should not.
- **A mismatch is `Fail`**, with a message saying how far apart the two are and that a
  `ParentFix` stating `branch_time_in_child` corrects a wrong header (`ParentInfo`
  already carries the field, so no new mechanism). Nothing guesses the right value
  (e.g. "swap them back").
- **15c adds fixes only where the right value can be shown** from the data (e.g.
  CMCC-CM2-HR4's data starts at 1913-01, so `branch_time_in_child` = 22995 days since
  1850-01-01; KIOST-ESM's first bound is day 1). The rest stay failing, which is the
  honest answer.
- **`Covers` has the same problem today**: it aligns a run with its control through
  `branch_time_in_child`, so for these 9 runs it is lining the control up at the wrong
  point. The same fixes correct both.
