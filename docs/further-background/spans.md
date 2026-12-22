# Step 15b: `Spans`, a check on one dataset's own length

**As built** in [#96](https://github.com/esmporium/esmporium/pull/96), as planned below.

## Why

Transient ERF (`09-erf-transient`) compares each year of piClim-histall with the
*mean* of piClim-control. The two never span the same years (measured: 0 of 76
CMIP6 pairs), so step 15 gave 09 no time check at all, and a piClim-control of any
length is accepted. What the analysis needs is "the control is long enough to
average": a check on **one dataset by itself**.

Nothing we have asks that:

| Check | Compares | Needs a branch point? | Answers |
|---|---|---|---|
| `Covers` | a run against its **ancestor** | yes | "does the control cover the run?" |
| `SameTimeRange` | **two or more** datasets | no | "do these span the same period?" |
| **`Spans`** (new) | **one** dataset against a number | no | "is this at least N long?" |

## What "long enough" can mean

There are four questions hiding in "this experiment has at least 30 years". Drawn on
one dataset, a piClim-control running 0001-01 to 0030-12:

```text
  the dataset:     |==============================|
                  0001                         0030

  (a) LENGTH        "at least 30 years, anywhere"
                    measure end - start          → 30 years ✔

  (b) WINDOW        "has data for 1985-01 to 2014-12"
                    is the window inside the range?
                    only means something where years are real dates
                    (historical, scenarios, piClim-histall, amip)

  (c) LENGTH        "at least 20 years within 1995-2014"
      IN A WINDOW   measure the part of the range inside the window

  (d) FROM THE      "the first 150 years of abrupt-4xCO2 are there"
      START         the range has to START where the experiment starts,
                    which is the branch point, so it needs a lineage
```

(b) is a special case of (c): a 30-year window needing 30 years inside it is
"contains the window". So one rule, *measure the part of the range inside a window,
which is the whole range when no window is given*, covers (a), (b) and (c). This is
the same move `Covers` made, where `min_overlap` equal to the run's own extent
reduces to containment.

(d) is different in kind: where an experiment "starts" is the branch point, which
only a lineage has. It is closer to `Covers` than to this. **Decided: (d) is wanted,
as its own constraint, in its own PR straight after this one**:
[15c-spans-from-branch-point.md](spans-from-branch-point.md). Keeping it separate keeps 15b
free of branch points, so 15b needs no parents found and no headers read.

## The shape

```python
Spans(
    role="self",                              # or "control", "end", "chain.0"
    at_least=TimeDelta(30, TimeStep.YEARS),   # required
    ideal_at_least=None,                      # optional: shorter than this → Degraded
    within=None,                              # optional: (TimePoint, TimePoint)
)
```

- **`role`**: which dataset is measured, named the way `Covers` names it: `"self"`
  (the leaf's dataset), the lineage's role or `"end"`, or `"chain.<i>"`. Unlike
  `Covers` and the leaf form of `SameTimeRange`, a leaf **without** a lineage is fine,
  since one dataset is enough to measure. Required, with no default, as every
  other time check states its subject (see [S6](#decisions)).
- **`at_least`**: a `TimeDelta`. Required: a `Spans` that requires nothing is refused,
  as `Covers` refuses `pad=None` with no ideal.
- **`ideal_at_least`**: shorter than this but at least `at_least` → `Degraded`, the
  same pairing `Covers` has with `ideal_pad` and `ideal_min_overlap`. Must be at least
  `at_least`.
- **`within`**: a window as two `TimePoint`s, start and end, **half-open** (the end
  is the first point *not* wanted), the same convention as every `TimeRange` in the
  package. When given, only the part of the range inside the window counts. A
  `TimePoint` carries its own `TimeAxis`, so the window says how precise it is: on a
  yearly or monthly natural axis it is whole years or months, and on a dated axis
  (`days since ...`, with a calendar) it can be as fine as the data. Nothing here
  assumes a precision, which is why `TimePoint` was chosen over `datetime`
  ([S10](#decisions)). Both points must be on the same axis, start before end, checked
  when the check is built.

  ```text
  MONTHS = TimeAxis(TimeUnits(TimeStep.MONTHS))
  within=(
      TimePoint.from_year_and_month(MONTHS, year=1995, month=1),
      TimePoint.from_year_and_month(MONTHS, year=2015, month=1),
  )

            1995-01                          2015-01
               [================================)
               first month wanted               first month NOT wanted
               = 1995-01 to 2014-12, 20 years
  ```

### Examples

```python
# 09-erf-transient: the control has to be long enough to average
erf(PICLIM_TRANSIENT).with_constraints(
    Spans(role="control", at_least=TimeDelta(30, TimeStep.YEARS))
)

# ECS by Gregory regression wants 150 years of abrupt-4xCO2
Spans(role="self", at_least=TimeDelta(150, TimeStep.YEARS))

# "piControl at least 500 years", on a leaf traced back to it
Spans(role="end", at_least=TimeDelta(500, TimeStep.YEARS))

# a climatology window: historical has all of 1995-2014
Spans(
    role="self",
    at_least=TimeDelta(20, TimeStep.YEARS),
    within=(
        TimePoint.from_year_and_month(MONTHS, year=1995, month=1),
        TimePoint.from_year_and_month(MONTHS, year=2015, month=1),
    ),
)

# at least 30 years, ideally 50
Spans(
    role="control",
    at_least=TimeDelta(30, TimeStep.YEARS),
    ideal_at_least=TimeDelta(50, TimeStep.YEARS),
)
```

## How it judges, step by step

```text
  Spans.evaluate(view)
     │
     │  for each lineage the leaf chose (or the one dataset, with no lineage):
     ▼
  1. which dataset?    lineage.index_of(role)  ("self" with no lineage: the entry)
     │
     ▼
  2. is there a range?  no_judgeable_range([entry])       ← recorded_ranges.py,
     │                    fx / climatology        → Fail    shared with Covers
     │                    bounds read, gave none  → MissingFeature
     │                    nothing recorded        → NeedsEnrichment(TIME_RANGE)
     │                    filenames gave no count → NeedsEnrichment(TIME_BOUNDS)
     ▼
  3. choose one range: preferred_time_range(records, wanted=(at_least,))
     │                 a natural axis (count of months or years) first,
     │                 a dated axis only if there is no natural one
     ▼
  4. gap?  record.is_contiguous is False  → Fail, "has a gap between files"
     │
     ▼
  5. clip to `within`, if given            (window outside the range → Fail,
     │                                       naming both)
     ▼
  6. measure: start.plus(at_least).is_at_or_before(end_exclusive)
     │         · on a natural axis this is plain arithmetic in months
     │         · on a dated axis, anchoring at `start` is what makes
     │           "30 years" mean something in a `standard` calendar
     ▼
  7. long enough for ideal_at_least?   yes → Pass
                 for at_least only?    yes → Degraded, naming the length
                 neither               → Fail, naming the length it has
     │
     ▼
  worst_outcome over the lineages        ← recorded_ranges.py, shared
```

Step 6 measures by **adding the length to the start** rather than comparing two
lengths. That matters for two reasons. `TimeDelta.in_steps` refuses to turn 359
months into years (`FractionalCalendarFreeDeltaError`), so comparing extents would
need care about which way to convert; and on a dated axis a year has no fixed length
in `standard`, which `TimePoint.plus` already handles by anchoring.

## Outcomes

| Situation | Outcome | Message names |
|---|---|---|
| at least `ideal_at_least` (or `at_least` with no ideal) | `Pass` | where the range came from, if only filenames |
| between `at_least` and `ideal_at_least` | `Degraded` | the length it has, the ideal |
| shorter than `at_least` | `Fail` | the length it has, what was needed |
| gap between files | `Fail` | the gap |
| window entirely outside the range | `Fail` | the window and the range |
| `fx` | `Fail` (when solved), refused when built if the leaf can only select `fx` | as `Covers` |
| climatology (`monC`, e.g. GFDL-CM4 piClim-control) | `Fail` | "a climatology describes a typical period" |
| nothing recorded | `NeedsEnrichment` | the same fact `Covers` asks for |
| no recorded range on an axis comparable with the window's (`TimeAxis.is_comparable_with`) | `MissingFeature` | the window's axis and the range's |
| dated axis only, and the length cannot be placed on it | `MissingFeature` | |

## What it shares, and what it doesn't

- **Shares** `no_judgeable_range`, `needs_enrichment`, `worst_outcome`, `is_natural`
  and `bounds_were_read` from `recorded_ranges.py`, and `preferred_time_range` from
  `esmporium.datasets`. So a `Spans` and a `Covers` on the same dataset ask the
  enricher for the same fact in the same words.
- **Imports nothing from `covers.py`.** There is a test,
  `test_nothing_in_the_package_special_cases_covers`, which checks that `Covers` is
  named in only four files. It was written so the solver could not quietly grow a
  special case for `Covers`. `Spans` passes it without trying, because it shares
  `recorded_ranges.py` rather than `covers.py`, so the test costs nothing here; it
  can be deleted whenever it gets in the way, and nothing in this plan relies on it.
- **The window needs no new parsing.** It is built with `TimePoint` (and
  `TimePoint.from_year_and_month`), which already exist. When judging, the range
  chosen is one on an axis comparable with the window's; clipping is then plain
  comparison of `TimePoint`s, which already refuses incomparable axes. Converting a
  window from one axis to another (months to days in a calendar) is not built: a
  window on an axis no recorded range is on is `MissingFeature`, until real data
  needs more. `TimePoint` is stored in the requirement as a pydantic field, the way
  `Covers` stores `TimeDelta`; the PR checks it round-trips and hashes.

## Where it can go

- **On a leaf**, naming `self` or a member of the leaf's lineage. With
  `Cardinality.ALL` or a fan-out, each lineage is judged and the worst outcome is
  kept, as `SameTimeRange` does.
- **Above a leaf via `.with_constraints()`**, which pushes it down to each leaf, so
  `erf(...).with_constraints(Spans(...))` works as written above.
- **Not as a scope's or requirement's own `constraints=`**: there it would see role
  paths rather than a lineage, and measuring one named role path is the same check
  written a second way. Refused when built, with a message pointing at
  `.with_constraints()`. See [S7](#decisions).
- **With `optional` and `any_of`**: a failing `Spans` makes its leaf unsatisfied, so
  "abrupt-2xCO2 if it is at least 150 years long" is
  `optional(scope("abrupt2x", ...).with_constraints(Spans(...)))`, with nothing new.
- **Refused on a leaf that can only select `fx`**, through the `ChecksItsLeaf` hook,
  exactly as `CoversNeedsATimeAxisError`.

## What the real data says

Measured 2026-12-17, CMIP6 Amon, latest and not retracted, from search-record times
(details in [ground-truth.md](esgf-measurements-2026-12.md#spans)):

| | datasets | with times on the record | length (years) |
|---|---|---|---|
| piClim-control `rlut` | 39 | 35 | 30 (22), 31 (10), 41, 45, 50 |
| piClim-histall `rlut` | 29 | 19 | 165, 250, 251 |
| piControl `tas` | 107 | 85 | 26 to 2000; 32 under 500 |

- **No published piClim-control is shorter than 30 years.** So 09 gaining
  `Spans(at_least=30 years)` changes no live answer today; it guards against the
  next one. The "31" values are search records whose stop is 1 January of the next
  year, which is why enrichment, not the search record, is what `Spans` judges.
- **The prototype's wording for 09 cannot be met.** It says "piClim-control has to
  span at least the same length as piClim-histall". piClim-control runs 30 to 50
  years and piClim-histall 165 to 251, so a relative length would fail every pair.
  An absolute 30 years is what the PLAN chose, and what was confirmed
  ([S2](#decisions)).
- **piControl lengths vary enough that "at least 500 years" is a real filter**: 32
  of 85 would fail it.

## What changes where

| File | Change |
|---|---|
| `requirements/spans.py` (new) | `Spans`, its build-time checks (`check_lineage`, `check_leaf`), `evaluate` |
| `requirements/recorded_ranges.py` | nothing, or a small helper if `Spans` and `SameTimeRange` both want "one range for one entry" |
| `datasets/time.py` | nothing new expected: `TimePoint.from_year_and_month` places a window edge on a natural axis |
| `requirements/__init__.py` | export `Spans` and its errors |
| `tests/unit/requirements/use_cases.py` | 09 gains `Spans(role="control", at_least=30 years)`, its docstring loses "a follow-up"; ECS's `abrupt(...)` gains `Spans(role="self", at_least=150 years)`; TCR gains `Spans(role="self", at_least=80 years)` (S8) |
| `scripts/erf_demo.py` | `--transient` runs the enrich loop, as the timeslice case does |
| `PLAN.md`, `changelog/` | at the end, as usual |

## Tests

`test_spans_passes_a_long_enough_dataset`, `test_spans_fails_naming_the_length`,
`test_spans_degrades_between_at_least_and_ideal`,
`test_spans_asks_for_enrichment_without_a_range`,
`test_spans_on_a_sibling_measures_the_sibling`, `test_spans_on_a_plain_leaf`,
`test_spans_on_an_ancestor_end`, `test_spans_fails_on_a_gap`,
`test_spans_fails_on_a_climatology`, `test_spans_refused_on_an_fx_only_leaf`,
`test_spans_window_contains`, `test_spans_window_outside_the_range_fails`,
`test_spans_window_points_on_different_axes_refused`,
`test_spans_window_on_an_incomparable_axis_is_missing_feature`,
`test_spans_window_on_a_dated_axis`, `test_spans_window_round_trips`, `test_spans_failing_on_optional_abrupt2x_drops_it`,
`test_spans_360_months_is_30_years`, `test_spans_dated_axis_anchors_at_start`,
`test_spans_refused_as_a_scope_constraint`, and 09 through `test_use_case`.

## Not in this PR

- "From the start" (d): step 15c,
  [15c-spans-from-branch-point.md](spans-from-branch-point.md).
- `at_most` (see [S3](#decisions)).
- A relative length (`at_least_as_long_as="self"`, see [S2](#decisions)).
- A string shorthand for lengths (`at_least="30 years"`): the TODO in `covers.py`
  for `TimeDelta.parse` covers both when it is done.

## Decisions

Answered on the `-zn` branch, 2026-12-17.

| | Question | Decided |
|---|---|---|
| S1 | One class or several? | One `Spans` for (a), (b) and (c). (d) is its own constraint, step 15c |
| S2 | Relative length? | Absolute only. The prototype's wording for 09 was wrong |
| S3 | `at_most`? | Not built |
| S4 | "From the start" (d)? | Wanted: "we have 100 years, but not from the branch point" must not be a surprise. Its own PR, 15c |
| S5 | A gap? | `Fail`, naming the gap |
| S6 | `role` required? | Required |
| S7 | As a scope's or requirement's own constraint? | Refused: one spelling for now; a second can be added later if it makes life much easier |
| S8 | Which use cases? | 09, and ECS and TCR too: a Gregory regression cannot be done on 20 years |
| S9 | Name? | `Spans` |
| S10 | What `within` takes | Two `TimePoint`s, half-open: already built, and assumes no precision (a `datetime` would rule out daily windows) |

ECS and TCR's lengths, proposed: **ECS** `at_least=150 years` on each abrupt
experiment (the standard Gregory window), and **TCR** `at_least=80 years`, since TCR
is the mean of years 61 to 80 of 1pctCO2. Both are really "from the start" questions,
so 15c switches them to `SpansFromBranchPoint`; until then `Spans` stops the 20-year case.
Correct the numbers if your analyses use other windows.

## Questions

None open for step 15b.
