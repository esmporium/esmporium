# Step 16: version pinning

**As built** in [#98](https://github.com/esmporium/esmporium/pull/98) (sticky retraction), [#99](https://github.com/esmporium/esmporium/pull/99) (pins) and [#100](https://github.com/esmporium/esmporium/pull/100) (`ParentVersionFix`). `one_version_only` was later replaced by `version_rank=()` in step 17.

## Why

"Use ACCESS-ESM1-5 piControl tas **v20191112**", not whichever version is newest.
The reasons people want this:

1. **Reproducing an analysis**: the paper used these exact versions.
2. **Stability over time**: a tracked requirement should not change its answer just
   because a modelling centre republished.
3. **Avoiding a known-bad version** without waiting for it to be retracted.

Today a requirement cannot say any of this. `Requirement.versions` is a
`VersionFilter` (`ANY`, `NOT_RETRACTED`, `LATEST_NOT_RETRACTED`): it applies to the
whole requirement, and none of its members names a version.

## The three questions you asked, answered first

**Where does pinning sit?** Inside `find`, which is where a dataset's version is
already chosen, once, since PR R3. Everything after `find` (lineage, aux, checks,
`download_by_id_inputs`, `enrich_by_id_inputs`) already works on the version `find`
chose, so if `find` chooses v20191112, enrich and download follow with nothing new.

```text
   database: every version we have ever saved
   ┌──────────────────────────────────────────────────────────┐
   │ ACCESS-ESM1-5 piControl tas   v20191112   v20191214   v20210316 (latest)
   │ CanESM5 piControl tas         v20190429
   └──────────────────────────────────────────────────────────┘
                     │
                     ▼  find(query, allow_retracted=False, version_pins={...})
   ┌──────────────────────────────────────────────────────────┐
   │ 1. drop retracted versions (unless allow_retracted)      │
   │ 2. pinned dataset?  keep ONLY its pinned version(s)      │  ← new
   │ 3. newest of what is left = the entry                    │
   │    (or, with one_version_only=True: more than one left   │  ← new
   │     is reported, not settled by "newest")                │
   └──────────────────────────────────────────────────────────┘
                     │
                     ▼
   entries:  ACCESS-ESM1-5 piControl tas v20191112   (pinned)
             CanESM5 piControl tas v20190429         (not pinned: newest)
```

**`one_version_only`** (default `False`) is for a user who never wants "newest" to
decide for them: after retracted versions are dropped and pins applied, a dataset
with more than one version left is reported rather than settled. In a solve that is
the role's `ambiguous` status, naming the versions, so one solve over 40 models lists
every such dataset at once and carries on with the rest. Nothing stops the process
([V12](#decisions)): `find_datasets` called directly does the same, returning the
datasets it could settle and, beside them, the list of those it could not
(`FoundDatasets(entries, ambiguous)`), and the by-query helpers skip and report the
ambiguous ones. In step 17 this flag
becomes `version_rank=()` (no ranking, so nothing breaks a tie).

**Requirement only, or a raw query too?** Both, because the pin is a parameter of
`find`, not a facet of the query. A requirement carries pins and hands them to every
`find` it makes; a raw-query caller passes them to `find_datasets` (and so to
`enrich_by_query`, `plan_downloads_by_query` and `download_by_query`, which all call
it). What the pin is **not** is a facet on `Query`. See *Where the pin is written*
below for why.

**Search for the version, or search everything and choose locally?** Keep searching
everything and choosing locally, which is what already happens: we never send
`latest=`, so every version an index holds is saved. Sending the pin to the search
would save very little and costs a lot:

- **Little to save.** Measured on CMIP6 Amon tas (4 experiments, 1,667 datasets):
  89% have one version, 9% two, 2% three or four. Asking for one version instead of
  all of them shrinks a response by about 12%.
- **Pins are per dataset, searches are per facet set.** A requirement over 40 models
  with 40 pinned datasets would have to become 40 searches, one per pin, instead of
  one search over all 40 models.
- **It cannot reach anything new.** An index which does not hold an old version (STAC
  for CMIP6, which is effectively latest-only) does not return it when asked by
  version either.

So `to_search_plan` is unchanged, and it stays that way: searching by version is not
something esmporium will offer. This reverses the PLAN's "`to_search_plan` sends it"
([V3](#decisions)). The three reasons above go into the docstrings of the search
functions (`to_search_plan` and the by-query helpers), under "Why there is no version
argument", so nobody has to rediscover them.

## Where the pin is written

Four places it could go, and what goes wrong with each:

**A. As a facet on `Query`** (`Query(version="20191112")`).

```text
  leaf(Query(variable="rlut", version="20190610"), "rlut")
      .with_lineage(Sibling(Query(experiment="piClim-control"), role="control"))

  sibling_query copies every facet the sibling does not replace:
      piClim-control rlut, version 20190610   ← the experiment's date, not the control's
      → no sibling found, and nothing says why
```

Also: a version is not something a dataset *is* (that is what facets are), it is
which snapshot answered (the PLAN's own note in `catalogue.py`). And one date across a
40-model fan-out matches only datasets published that day.

**B. As a field on `Leaf`** (the PLAN's shape, `.where(version=...)`-like).

```text
  leaf(tas).where(experiment="piControl").pin_versions("20191112")   group_by=("model",)

  ACCESS-ESM1-5   has v20191112   ✔
  CanESM5         has v20190429   ✘ unsatisfied: "pinned to 20191112"
  ... 38 more models, all ✘
```

Fine for a leaf which selects exactly one dataset, wrong for every fan-out, which is
most of our use cases. And the control found through `Ancestors` is not pinned at
all, since it is not the leaf's dataset.

Why a bare version cannot stand alone: a version is a publication date, and it names
no dataset. Thousands of datasets share any one date (a centre publishes every
variable of a batch together), and one requirement over 40 models touches 40
different dates. So a pin has to say *which dataset* as well as which version. That
is what the key in C is for. The one place a bare version is enough is a leaf whose
query already names exactly one dataset, which is what B is good for; see
[V1](#decisions).

**C. Per dataset, on the requirement** (decided, [V1](#decisions)).

**Datasets are named by our own database ID, not by ESGF's id string**
([X1](steps-15b-to-18.md#decisions)). `id_project_specific` comes from ESGF and is not something
we control or check. An ID is an integer, which nobody can read, so a pin names its
dataset through a small helper, `DatasetRef`, which takes an ID, filters on the
`Dataset` table's columns, or both:

```python
DatasetRef(id=4821)                                   # 1. the ID alone

DatasetRef(                                           # 2. filters alone:
    model="ACCESS-ESM1-5", experiment="piControl",    #    must match exactly one
    variant_label="r1i1p1f1", variable="tas",         #    dataset, else an error
    reporting_interval="mon", grid_label="gn",        #    naming 0 or the matches
)

DatasetRef(id=4821, model="ACCESS-ESM1-5",            # 3. both: the ID decides,
           experiment="piControl")                    #    the filters double-check
```

```text
  DatasetRef resolved against the database
  ┌──────────────┬───────────────────────────────────────────────────────┐
  │ id only      │ that row; no such row → error                         │
  │ filters only │ exactly one row → it;  0 or ≥2 → error naming them    │
  │ both         │ the id's row, which must match every filter, else     │
  │              │ error ("4821 is CanESM5, not ACCESS-ESM1-5")          │
  └──────────────┴───────────────────────────────────────────────────────┘
  filter names are Dataset's columns: project, model, institution, experiment,
  variant_label, variable, reporting_interval, grid_label, processing_id
```

A `Dataset` row is already one variable, so the CMIP5 bundle problem (old V10) is
gone. `DatasetRef` is shared: step 18's aux fixes name datasets the same way.

```python
requirement(
    ...,
    version_pins=(
        VersionPin(DatasetRef(id=4821, model="ACCESS-ESM1-5", experiment="piControl"),
                   "20191112"),
        VersionPin(DatasetRef(id=4907, model="ACCESS-ESM1-5", experiment="historical"),
                   "v20191115"),
    ),
)
```

One version per pin; two pins for one dataset are refused when the pins are resolved.
(The first draft allowed several versions per dataset, "newest of them wins". With the
soft pin dropped in 17 and `one_version_only` here, nothing needs that.)

```text
  every find the solve makes for the requirement's datasets gets the same pins:
    the leaf's datasets           ✔
    siblings                      ✔  (found by find)
    controls through Ancestors    ✘  the parent's version is the link's, always
                                     (see "Pins and parents" below)
    aux datasets (step 18)        ✘  the link names the aux version (A8)
  a dataset with no pin           → newest, as today
```

Hand-writing pins is not expected. `SolveResult.version_pins()` gives a pin for every
version a solve chose, each `DatasetRef` carrying both the ID and the dataset's
filters, so it is readable and double-checked. Its docstring carries the worked
example (as asked in V1):

```python
result = solve(req, catalogue)
locked = req.with_version_pins(result.version_pins())
# solving `locked` gives the same versions however much is republished
```

**What using IDs costs, accepted** ([X1](steps-15b-to-18.md#decisions)): an ID is only meaningful
in the database that issued it. A requirement holding pins cannot be solved against
another database (it fails loudly, through the double-check, rather than pinning the
wrong dataset), and the same pins hash differently in two databases.

**D. A cut-off date on the requirement** (`published_on_or_before="20210101"`).

```text
  every dataset: newest version on or before 2021-01-01
  ACCESS-ESM1-5 piControl tas   v20191112 v20191214 | v20210316   → v20191214
```

"The archive as it was on the day of the paper", across every model, with one
setting. It relies on version strings being dates, which is true for CMIP6 and
CMIP7 (every string measured was 8 digits) and **not** for CMIP5, where CEDA calls
versions `1`, `2` and `4`. It answers use 1 above well and uses 2 and 3 not at all,
so it is an addition to C rather than a replacement. **Decided: never built**
([V8](#decisions)): `version_pins()` is the way to freeze an analysis, and a date-based
pin would pretend to work for CMIP5 when it cannot.

## How pins behave

| Situation | Result |
|---|---|
| dataset pinned, pinned version present and not retracted | the entry **is** the pinned version |
| dataset not pinned | newest version which is not retracted, as today |
| pinned version absent (never saved) | the dataset is not found. The explanation names the pin and, for CMIP6 on STAC, says an index which keeps old versions (Solr) may hold it |
| pinned version retracted, `allow_retracted=False` | not found, the explanation naming the retraction |
| pinned version retracted, `allow_retracted=True` | the entry is the pinned version |
| a `DatasetRef` matching 0 or several datasets, or an ID failing its filters | error when the solve resolves the pins, naming what matched |
| two pins for one dataset | error when resolved |
| more than one version left, no pin, `one_version_only=True` | listed as ambiguous (in the solve result, or in `find_datasets`' `ambiguous`), never an error |
| a parent (through `Ancestors`) | the version its link records, whatever is pinned; see *Pins and parents* |
| pin given in the requirement whose dataset no `find` returned | a note on the result, listing unused pins (V4) |
| pinned dataset found, but its pinned version unusable, another dataset fills the role | satisfied with the other, a note naming the unhonoured pin (V5) |

`v20191112` and `20191112` are both accepted and stored without the `v`, because
Solr refuses `version=v20191112` and every stored version is written without it.
This is a known trap: the DRS (directory paths, e.g. `.../tas/gn/v20191112/`) writes
the `v`, the search indexes do not. Both spellings are accepted so it never bites; the
`VersionPin` docstring says why.

## Pins and parents

**A parent's version is not a fact about the data; it is a choice we made.** No CMIP
vocabulary records a parent *version*, only the parent run (model, experiment,
variant). A parent link records two things with two confidences
(`DatasetParentLink`):

- `parent_dataset_id`: **which dataset**, a fact read from the child's file header;
- `parent_dataset_version_id`: **which version of it**, a selection made by
  `choose_parent_version` when the link is recorded: the only version if there is
  one, retracted ones dropped, then one carrying the child's own version string (the
  same publication batch), else the newest.

Every version of the parent dataset publishes the same run the child branched from.

**So a child's pin does not reach its parent, and "parent on or before the child's
version" is wrong.** A version is a publication date, and the branch happened on the
modelling centre's disks before either run was published, so a child routinely
predates every release of its parent. Measured on live CMIP6 (2026-11-05):

```text
  UKESM1-0-LL historical   v20190406                        ← the child
  UKESM1-0-LL piControl    v20190410  v20200630  v20200828  ← its parent:
                           every version is AFTER the child

  rule "parent on or before the child's pinned version"
      → no parent at all → the chain stops
```

**Decided: pins never reach parents, and there is no way to pin a parent in a
requirement** ([V11](#decisions)). The parent's version is chosen in one place, the
database, when `find_parents_by_id` records the link. To use a different parent
version, change the link, through a fix, the same path every other correction to
parent information takes:

```text
  requirement ──pins──► the leaf's datasets, siblings
                         (never parents, never aux)

  database:  DatasetParentLink.parent_dataset_version_id
               chosen by choose_parent_version  ◄── a parent-version fix,
                                                    if one applies (16b)
  solve:     parent_of reads the link's version, as since R3
```

So `parent_of` is unchanged from R3 apart from the `allow_retracted` rename: the
link's version is used, and checked against `allow_retracted`.

**One consequence to know about.** A dataset can be both a leaf's own dataset and
another leaf's parent: piControl `tas` asked for directly, and reached as the control
of historical `tas`. A pin applies to the first and not the second, so one solve can
use two versions of it. The solve adds a note when this happens ("piControl tas
#4821: v20191112 as pinned for `tas`, v20200630 as the parent of historical, from its
link"). See [V11](#decisions).

## `VersionFilter` becomes `allow_retracted`

The PLAN puts this in step 17. **Decided: do it here** ([V6](#decisions)),
because pins are the first thing which has to interact with the filter, and
designing pins against a three-way enum which is about to be deleted means doing it
twice.

| Today | After step 16 |
|---|---|
| `versions=VersionFilter.ANY` | `allow_retracted=True` |
| `versions=VersionFilter.NOT_RETRACTED` (default) | `allow_retracted=False` (default) |
| `versions=VersionFilter.LATEST_NOT_RETRACTED` | deleted. Nothing outside tests uses it (checked, here and in `CMIP-Output-Tracking`). "Prefer the latest" becomes a ranking in step 17 |

The same rename on `find_datasets`, `enrich_by_query`, `plan_downloads_by_query`,
`download_by_query`, `Catalogue.find` and `Catalogue.parent_of`. `ParentStatus`'s
`NO_USABLE_VERSION` wording changes with it.

## Two things the measurements turned up

**1. Index nodes disagree about retraction, and the last one saved wins.**
Of 1,667 CMIP6 datasets measured, 146 have a version which one node says is
retracted and another says is not. `results_to_database` overwrites
`DatasetVersion.retracted` with each document it saves, so whether a pinned version
"is retracted" depends on which node's document was saved last.

```text
  v20190928 on node A: retracted=True
  v20190928 on node B: retracted=False
                                          saved A then B → stored False → pin works
                                          saved B then A → stored True  → pin fails
```

Decided: retraction is sticky. A version is retracted if **any** document says so,
and a later "not retracted" never clears it, since ESGF does not un-retract. That is
a change to ingestion, not to pinning, so it is **its own small PR**, planned straight
before 16 (any time is fine). Which node is right cannot be known, so beyond being
sticky, disagreement is only reported: the PR logs a warning when a saved document
disagrees with the stored flag, naming both. (Nothing records retraction per node
today; `search_health.py` summarises hosts, not their answers.)

**2. "Newest" is chosen by sorting version strings, which is wrong for CMIP5.**
`find_datasets` orders by `DatasetVersion.version` descending, as text. CEDA labels
some CMIP5 versions `1`, `2` and `4` where NCI uses dates for the same data, and as
text `"4"` sorts above `"20120727"`. Of 347 CMIP5 Amon tas datasets (historical and
rcp85), 35 have both kinds of string.

Decided fix, in this PR since it is in `find`: dates (8 digits) rank above
anything else, then descending within each kind ([V9](#decisions)). As good as
ordering strings can do; step 17's `version_rank` lets a user order otherwise.

## What changes where

| File | Change |
|---|---|
| `requirements/dataset_ref.py` (new) | `DatasetRef` (id, filters, both; shape checked when built: at least one; filter names are `Dataset` columns) and its resolve errors; shared with step 18 |
| `requirements/catalogue.py` | `VersionFilter` deleted; `Catalogue.find(..., allow_retracted=, version_pins=, one_version_only=)`; `Catalogue.resolve(ref) -> dataset id`; `parent_of(..., allow_retracted=)` only, unchanged otherwise; `InMemoryCatalogue` applies pins by dataset id; `passes_version_filter` replaced |
| `requirements/tree.py` | `Requirement.versions` → `allow_retracted: bool`; new `version_pins: tuple[VersionPin, ...]`, versions normalised (no `v`); `one_version_only: bool`; `requirement()` gains all three; `Requirement.with_version_pins` |
| `requirements/solve.py` | resolves pins first (errors before any find); lookup keys carry `allow_retracted`; explanation for a pinned dataset not found; unused-pins note; pinned-leaf-also-a-parent note; `ambiguous` for several versions under `one_version_only`; `SolveResult.version_pins()` |
| `db/database_catalogue.py` | `version_clause` → a retracted clause; pins applied in `_newest_per_dataset` (rename: `_version_per_dataset`); version ordering fixed; `resolve` as a query on `Dataset` |
| `db/*` by-query helpers | `versions=` → `allow_retracted=`, plus `version_pins=` and `one_version_only=`; `find_datasets` returns `FoundDatasets(entries, ambiguous)`; the helpers skip and report the ambiguous |
| `search/search/planning.py` and the by-query helpers | docstrings: "why there is no version argument" (V3) |
| tests | every `versions=` use (56 across `src`, `tests` and `scripts`), renamed; `test_search_to_solve_recorded.py`'s two retraction tests re-read, as `catalogue.py` asks |

Sticky retraction (`db/results_to_database.py`) is the separate small PR before this
one.

## Tests

`test_pinned_version_found_when_not_latest`,
`test_pinned_version_absent_is_unsatisfied_naming_the_pin`,
`test_pinned_retracted_version_fails_with_reason`,
`test_pinned_retracted_version_used_with_allow_retracted`,
`test_pin_applies_to_a_sibling`, `test_pin_never_applies_to_a_parent`,
`test_pinned_leaf_also_a_parent_is_noted`,
`test_dataset_ref_by_id`, `test_dataset_ref_by_filters`,
`test_dataset_ref_filters_matching_none_or_several_raise`,
`test_dataset_ref_id_failing_its_filters_raises`,
`test_two_pins_for_one_dataset_raise`,
`test_one_version_only_reports_ambiguous`,
`test_one_version_only_lists_ambiguous_from_find_datasets`,
`test_by_query_helpers_skip_and_report_ambiguous`,
`test_pin_accepts_leading_v`, `test_unused_pin_is_noted`,
`test_version_pins_round_trip_from_a_solve`,
`test_cmip5_date_version_beats_short_version`,
and the requirement hash test showing pins are part of identity.

## Not in this PR

- Ranking versions, and "prefer the latest" as a ranking: step 17.
- Sending pins to a search: never (V3).
- A cut-off date: never (V8).
- Pinning a parent: never in a requirement; `ParentVersionFix` instead, in 16b (V11, V13).
- Pinning by a facet pattern ("every ACCESS model at v2019*").

## Decisions

Answered on the `-zn` branch, 2026-12-17.

| | Question | Decided |
|---|---|---|
| V1 | Where the pin is written | C only, per dataset on the requirement, with a docstring example of `version_pins()` |
| V2 | Raw queries get pins? | Yes |
| V3 | Send pins to the search? | No, and never: the reasons go into the search docstrings |
| V4 | A pin nothing found | A note |
| V5 | Can another dataset take an unusable pinned dataset's place? | Yes, with the unused pin visible on the result |
| V6 | `allow_retracted` in 16 | Yes |
| V7 | Sticky retraction | Yes, its own small PR, timing free |
| V8 | Cut-off date | Never |
| V9 | Fix version ordering here | Yes |
| V10 | CMIP5 key | Gone: datasets are named by `DatasetRef` ([X1](steps-15b-to-18.md#decisions)) |
| V11 | Pins and parents | Pins never reach parents; a parent's version changes only through a fix in the database |
| V12 | `one_version_only` | Compile a list of ambiguous datasets, never an error that stops the process (in a solve and from `find_datasets`) |
| V13 | When the parent-version fix is built | 16b, a small PR straight after 16: `ParentVersionFix` (child version, parent version, why), consulted by `choose_parent_version` when `find_parents_by_id` records a link. Kept out of 16 so 16 stays about pins |

## Questions

None open for step 16.
