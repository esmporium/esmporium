# Step 18: `Aux`, cell areas and land/sea fractions

**As built** in [#102](https://github.com/esmporium/esmporium/pull/102) (18a), [#103](https://github.com/esmporium/esmporium/pull/103) (18b) and 18c. One change decided before the build: aux rankings take the data version too (`AuxRanker.rank(data, candidates)`), since "closest" means closest to it.

Revised 2026-12-17 after review on the `-zn` branch. The first draft had a fixed
"ladder" of named levels and a `widest` setting on `Aux`; both are gone. The answers
behind each change are in [Decisions](#decisions).

## Why

A global mean or total needs to know how big each grid cell is, and for a land or
sea variable how much of each cell is land or sea:

| Data | `cell_methods` | Needs | |
|---|---|---|---|
| `tas`, `rlut`, ... (atmosphere) | `area: time: mean` | `areacella` | to weight a global mean |
| `nbp`, `cLand`, ... (land) | `area: mean where land` | `sftlf` + `areacella` | the flux is per m² **of land** |
| `fgco2`, `hfds` (ocean) | `area: mean where sea` | `sftof` + `areacello` | per m² **of sea** |
| `siconc` (sea ice) | | `areacello` (+ `sftof`) | |
| `fCLandToOcean` | | `areacellr` | river grid |

These are mostly **fixed fields** (`fx` / `Ofx`): published once per simulation, with
no time axis. Not always: CMIP7 has 23 monthly `areacello` datasets. The use cases
name the aux variable explicitly; there is no built-in mapping from "land variable"
to `sftlf`.

Words used throughout:

- **a data version**: a version of a dataset the solve chose, e.g. UKESM1-0-LL
  1pctCO2 `nbp` v20190627, or its piControl `nbp` found as its control. Links are
  recorded per *version*, as parent links are, because what a link records is a
  choice made when that version was looked at;
- **its aux**: the aux dataset *version* linked to it for one aux variable, e.g.
  UKESM1-0-LL piControl `sftlf` v20190705.

## The design in one picture

Two separate moments, as for parents:

```text
  LINK TIME (find_aux_by_id, once)              SOLVE TIME (every solve)
  ─────────────────────────────────             ──────────────────────────────
  for each data version and aux variable:       for each data version:
    search ESGF narrowly                          read its link for `sftlf`
    candidates: every aux version found             none recorded → NEEDS_FIND_AUX
    a LINKER decides which one, if any:             NONE_FOUND    → missing aux
      SameRun()            built in                 FOUND         → its aux
      SameModelGrid()      built in, default      required? → unsatisfied / a note
      your own             injected
    record ONE link (or NONE_FOUND)
```

**At link time** the question is "which aux version goes with this data version?",
and the answer is decided by a linker, which can be injected. **At solve time** the
question is only "is there a linked aux, or isn't there?". **A requirement cannot say
where an aux may come from**: no ladder, no `widest`, no "same run only". That is
decided once, in the database, by the linker.

## Your three modes

Two of the three are chosen **when linking**, not in the requirement:

| Mode | What you said | Where it is decided |
|---|---|---|
| 1. Aux per run | "aux for each dataset, from its own run" | link time: `find_aux_by_id(..., linker=SameRun())` |
| 2. Aux per model, one to many | "any aux for the model will do" | link time: `find_aux_by_id(...)` (`SameModelGrid()`, the default) |
| 3. Aux if any, fine if none | "carry on without it, e.g. cos(latitude), and tell me" | the requirement: `Aux("areacella", required=False)` |

The requirement says only *which* aux variable and whether it is `required`:
`Aux("sftlf", required=True)` reads the same in modes 1 and 2, and the answer differs
because the links differ.

Worked on one group, UKESM1-0-LL r1i1p1f1, `nbp` needing `sftlf`. UKESM1-0-LL
published `sftlf` for piControl only. The requirement is `Aux("sftlf", required=True)`
throughout:

```text
  mode 1: find_aux_by_id(..., linker=SameRun()) records:
    nbp 1pctCO2   r1i1p1f1 gn v20190627  ──►  NONE_FOUND
    nbp piControl r1i1p1f1 gn v20190827  ──►  sftlf piControl r1i1p1f1 gn v20190705
    solve → unsatisfied: "no sftlf linked for UKESM1-0-LL 1pctCO2 r1i1p1f1 gn
            (linked by SameRun)"

  mode 2: find_aux_by_id(...) (SameModelGrid) records:
    nbp 1pctCO2   r1i1p1f1 gn v20190627  ──►  sftlf piControl r1i1p1f1 gn v20190705
    nbp piControl r1i1p1f1 gn v20190827  ──►  sftlf piControl r1i1p1f1 gn v20190705
                                              (one aux version serving both)
    solve → satisfied, explanation: "nbp's sftlf is piControl r1i1p1f1's"

  mode 3: Aux("areacella", required=False), for a model with no areacella anywhere
          (11% of CMIP6 tas data, measured): NONE_FOUND under either linker
    solve → satisfied, listed in result.missing_aux: "no areacella for <model> gn"
```

Two things hold in every mode:

- **The question is asked once per data version** (the one filling the leaf's role and
  each member of its lineage). In mode 2 the *answer* is often the same aux version
  for many of them.
- **Mode 3 is not "aux for at least one dataset in the group".** A data version with
  no aux is listed on its own, even if others in the group have aux.

## What the archive actually does (measured 2026-12-17)

Full numbers and method in [ground-truth.md](esgf-measurements-2026-12.md#aux). The short version:

**1. Aux is published at very different granularities.**

```text
  per experiment AND variant   EC-Earth3, CanESM5, ...   every run has its own
  per experiment               most models                r1i1p1f1 only, reused by r2, r3...
  once per model               UKESM1-0-LL, GISS-E2-1-G   piControl only, nothing for
                                                          historical, ssp585, 1pctCO2...
  per experiment, r0i0p0       all of CMIP5               fx has no realisation at all
```

**2. So a strict match ("same model, grid, experiment and variant") finds aux for
only about half the data.** For CMIP6 data in 13 common experiments, the closest
candidate each dataset has:

| Data → aux | same exp + variant | same exp, other variant | other exp, same variant | other exp, same physics | other physics | other grid only | none at all |
|---|---|---|---|---|---|---|---|
| `tas` → `areacella` | 51% | 16% | 6% | 17% | 0.2% | 0% | 11% |
| `nbp` → `sftlf` | 59% | 8% | 5% | 14% | 0.1% | 0% | 13% |
| `fgco2` → `areacello` | 67% | 7% | 4% | 6% | 0% | 7% | 9% |
| `fgco2` → `sftof` | 52% | 8% | 3% | 5% | 0% | 11% | 20% |
| `hfds` → `sftof` | 42% | 7% | 3% | 16% | 0% | 7% | 26% |
| `siconc` → `areacello` | 61% | 13% | 4% | 11% | 0.3% | 3% | 8% |

(Each row adds up to 100%, give or take rounding. "Other grid only" is a match on
model alone and is **not usable**: it is regridded ocean data with aux only on the
native grid. So for ocean data the real "none" is the last two columns together.)

In the new design the first column is what `SameRun()` accepts; the first five
columns are what `SameModelGrid()` accepts.

**3. `sftof` is much rarer than `areacello`**: 48 models publish it, against 78 for
`areacello`. Counting "other grid only" as none, requiring `sftof` leaves 31% of
`fgco2` and 33% of `hfds` datasets without aux, against 16% and 14% if only
`areacello` were required.

**4. Institution is not reliable.** E3SM-1-0 runs published by `UCSB` have their aux
under `E3SM-Project`; UKESM1-0-LL runs published by `NIMS-KMA` have theirs under
`MOHC`. No built-in linker requires it.

**5. Among the closest candidates there is often more than one**, but they are
copies: other variants of the same experiment (344 cases for `tas` → `sftlf`), or
other experiments with the same variant (87) or physics (147). A further 58 "ties" at
the closest level are one dataset with two versions both flagged `latest` (NorCPM1).

**6. Geography can differ between experiments.** NESM3's only `sftlf` is in
`lig127k` (the last interglacial). Paleo experiments like `lgm` have a different
land-sea mask, so "any experiment" can reach an aux that does not describe the run.
One model affected in what was measured. Not special-cased: a user who cares injects
a linker or ranker that excludes such experiments ([A7](#decisions)).

**7. File headers name the variable, never the dataset.** Checked in a CMIP5, a
CMIP6 and a CMIP7 file: `tas:cell_measures = "area: areacella"` and (CMIP6/7)
`:external_variables = "areacella"`. Nothing says *which* areacella. And fractions
are never in `cell_measures`: `nbp` says `area: mean where land` in `cell_methods`,
naming no variable at all.

## Why links need our own rule (finding 7)

The PLAN's note asks to drop `via="match"`: "if there isn't a link, fail the solve
and tell the user that they need to enrich this dataset to add the auxiliary links".
That is the shape, with one correction to what a link is:

```text
  what we hoped:   header says "areacella is file X"   → link, no rule needed
  what is true:    header says "areacella"             → still have to pick
                                                         which areacella version
                   header says nothing for sftlf       → the user names it
```

So a link is **a linker's answer, recorded once**, exactly as a parent link is the
parent matchers' answer recorded once. It is the same pattern as ancestry:

```text
   PARENTS (steps 10, 11)                    AUX (steps 18a, 18b)
   ──────────────────────                    ────────────────────
   find_parents_by_id(ids)                   find_aux_by_id(ids, variables, linker=)
     reads headers, searches ESGF,             searches ESGF narrowly,
     runs parent matchers,                     runs the linker,
     records DatasetParentLink                 records DatasetVersionAuxLink
     (parent dataset VERSION)                  (aux dataset VERSION)
   solve reads the link                      solve reads the link
   not looked yet → NEEDS_FIND_PARENTS       not looked yet → NEEDS_FIND_AUX
   result.find_parents_by_id_inputs          result.find_aux_by_id_inputs
   ParentFix                                 AuxFix (18c)
```

Neither is enrichment; see [index.md](steps-15b-to-18.md#enrichment-and-links-are-different-things).

The loop a user runs is the one they already run for parents:

```text
   search(requirement)
        │
        ▼
   solve ──► couldnt_answer: NEEDS_FIND_AUX, with find_aux_by_id_inputs
        │                         │
        │                         ▼
        │            find_aux_by_id(engine, result.find_aux_by_id_inputs)
        │               one narrow search per (project, model, grid, aux variable),
        │               then the linker, then one link per data version
        │                         │
        ◄─────────────────────────┘
        ▼
   solve ──► satisfied, with nbp.sftlf, control.nbp.sftlf, ...
```

## Linkers

A linker is handed one data version and every candidate aux version the narrow search
found (same project, model, grid label and aux variable, any experiment, variant or
frequency), and says which one to link, if any:

```python
class AuxLinker(Protocol):
    def link(
        self, data: CatalogueEntry, candidates: Sequence[CatalogueEntry]
    ) -> AuxLinkDecision: ...      # one candidate + why, or none + why

    def describe(self) -> str: ...  # recorded on the link, for explanations
```

Stored and passed exactly like step 17's rankers: a pydantic model, by import path,
so a user's own linker is a class in their own package. ("Code changed, hash did not"
applies, as for rankers.)

Two are built in. Each **accepts** some candidates, and **by default chooses nothing
itself**: one accepted candidate is linked; two or more are recorded as `AMBIGUOUS`,
naming them ([A17, A18](#decisions)). The user decides how ties are broken, by handing
the linker a ranking (step 17's `Ranker` protocol):

```text
  SameRun()
    accepts:  same model, grid, experiment, variant
              (CMIP5: same model, experiment, physics index; fx is r0i0pN)

  SameModelGrid()                                          ← the default linker
    accepts:  same model and grid label; anything else may differ
              (variant, physics, institution, experiment, frequency)
              (CMIP5 has no grid label: same model)

  SameRun()        rank=() by default
  SameModelGrid()  rank=(*CLOSEST_FIRST, *FIXED_FIRST, *NEWEST_VERSION) by default

  rank=()     → 1 accepted: linked   2+ accepted: AMBIGUOUS
  rank=(...)  → ranked, linked if one is best, AMBIGUOUS if still tied
```

Ready-made rankings (`SameModelGrid()` applies all three, in this order, unless given
another `rank`):

```text
  CLOSEST_FIRST     same experiment and variant, then same experiment, then same
                    variant, then same physics index (the old ladder, as a ranking)
  NEWEST_VERSION    newest of one aux dataset's versions
  FIXED_FIRST       fx before time-varying (when a run publishes both)
```

```python
find_aux_by_id(engine, inputs)                                   # SameModelGrid(), default ranking
find_aux_by_id(engine, inputs, linker=SameModelGrid(rank=()))    # no ranking
find_aux_by_id(engine, inputs, linker=SameRun(rank=NEWEST_VERSION))
find_aux_by_id(engine, inputs, linker=SameModelGrid(rank=(
    NotPaleo(),                                                  # a user's Ranker
    *CLOSEST_FIRST, *NEWEST_VERSION,
)))
find_aux_by_id(engine, inputs, linker=MyLinker(...))             # fully your own
```

**What "the linker doesn't choose" costs, measured** (finding 5): with no ranking,
every data version whose accepted candidates are copies is `AMBIGUOUS`. For `tas` →
`areacella` under `SameModelGrid()` that is roughly a quarter of datasets, and under
`SameRun()` every aux dataset with two non-retracted versions (e.g. NorCPM1's two
`latest` versions). So `SameModelGrid()` ranks by default (closest run, then fixed
fields, then newest version); a tie left after that is reported as `ambiguous`, and
the user re-links with the ranking they want. `SameRun()` still ranks nothing by
default.

**One link per data version and aux variable** (unique in the table). A database
holds one linking policy at a time ([A20](#decisions)): re-running `find_aux_by_id`
with another linker skips versions already linked, unless `relink=True`, which
replaces them. `AMBIGUOUS` and `NONE_FOUND` links are replaced by any later run, since
they are what a user re-links to fix.

## In a requirement

```python
land = lambda variable: leaf(Query(variable=variable), variable).with_aux(
    Aux(variable="sftlf", required=True),
    Aux(variable="areacella", required=False),
)

requirement(
    name="tcre-1pct",
    tree=all_of(atmos("tas"), ocean("fgco2"), land("nbp"))
        .where(Query(experiment="1pctCO2"))
        .with_lineage(TO_CONTROL)
        .with_constraints(CONTROL_COVERS),
    group_by=("model", "variant_label"),
    where=MONTHLY,
)
```

`Aux` fields:

| Field | Meaning | Default |
|---|---|---|
| `variable` | the aux variable, named explicitly | required |
| `role` | what it is filed under, below the leaf | the variable |
| `required` | no linked aux → the leaf is unsatisfied (`True`), or satisfied and listed in `missing_aux` (`False`) | required, no default |
| `for_lineage` | whether each lineage member needs its own | `True` |

Nothing on `Aux` says where the aux may come from: that is the linker's job, at link
time.

### Roles

An aux role sits **below** the role it belongs to:

```text
  nbp                     the 1pctCO2 nbp version
  nbp.sftlf               its land fraction
  nbp.areacella           its cell area (if found)
  control.nbp             the piControl nbp version
  control.nbp.sftlf       piControl's land fraction
```

Often `nbp.sftlf` and `control.nbp.sftlf` are the **same** aux version (one to many).
That is fine: roles map to entries, and `download_by_id_inputs` already de-duplicates
by version.

### What a solve says

| The link says | `required=True` | `required=False` |
|---|---|---|
| nobody has looked yet | `couldnt_answer`, `NEEDS_FIND_AUX`, inputs for `find_aux_by_id` | the same: "absent" would be a guess (the rule step 13 set for `optional`) |
| `FOUND` | role filled; explanation names where it came from when not the same run ("from piControl r1i1p1f1") | the same |
| `FOUND`, but that aux version is retracted (`allow_retracted=False`) | unsatisfied, naming the version and saying to re-link | satisfied, in `missing_aux` |
| `NONE_FOUND` | unsatisfied: "no sftlf linked for UKESM1-0-LL 1pctCO2 r1i1p1f1 gn", naming the linker that looked | satisfied, in `missing_aux`: the mode-3 case |
| `AMBIGUOUS` | `ambiguous`, naming the tied candidates and suggesting a ranking to re-link with | the same |

Step 16's version pins and step 17's `version_rank` do **not** apply to aux: the link
names the version ([A8](#decisions)). `allow_retracted` is applied as a check on the
linked version, as `parent_of` does for parents since R3.

`SolveResult.missing_aux` lists, per group, each data version without aux: its role,
the aux variable, and why (none found by which linker, or the linked version is
retracted)
([A9](#decisions)). The same is in the notes, in words.

## The PR split

### 18a: aux links in the database

The data half, with no requirement change, as step 10 was for ancestry.

- `db/schema.py`: `DatasetVersionAuxLink`: `dataset_version_id`, `aux_variable`,
  `status` (`FOUND`, `NONE_FOUND`, `AMBIGUOUS`), `aux_dataset_version_id` (nullable),
  `linker` (its stored form, import path and fields), `basis` (the linker's words,
  for explanations), `candidates` (how many were accepted), `source` (`LINKER` now,
  `FIX` in 18c), `recorded_at`. **Unique on `(dataset_version_id, aux_variable)`**,
  so two aux versions can never be linked for one variable. Plus a migration.
- `NONE_FOUND` is recorded too, so "looked, nothing" is not confused with "never
  looked", as `ParentStatus` does for parents.
- `requirements/aux_linking.py` (new, beside `sibling_matching.py`): `AuxLinker`
  protocol, `AuxLinkDecision`, `SameRun`, `SameModelGrid`, and the rankings
  `CLOSEST_FIRST`, `NEWEST_VERSION`, `FIXED_FIRST`,
  reusing the physics-index readers from `sibling_matching.py` and step 17's
  `Ranker`.
- `db/aux_to_database.py` (new): `find_aux_by_id(engine, inputs, *, selector,
  executors, linker=SameModelGrid(), relink=False)`: group the inputs by `(project,
  model, grid_label, aux variable)`, search ESGF once per group with only those
  facets (no frequency, [A11](#decisions)), save the results as ordinary datasets,
  run the linker, record one link per input.
- `scripts/find_aux_demo.py`: UKESM1-0-LL historical `tas` → `areacella` from
  piControl; EC-Earth3 linked to its own run; the same inputs with `SameRun()`
  showing UKESM1-0-LL's `NONE_FOUND`; an ocean `gr` dataset finding nothing.

### 18b: `Aux` in requirements

- `requirements/relations.py`: `Aux`.
- `requirements/tree.py`: `Leaf.aux`, `.with_aux()` (pushes down like
  `with_constraints`, adding), aux role paths in `role_paths` and `walk_leaves`,
  duplicate-aux-role detection.
- `requirements/catalogue.py`: `Catalogue.aux_of(entry, variable, *, allow_retracted)
  -> AuxLookup` (status, entry, basis, candidates), `InMemoryCatalogue.aux_links`.
- `db/database_catalogue.py`: `aux_of` reads the link and loads the linked version.
- `requirements/solve.py`: `_eval_aux` after the lineage and before the constraints;
  `ExplanationStatusNotOk.NEEDS_FIND_AUX`; `SolveResult.find_aux_by_id_inputs`;
  `SolveResult.missing_aux`; aux versions in `download_by_id_inputs`, never in
  `enrich_by_id_inputs`.
- `search/search/planning.py`: unchanged; the TODO there about aux queries is resolved
  by this design (aux is found by the walk, not by the requirement's search).
- `tests/unit/requirements/use_cases.py`: the `atmos` / `land` / `ocean` helpers get
  real `Aux` lists; 04, 06, 07, 08 and 16 move to them from plain leaves; 13 and 19
  gain theirs. All use cases build and solve. Whether `ocean()` requires `sftof` does
  not matter for the demos ([A12](#decisions)); it stays `required=False` until the
  OMIP papers are checked.

### 18c: aux fixes

As for parents, a correction lives in the database's path, not in a requirement:

```python
AuxFix(
    data=DatasetRef(model="NESM3", grid_label="gn", ...),   # step 16's helper; may
                                                            # match many datasets
    variable="sftlf",
    aux=DatasetRef(id=9312), aux_version="20190812",
    why="lig127k's land mask differs; piControl's sftlf from the modelling centre",
)
```

`find_aux_by_id` applies fixes before the linker and records the link with
`source=FIX` and the fix's `why` as its basis. Unlike a pin's `DatasetRef`, an
`AuxFix`'s `data` may match many datasets (a whole model), since fixes are usually
"every run of this model". Its `aux` must match exactly one.

## What changes where

| File | 18a | 18b | 18c |
|---|---|---|---|
| `db/schema.py` + migration | `DatasetVersionAuxLink` | | |
| `requirements/aux_linking.py` (new) | linkers | | |
| `db/aux_to_database.py` (new) | `find_aux_by_id` | | applies `AuxFix` |
| `fixes/aux.py` (new) | | | `AuxFix`, `AUX_FIXES` |
| `requirements/relations.py` | | `Aux` | |
| `requirements/tree.py` | | `Leaf.aux`, `with_aux`, roles | |
| `requirements/catalogue.py` | | `aux_of`, `AuxLookup` | |
| `db/database_catalogue.py` | | `aux_of` | |
| `requirements/solve.py` | | `_eval_aux`, `NEEDS_FIND_AUX`, inputs, `missing_aux` | |
| `tests/unit/requirements/use_cases.py` | | helpers, 04 06 07 08 13 16 19 | |
| `scripts/` | `find_aux_demo.py` | a use-case demo end to end | |

## Tests

18a: `test_same_run_links_its_own_run`, `test_same_run_none_found_for_another_run`,
`test_same_model_grid_falls_back_to_another_experiment`,
`test_same_model_grid_never_crosses_grid`, `test_same_model_grid_crosses_physics_when_it_must`,
`test_linkers_ignore_institution`, `test_cmip5_fx_r0i0p_links`,
`test_no_rank_two_candidates_recorded_ambiguous`, `test_rank_tie_recorded_ambiguous`,
`test_closest_first_prefers_its_own_run`, `test_relink_replaces_ambiguous`,
`test_injected_linker_round_trips`, `test_fixed_first_prefers_fx`,
`test_none_found_is_recorded`, `test_already_linked_inputs_are_skipped`,
`test_relink_replaces`, `test_one_link_per_version_and_variable`,
`test_one_search_per_model_grid_variable`, `test_search_sends_no_frequency`, and a
live test (`SearchESGF` mark) for UKESM1-0-LL.

18b: `test_aux_via_link`, `test_fractions_are_named_not_linked_from_headers`,
`test_land_and_ocean_fractions`, `test_missing_required_aux`,
`test_optional_aux_missing_listed_in_missing_aux`,
`test_aux_not_looked_for_is_couldnt_answer_even_when_optional`,
`test_none_found_names_the_linker`,
`test_retracted_linked_aux`, `test_ambiguous_link_is_ambiguous`,
`test_aux_for_lineage_members`, `test_aux_only_for_the_anchor_when_for_lineage_false`,
`test_one_aux_serves_many_roles`, `test_aux_role_defaults_to_variable`,
`test_duplicate_aux_roles`, `test_pins_do_not_reach_aux`,
`test_aux_in_download_inputs_not_enrich_inputs`.

18c: `test_aux_fix_applied_before_linker`, `test_aux_fix_recorded_with_why`,
`test_aux_fix_aux_ref_must_match_one`.

The PLAN's `test_fx_not_matched_by_default`, `test_fx_matched_with_opt_in_fallback`
and `test_aux_needs_at_least_one_match_level` go, with `via="match"` and
`MatchLevels`.

## Not in this step

- `via="match"`, `MatchLevels`, named ladder levels and `widest`.
- Aux from the requirement's own search (`to_search_plan` emitting aux queries):
  replaced by the narrow walk.
- Inferring which aux a variable needs (from `cell_measures`, or CMIP7's `area_label`).
  The user names it; helpers can come later.
- Version pins and `version_rank` on aux.
- Checking the named aux against the data's `cell_measures` attribute: dropped
  ([A19](#decisions)). It assumes more about what files publish than we can
  guarantee.

## Decisions

Answered on the `-zn` branch, 2026-12-17.

| | Question | Decided |
|---|---|---|
| A1 | Link-only, built like ancestry | Yes |
| A2 | 18a then 18b (then 18c) | Yes; 18c is now planned too |
| A3 | `required` has no default | Yes |
| A4 | Aux not in the requirement's search | Yes, for now |
| A5 | Default `widest` | Gone: no `widest`. Linking is decided by an injectable linker in `find_aux_by_id`; built-ins `SameRun` and `SameModelGrid` |
| A6 | Ties | Settled only by a ranking the user hands the linker; otherwise recorded `AMBIGUOUS` (A17) |
| A7 | Paleo geography | Nothing special; a user's linker or ranker decides |
| A8 | Link to the dataset or its version? | The **version**, as for parents; pins and `version_rank` do not apply to aux |
| A9 | Structured list of what lacks aux | Yes, `SolveResult.missing_aux` |
| A10 | Aux for lineage members | Every member |
| A11 | Fixed fields only? | No: search with no frequency, so monthly `areacello` are found |
| A12 | `sftof` required for ocean? | Not decided; doesn't matter for the demos; check the OMIP papers before real use |
| A13 | Physics index required? | Not by `SameModelGrid` (preferred by its ranking); injectable |
| A14 | CMIP5 ladder | Covered by the two built-in linkers |
| A15 | Retire `via`, `match`, `MatchLevels` | Yes |
| A17 | A tie left after ranking | `AMBIGUOUS`: the linker doesn't choose, the user does |
| A18 | Fixed field or time-varying, and ties in general | Built-in linkers choose nothing by default (`rank=()`): any tie is `AMBIGUOUS`. `FIXED_FIRST`, `CLOSEST_FIRST` and `NEWEST_VERSION` are offered, never applied unless passed |
| A19 | The `cell_measures` check | Dropped: too many assumptions about the data |
| A20 | One linking policy per database | Yes |

## Questions

None open for step 18.
