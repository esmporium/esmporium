# Step 15b: `Spans`, a check on one dataset's own length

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
only a lineage has. It is closer to `Covers` than to this. **Recommended: not in
15b** (see [S4](#questions)).
[Do d) in this PR too. It's a good check to have and nicely stronger than just 'length']

## The shape

```python
Spans(
    role="self",                              # or "control", "end", "chain.0"
    at_least=TimeDelta(30, TimeStep.YEARS),   # required
    ideal_at_least=None,                      # optional: shorter than this → Degraded
    within=None,                              # optional: ("1995-01", "2014-12") [Need to think carefully about units we support here]
)
```

- **`role`**: which dataset is measured, named the way `Covers` names it: `"self"`
  (the leaf's dataset), the lineage's role or `"end"`, or `"chain.<i>"`. Unlike
  `Covers` and the leaf form of `SameTimeRange`, a leaf **without** a lineage is fine,
  since one dataset is enough to measure. Required, with no default, as every
  other time check states its subject (see [S6](#questions)).
- **`at_least`**: a `TimeDelta`. Required: a `Spans` that requires nothing is refused,
  as `Covers` refuses `pad=None` with no ideal.
- **`ideal_at_least`**: shorter than this but at least `at_least` → `Degraded`, the
  same pairing `Covers` has with `ideal_pad` and `ideal_min_overlap`. Must be at least
  `at_least`.
- **`within`**: inclusive first and last labels, `"YYYY"` or `"YYYY-MM"`, the way
  `SameTimeRange` already prints ranges (`1850-01 to 2014-12`). When given, only the
  part of the range inside the window counts.
  [Yep I don't love the units for this. Let's consider whether we should insist on datetime or cftime.datetime objects or something that is more robust than strings]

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
Spans(role="self", at_least=TimeDelta(20, TimeStep.YEARS), within=("1995", "2014"))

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
| a month-precise window on a yearly axis | `MissingFeature` | the window and the axis |
| dated axis only, and the length cannot be placed on it | `MissingFeature` | |

## What it shares, and what it doesn't

- **Shares** `no_judgeable_range`, `needs_enrichment`, `worst_outcome`, `is_natural`
  and `bounds_were_read` from `recorded_ranges.py`, and `preferred_time_range` from
  `esmporium.datasets`. So a `Spans` and a `Covers` on the same dataset ask the
  enricher for the same fact in the same words.
- **Imports nothing from `covers.py`**, keeping the guard that nothing special-cases
  `Covers`. [I don't know what this guard is. I don't think we need to keep it, am I wrong?]
- **The window parser** (`"1995"` / `"1995-01"` to a natural-axis value) is new. It
  belongs in `esmporium.datasets.time` beside `total_months` and `year_and_month`,
  since `SameTimeRange._described` does the reverse.

## Where it can go

- **On a leaf**, naming `self` or a member of the leaf's lineage. With
  `Cardinality.ALL` or a fan-out, each lineage is judged and the worst outcome is
  kept, as `SameTimeRange` does.
- **Above a leaf via `.with_constraints()`**, which pushes it down to each leaf, so
  `erf(...).with_constraints(Spans(...))` works as written above.
- **Not as a scope's or requirement's own `constraints=`**: there it would see role
  paths rather than a lineage, and measuring one named role path is the same check
  written a second way. Refused when built, with a message pointing at
  `.with_constraints()`. See [S7](#questions).
- **With `optional` and `any_of`**: a failing `Spans` makes its leaf unsatisfied, so
  "abrupt-2xCO2 if it is at least 150 years long" is
  `optional(scope("abrupt2x", ...).with_constraints(Spans(...)))`, with nothing new.
- **Refused on a leaf that can only select `fx`**, through the `ChecksItsLeaf` hook,
  exactly as `CoversNeedsATimeAxisError`.

## What the real data says

Measured 2026-12-17, CMIP6 Amon, latest and not retracted, from search-record times
(details in [ground-truth.md](ground-truth.md#spans)):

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
  An absolute 30 years is what the PLAN chose; see [S2](#questions).
  [Claude is write on all this: my notes for 09 were just wrong]
- **piControl lengths vary enough that "at least 500 years" is a real filter**: 32
  of 85 would fail it.

## What changes where

| File | Change |
|---|---|
| `requirements/spans.py` (new) | `Spans`, its build-time checks (`check_lineage`, `check_leaf`), `evaluate` |
| `requirements/recorded_ranges.py` | nothing, or a small helper if `Spans` and `SameTimeRange` both want "one range for one entry" |
| `datasets/time.py` | a window-label parser: `"1995-01"` → a `TimePoint` on a natural months axis |
| `requirements/__init__.py` | export `Spans` and its errors |
| `tests/unit/requirements/use_cases.py` | 09 gains `Spans(role="control", at_least=30 years)`; its docstring loses "a follow-up" |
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
`test_spans_360_months_is_30_years`, `test_spans_dated_axis_anchors_at_start`,
`test_spans_refused_as_a_scope_constraint`, and 09 through `test_use_case`.

## Not in this PR

- "From the start" (d), see [S4](#questions). [See comments above]
- `at_most` (see [S3](#questions)).
- A relative length (`at_least_as_long_as="self"`, see [S2](#questions)).
- A string shorthand for lengths (`at_least="30 years"`): the TODO in `covers.py`
  for `TimeDelta.parse` covers both when it is done.

## Questions

**S1. One class or several?** One `Spans` with an optional `within`, covering
"length" (a), "window" (b) and "length in a window" (c). I'd do one, because (b) and
(c) are (a) with the range clipped first, and three classes would mean three
copies of steps 1 to 5 above. The alternative is `Spans(at_least=)` plus a separate
`HasPeriod(start=, end=)`, which reads more plainly for (b) but is the same code.
[One class. I guess (d) will need its own thing though]

**S2. Absolute length, not relative.** The prototype's 09 says "at least the same
length as piClim-histall", which no real pair meets (30-50 years against 165-251).
I'd build only an absolute `at_least` and record in the use case why: the analysis
averages the control, so it needs enough years to average, not as many years as the
run. Correct me if a relative length is wanted for something else.
[Correct, only need absolute length for now]

**S3. `at_most`?** I'd leave it out: no use case asks for a maximum, and "too long"
is never a reason an analysis cannot run, since you can use a subset.
[Agree]

**S4. "From the start" (d).** I'd leave it for later. It needs the branch point, so
it is a `Covers`-like check, and our use cases are served by (a) as long as
experiments are published from their first year. That is inferred, not measured: I
have not checked how often a dataset starts later than its branch point. If you want
it, it could be a later `starts_at_branch=True`
on `Spans` reading the lineage's branch point. Is there a use case behind your
"at least 30 years from the start" that (a) does not cover?
[Add this in. We don't want the nasty surprise of "we have 100 years, but not from the branch point"]

**S5. A gap fails.** A gapped range is `Fail`, as for `SameTimeRange`. The
alternative, measuring the longest unbroken piece, needs where the gap is, and we
store only `is_contiguous`. I'd fail, naming the gap, and revisit if a real case
shows up. Agreed?
[Agree]

**S6. `role` required, or defaulting to `"self"`?** `Covers.target` defaults to
`"self"`, as "role naming rather than part of the question". But here `role` *is*
the question (which dataset is measured), and 09's role is `"control"`, not `self`.
I'd make it required. A one-word answer is enough.
[Yep keep it required]

**S7. Refused as a scope's or requirement's own constraint.** I'd refuse it there
with a message pointing at `.with_constraints()`, so there is one way to write
it. The alternative is to accept role paths there (`Spans(role="control.rlut")`),
which is a second spelling of the same check.
[Let's keep one spelling for now, we can always add in second spellings later if we think they make life much easier]

**S8. Which use cases gain it in this PR?** Only 09, which is the case that
motivated the step. ECS's "150 years of abrupt-4xCO2" and TCR's "1pctCO2 at least
140 years" are good examples, but they are not in the use cases' stated needs, so I'd
put them in the tests and the docstring, not in `use_cases.py`. Want them added to
the use cases instead?
[Alter the ECS and TCR examples so the span is in there too. I should have put the span in from the start, I just forget (you can't do gregory calculations on 20 years of data, for example)]

**S9. Name.** `Spans` is the PLAN's name, and the old `Span` value type is gone
(#80 replaced it with `TimeDelta`), so there is no clash. Alternatives: `MinLength`,
`LongEnough`. I'd keep `Spans`, which reads well with `within`:
"spans at least 20 years within 1995-2014".
[Agree, spans is good]
