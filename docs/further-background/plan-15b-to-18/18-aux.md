# Step 18: `Aux`, cell areas and land/sea fractions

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

These are **fixed fields** (`fx` / `Ofx`): published once per simulation, with no
time axis. The use cases name them explicitly; there is no built-in mapping from
"land variable" to `sftlf`.

Two words are used throughout this doc:

- **the chosen dataset**: a dataset the solve picked to fill a role, e.g. the
  UKESM1-0-LL 1pctCO2 `nbp` dataset, or its piControl `nbp` found as its control;
- **its aux**: the fixed-field dataset that goes with it, e.g. a UKESM1-0-LL `sftlf`.

What you asked for comes in three modes:

1. **Aux per dataset.** Each chosen dataset needs aux published *for that run*: the
   same experiment and variant. An aux from another run of the model will not do.
   [we should be talking about dataset versions, rather than dataset if we're being very precise, but I assume the thinking is the same]
2. **Aux per model.** Any aux the model published will do, so one aux can serve many
   chosen datasets: UKESM1-0-LL's single `sftlf`, in piControl, serves its 1pctCO2,
   historical and ssp585 runs alike. "Any aux of the model" still means the same
   grid and the same physics index, since an aux on another grid describes different
   cells (see the ladder below).
3. **Aux if there is any, fine if there is none.** Use aux where it exists (found per
   dataset or per model), and where a model has none at all, carry on and say so. For
   a global mean the analysis can then fall back to weighting by cos(latitude)
   instead of `areacella`, and the note tells you which datasets that applies to.

These are two settings on `Aux`, combined:

- **`widest`**: how far from the chosen dataset an aux may be found:
  `"same_run"` (mode 1) or `"same_model"` (mode 2). The levels in between are on the
  ladder below.
- **`required`**: whether a chosen dataset with no aux within `widest` makes its leaf
  unsatisfied (`True`, modes 1 and 2), or is used without aux and noted (`False`,
  mode 3).

Worked on one group, UKESM1-0-LL r1i1p1f1, `nbp` needing `sftlf`. UKESM1-0-LL
published `sftlf` for piControl only:

```text
  chosen datasets in the group                 aux found
  ────────────────────────────                 ─────────
  nbp          1pctCO2   r1i1p1f1 gn   ──►   sftlf piControl r1i1p1f1 gn  (another run)
  control.nbp  piControl r1i1p1f1 gn   ──►   sftlf piControl r1i1p1f1 gn  (its own run)

  mode 1  Aux("sftlf", widest="same_run", required=True)
          control.nbp has its own aux ✔, nbp (1pctCO2) has none for its run ✘
          → leaf unsatisfied: "no sftlf for UKESM1-0-LL 1pctCO2 r1i1p1f1 gn;
            the model has one, for piControl"

  mode 2  Aux("sftlf", widest="same_model", required=True)
          both get the piControl sftlf, one aux serving two chosen datasets ✔
          → satisfied, the explanation saying nbp's aux came from piControl

  mode 3  Aux("areacella", widest="same_model", required=False)
          for a model with no areacella anywhere (11% of CMIP6 tas data, measured):
          → satisfied without aux, note: "no areacella for <model>: weight by
            another means, e.g. cos(latitude)"
```

Two things hold in every mode:

- **The question is asked once per chosen dataset** (the one filling the leaf's role
  and, by default, each member of its lineage). In mode 2 the *answer* is often the
  same aux for many of them, but each one is asked.
- **Mode 3 is not "aux for at least one dataset in the group".** A chosen dataset with
  no aux is noted on its own, even if other chosen datasets in the group have aux.

Wherever this doc says a dataset "has" or "lacks" aux below, it means a chosen
dataset with or without an aux linked to it, within `widest`.

## What the archive actually does (measured 2026-12-17)

Full numbers and method in [ground-truth.md](ground-truth.md#aux). The short version:

**1. Aux is published at very different granularities.**

```text
  per experiment AND variant   EC-Earth3, CanESM5, ...   every run has its own
  per experiment               most models                r1i1p1f1 only, reused by r2, r3...
  once per model               UKESM1-0-LL, GISS-E2-1-G   piControl only, nothing for
                                                          historical, ssp585, 1pctCO2...
  per experiment, r0i0p0       all of CMIP5               fx has no realisation at all
```

**2. So a strict match ("same model, grid, experiment and variant") finds aux for
only about half the data.** Going narrow to broad, for CMIP6 data in 13 common
experiments, the level at which each dataset first finds its aux:

| Data → aux | same exp + variant | same exp, other variant | other exp, same variant | other exp, same physics | other physics | other grid only | none at all |
|---|---|---|---|---|---|---|---|
| `tas` → `areacella` | 51% | 16% | 6% | 17% | 0.2% | 0% | 11% |
| `nbp` → `sftlf` | 59% | 8% | 5% | 14% | 0.1% | 0% | 13% |
| `fgco2` → `areacello` | 67% | 7% | 4% | 6% | 0% | 7% | 9% |
| `fgco2` → `sftof` | 52% | 8% | 3% | 5% | 0% | 11% | 20% |
| `hfds` → `sftof` | 42% | 7% | 3% | 16% | 0% | 7% | 26% |
| `siconc` → `areacello` | 61% | 13% | 4% | 11% | 0.3% | 3% | 8% |

(Each row adds up to 100%, give or take rounding. "Same model and grid" holds in
every column except "other grid only", which is a match on model alone and is **not
usable**: it is regridded ocean data with aux only on the native grid. So for ocean
data the real "none" is the last two columns together.)

**3. `sftof` is much rarer than `areacello`**: 48 models publish it, against 78 for
`areacello`. Counting "other grid only" as none, requiring `sftof` leaves 31% of
`fgco2` and 33% of `hfds` datasets without aux, against 16% and 14% if only
`areacello` were required.

**4. Institution is not reliable.** E3SM-1-0 runs published by `UCSB` have their aux
under `E3SM-Project`; UKESM1-0-LL runs published by `NIMS-KMA` have theirs under
`MOHC`. Like `activity` for siblings, institution must never be required.

**5. At the level that matches, there is often more than one candidate**, but they
are copies: other variants of the same experiment (344 cases for `tas` → `sftlf`),
or other experiments with the same variant (87) or physics (147). A further 58 "ties"
at level 1 are one dataset with two versions both flagged `latest` (NorCPM1), which
is not a tie in esmporium: `find` keeps one version per dataset.

**6. One hazard: geography can differ between experiments.** NESM3's only `sftlf` is
in `lig127k` (the last interglacial). Paleo experiments like `lgm` have a different
land-sea mask, so a fallback "any experiment" can reach an aux that does not
describe the run. One model affected in what was measured. [we need to be able to provide more control than just 'any experiment' then]

**7. File headers name the variable, never the dataset.** Checked in a CMIP5, a
CMIP6 and a CMIP7 file: `tas:cell_measures = "area: areacella"` and (CMIP6/7)
`:external_variables = "areacella"`. Nothing says *which* areacella. And fractions
are never in `cell_measures`: `nbp` says `area: mean where land` in `cell_methods`,
naming no variable at all.

## The consequence of 7: a "link" still needs our own matching rule

The PLAN's note asks to drop `via="match"`: "if there isn't a link, fail the solve
and tell the user that they need to enrich this dataset to add the auxiliary links".
That is the recommended shape, with one correction to what a link is:

```text
  what we hoped:   header says "areacella is file X"   → link, no rule needed
  what is true:    header says "areacella"             → still have to pick
                                                         which areacella dataset
                   header says nothing for sftlf       → the user names it
```

So a link is **our matching rule's answer, recorded once**, exactly as a parent link
is the parent matchers' answer recorded once. That is a good thing: it is the same
pattern as ancestry, it is durable and inspectable, a fix can override it, and every
solve reads the same answer.

```text
   PARENTS (steps 10, 11)                    AUX (steps 18a, 18b)
   ──────────────────────                    ────────────────────
   find_parents_by_id(ids)                   find_aux_by_id(ids, variables)
     reads headers, searches ESGF,             searches ESGF narrowly,
     runs parent matchers,                     runs the aux ladder,
     records DatasetVersionParentInfo          records DatasetVersionAuxLink
   solve reads the link                      solve reads the link
   not looked yet → NEEDS_FIND_PARENTS       not looked yet → NEEDS_FIND_AUX
   result.find_parents_by_id_inputs          result.find_aux_by_id_inputs
   parent_fixes                              aux_fixes (18c)
```

The loop a user runs is then the one they already run for parents:

```text
   search(requirement)
        │
        ▼
   solve ──► couldnt_answer: NEEDS_FIND_AUX, with find_aux_by_id_inputs
        │                         │
        │                         ▼
        │            find_aux_by_id(engine, result.find_aux_by_id_inputs)
        │               one narrow search per (project, model, grid, variable),
        │               then the ladder, then a link per dataset
        │                         │
        ◄─────────────────────────┘
        ▼
   solve ──► satisfied, with nbp.sftlf, control.nbp.sftlf, ...
```

## The ladder

A per-project matcher, swappable, in the shape of `sibling_matching.py`: what must
always agree, then levels from narrow to broad. The first level with any candidate
wins.

```text
  CMIP6 and CMIP7
  always:  same model, same grid_label, same physics index
  never:   institution, activity (measured above)

    level 1   "same_run"          same experiment, same variant     ┐ mode 1
    level 2   "same_experiment"   same experiment, another variant  │
    level 3   "same_variant"      another experiment, same variant  │
    level 4   "same_model"        another experiment and variant    ┘ mode 2

  CMIP5 (fx is r0i0pN: no realisation, a physics index)
  always:  same model, same physics index
    level 1   "same_run"          same experiment (CMIP5 fx has no variant, so
                                  this is as close as it gets)
    level 4   "same_model"        another experiment
```

`widest` names one of these levels, and every level up to it is tried, narrowest
first. Mode 1 is `widest="same_run"`, mode 2 is `widest="same_model"`, and the two
in between are there for anyone who wants, say, "the same experiment, but any variant
of it".

Physics index is required at every level because a different physics configuration
can be a different grid or land mask. Measured cost: 0.1% to 0.3% of datasets only
had aux under another physics index.

**Ties within a level** (several copies, finding 5) are settled by a fixed order,
not reported as ambiguous: same forcing index first, then the lowest realisation and
initialisation numbers, then experiment name. Reporting them as ambiguous would make
a quarter of all datasets ambiguous over copies. The link records how many
candidates there were. See [A6](#questions).

[I don't love having named levels. I think that will be too rigid.
Ideally, we should be able to inject a function that can do the linking
based on whatever candidates we find.
We should definitely provide inbuilt linkers,
but the user should be able to inject their own too while using `find_aux_by_id`.

On the actual levels, I think we only actually need:

1. "same_run"
1. "same_model_grid" (can differ in variant including physics, institution etc. but has to have same grid and model; anything with same grid and model is assumed to be usable)

I don't know if anything else in between is actually that useful.
]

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
| `required` | no aux → the leaf is unsatisfied (`True`), or the leaf is satisfied with a note (`False`) | required, no default (A3) |
| `widest` | the broadest ladder level accepted: `"same_run"` (per dataset) to `"same_model"` (per model) | `"same_model"` (A5) | [alter this in line with the comments above. Also, this shouldn't be on `Aux`, it is only needed at enrichment time. At solve time, there is either a linked dataset with the required variable, or there isn't.]
| `for_lineage` | whether each lineage member needs its own | `True` |

### Roles

An aux role sits **below** the role it belongs to, so every dataset's aux is named
after that dataset:

```text
  nbp                     the 1pctCO2 nbp dataset
  nbp.sftlf               its land fraction
  nbp.areacella           its cell area (if found)
  control.nbp             the piControl nbp dataset
  control.nbp.sftlf       piControl's land fraction
```

Often `nbp.sftlf` and `control.nbp.sftlf` are the **same** aux dataset (one-to-many:
a model with one `sftlf`, in piControl, serves every run). That is fine: roles map to
entries, and `download_by_id_inputs` already de-duplicates by version.

### What a solve says

| The link says | `required=True` | `required=False` |
|---|---|---|
| nobody has looked yet | `couldnt_answer`, `NEEDS_FIND_AUX`, inputs to hand `find_aux_by_id` | the same: we do not know yet, so "absent" would be a guess (the rule step 13 set for `optional`) |
| found, within `widest` | role filled; explanation names the level when it is not `"same_run"` ("from piControl r1i1p1f1") | role filled, the same | [See above, solve shouldn't need any concept of widest. Either there is a linked aux dataset that matches, or there isn't]
| found, but only beyond `widest` | unsatisfied, naming what exists and how far it is | satisfied, note naming it | [See above]
| looked, none exists | unsatisfied: "no sftlf for UKESM1-0-LL gn anywhere" | satisfied, note: "no sftlf for ...", the mode-3 case (e.g. weight by cos(latitude) instead) |
| found, but that aux version is retracted / not the pinned one | unsatisfied, naming the version | satisfied, note |

"Tell me which datasets don't have it" is the notes, collected on the result as they
are today (`SolveResult` already gathers notes per group). See [A9](#questions) for
whether a structured list is wanted as well.

## The PR split

### 18a: aux links in the database

The data half, with no requirement change, as step 10 was for ancestry.

- `db/schema.py`: `DatasetVersionAuxLink`: `dataset_version_id`, `aux_variable`,
  `status` (`FOUND`, `NONE_FOUND`), `aux_dataset_id` (nullable), `level`, `basis`
  (words, for explanations), `candidates` (how many tied), `source` (`MATCH` now,
  `FIX` in 18c), `recorded_at`. Unique on `(dataset_version_id, aux_variable)`.
  Plus a migration.
- `NONE_FOUND` is recorded too, so "looked, nothing" is not confused with "never
  looked", which is what `ParentStatus` does for parents.
- `requirements/aux_matching.py` (beside `sibling_matching.py`): `AuxMatcher`
  protocol, `LadderAuxMatcher`, `AUX_MATCHERS_BY_PROJECT` for CMIP5, CMIP6,
  CMIP6Plus, CMIP7, reusing the physics-index readers from `sibling_matching.py`.
- `db/aux_to_database.py`: `find_aux_by_id(engine, inputs, *, selector, executors,
  aux_matchers=...)`: group the inputs by `(project, model, grid_label, variable)`,
  search ESGF once per group with only those facets plus the project's fixed-field
  interval, save the results as ordinary datasets, run the ladder, record one link
  per input. Already-linked inputs are skipped.
- `scripts/find_aux_demo.py`: UKESM1-0-LL historical `tas` → `areacella` from
  piControl; EC-Earth3 at level 1; an ocean `gr` dataset finding nothing.

### 18b: `Aux` in requirements

- `requirements/relations.py`: `Aux`.
- `requirements/tree.py`: `Leaf.aux`, `.with_aux()` (pushes down like
  `with_constraints`, adding), aux role paths in `role_paths` and `walk_leaves`,
  duplicate-aux-role detection.
- `requirements/catalogue.py`: `Catalogue.aux_of(entry, variable, ...) ->
  AuxLookup` (status, entry, level, basis), `InMemoryCatalogue.aux_links`.
- `db/database_catalogue.py`: `aux_of` reads the link, then `find`s the aux dataset's
  version, so step 16's pins and `allow_retracted` and step 17's `version_rank` apply
  to aux too. [Shouldn't need version_rank on aux: either there is a linked aux dataset version for the desired variable, or there isn't. We should never be able to link two dataset versions as auxilliary datasets for the same variable to a given dataset version]
- `requirements/solve.py`: `_eval_aux` after the lineage and before the constraints;
  `ExplanationStatusNotOk.NEEDS_FIND_AUX`; `SolveResult.find_aux_by_id_inputs`; aux
  versions in `download_by_id_inputs`, never in `enrich_by_id_inputs`.
  [For future, we need to be clearer about whether aux finding and parent finding come under the concept of enrichment or not, I may have got confused]
- `search/search/planning.py`: unchanged, and the TODO there about aux queries is
  resolved by this design (aux is found by the walk, not by the requirement's search).
- `tests/unit/requirements/use_cases.py`: the `atmos` / `land` / `ocean` helpers get
  their real `Aux` lists; 04, 06, 07, 08 and 16 move to them from plain leaves; 13
  and 19 gain theirs. All twenty use cases build and solve.

### 18c (later, not planned in detail)

- `aux_fixes`, keyed like sibling fixes: "for NESM3 `sftlf`, use piControl r1i1p1f1".
- A check of the user's named area variable against the data's `cell_measures`
  (already stored in `FileMetadataDoc` for enriched files), warning when an ocean
  variable is given `areacella`.
[Plan this now too]

## What changes where (18a + 18b)

| File | 18a | 18b |
|---|---|---|
| `db/schema.py` + migration | `DatasetVersionAuxLink` | |
| `requirements/aux_matching.py` (new) | ladder, matchers | |
| `db/aux_to_database.py` (new) | `find_aux_by_id` | |
| `db/__init__.py` | exports | |
| `requirements/relations.py` | | `Aux` |
| `requirements/tree.py` | | `Leaf.aux`, `with_aux`, roles |
| `requirements/catalogue.py` | | `aux_of`, `AuxLookup` |
| `db/database_catalogue.py` | | `aux_of` |
| `requirements/solve.py` | | `_eval_aux`, `NEEDS_FIND_AUX`, inputs |
| `tests/unit/requirements/use_cases.py` | | helpers, 04 06 07 08 13 16 19 |
| `scripts/` | `find_aux_demo.py` | a use-case demo end to end |

## Tests

18a: `test_ladder_level_1_same_experiment_and_variant`,
`test_ladder_falls_back_to_another_variant`,
`test_ladder_falls_back_to_another_experiment`, `test_ladder_never_crosses_grid`,
`test_ladder_never_crosses_physics_index`, `test_ladder_ignores_institution`,
`test_cmip5_fx_matches_r0i0p_of_same_physics`, `test_ties_settled_by_fixed_order`,
`test_none_found_is_recorded`, `test_already_linked_inputs_are_skipped`,
`test_one_search_per_model_grid_variable`, and a live test (`SearchESGF` mark) for
UKESM1-0-LL.

18b (the PLAN's list, adjusted): `test_aux_via_link`,
`test_fractions_are_named_not_linked_from_headers`, `test_land_and_ocean_fractions`,
`test_missing_required_sea_fraction`, `test_optional_aux_missing_is_a_note`,
`test_aux_not_looked_for_is_couldnt_answer_even_when_optional`,
`test_aux_beyond_widest_level`, `test_aux_for_lineage_members`,
`test_aux_only_for_the_anchor_when_for_lineage_false`,
`test_one_aux_serves_many_roles`, `test_aux_role_defaults_to_variable`,
`test_duplicate_aux_roles`, `test_aux_respects_version_pins`,
`test_aux_in_download_inputs_not_enrich_inputs`. The PLAN's `test_fx_not_matched_by_default`,
`test_fx_matched_with_opt_in_fallback` and `test_aux_needs_at_least_one_match_level`
go, with `via="match"` and `MatchLevels`.

## Not in this step

- `via="match"` (dropped, as you asked).
- Aux found from the requirement's own search (`to_search_plan` emitting aux queries):
  replaced by the narrow walk. See [A4](#questions).
- Time-varying cell measures. CMIP7 has 23 `areacello` datasets at `mon`; only fixed
  fields are searched for. See [A11](#questions).
- Inferring which aux a variable needs (from `cell_measures`, or from CMIP7's
  `area_label`, where `lnd` and `sea` say "mean where land/sea"). The user names it,
  as the design note decided. [Agree, we can always add helpers for this later, not needed now]

## Questions

**A1. Link-only, built like ancestry.** `find_aux_by_id` records links, `solve` reads
them, `NEEDS_FIND_AUX` when nobody has looked. This is your PLAN note, with the
correction that a link is our ladder's recorded answer rather than something read off
a header (the header never names a dataset). Agreed?

[Agreed]

**A2. Two PRs, 18a then 18b.** I'd split as ancestry was split (step 10, then 11):
the database and walk first, provable with a demo, then the requirement side. 18c
(fixes, the `cell_measures` check) later. Agreed?

[Sure]

**A3. `required` has no default.** The prototype defaulted `required=True`. I'd make
it required to write, in keeping with "nothing is defaulted" for `Covers`: whether a
missing land fraction ends the analysis is the analysis's decision, and both answers
are common in the use cases. Or default it to `True`?

[Agree, no default]

**A4. Aux is not in the requirement's search.** Aux is found by the walk's narrow
searches (model + grid + variable + fixed-field interval), not by `to_search_plan`.
The alternative, one broad search per aux variable, means e.g. every CMIP6 `sftlf`
(16,500 datasets) for any requirement touching land. I'd go narrow. The cost is the
extra round trip the loop above draws, which parents already have.

[Yep fine with this for now, we can tweak later if we need]

**A5. The default `widest`: per dataset or per model?** The prototype's default was
per dataset (`"same_run"`), with fallback opt-in. Measured, per dataset finds aux for
only about half the data, and every level up to `"same_model"` is the same model, grid
and physics, so the same geometry in every case but the paleo one. I'd default to per
model (`"same_model"`), with the level always named in the explanation when it is not
`"same_run"`, so a user who wants mode 1 says `widest="same_run"`. This reverses the
prototype's default. Or should `widest` have no default, like `required` (A3), so
every `Aux` says which mode it is?

[See comments above, which I hope resolve this question]

**A6. Ties at a level are settled, not ambiguous.** Fixed order: same forcing index,
then lowest realisation and initialisation, then experiment name; the link records how
many there were. Reporting them as ambiguous would mark a quarter of datasets
ambiguous over copies. Agreed? (The data are almost certainly identical, but this is
inferred: checksums differ because each file's header names its own experiment, so I
could not confirm it cheaply.)

[See comments above, which I hope resolve this question. Maybe we need a ranker as part of `find_aux_by_id` to settle these ties, which might change the design slightly?]

**A7. Paleo geography.** NESM3's only `sftlf` is in `lig127k`. Options: (a) nothing
special: the explanation names the experiment, and an `aux_fix` (18c) overrides it;
(b) a per-project list of experiments never used as a fallback (`lgm`,
`midPliocene-eoi400`, ...); (c) prefer the run's own ancestors' experiments
(piControl, historical) at levels 3 and 4, which needs parent links at walk time.
I'd do (a): one model affected, (b) hardcodes vocabulary we would have to keep
current, and (c) is complex. **This one is a science call**: is `lig127k`'s land mask
the pre-industrial one in PMIP4 (I believe it is, so NESM3 would be fine), and are
there experiments whose geography differs that you would never want used?

[I don't know. For now, don't treat NESM3 in any special way. If a user uses a ranker which allows this when using `find_aux_by_id`, that dataset will be used as the aux dataset. If they don't, it won't. This shouldn't be a choice we have to make now.]

**A8. Link to the aux dataset, not its version.** The link records *which* aux
dataset; `solve` then chooses its version with `find` as for any dataset, so pins,
`allow_retracted` and `version_rank` apply and a republished aux needs no re-link.
Parents record a version because the header names the parent's run, and the
choice between its versions is made then (R3); nothing names an aux version. I'd link
the dataset. Agreed?

[Link to the aux dataset version, same idea as parent links.]

**A9. "Tell me which datasets don't have it."** Notes on the result, as `optional`
does since step 13 (no structured field was added then because nothing read it). I'd
do notes only, plus a line in the demo script printing them. Want a structured
`SolveResult.missing_aux` as well?

[Add SolveResult.missing_aux]

**A10. Aux for lineage members.** `for_lineage=True` by default gives each lineage
member, intermediate parents included, its own aux. Use case 06 needs the 1pctCO2
parent's data as well as the control's, so I'd include every member. Or only the
anchor and the end?

[Every member]

**A11. Fixed fields only.** Search with the project's fixed-field interval (`fx`, which
covers CMIP6's `fx` and `Ofx` tables), so CMIP7's 23 monthly `areacello` are not used.
I'd leave time-varying cell measures out until a model needs them. Agreed?

[No, search without assuming fixed-fields. This should make hardly any difference to search results and avoids missing the 23 monthly areacello files]

**A12. Is `sftof` required for ocean data?** The prototype's `ocean()` makes `sftof`
required ("mean where sea"). Measured, that leaves 31% of `fgco2` and 33% of `hfds`
datasets without aux, against 16% and 14% if only `areacello` were required. On a native ocean grid,
land cells are masked, so `areacello` over the unmasked cells may already be the sea
area, and `sftof` matters for partial coastal cells and for data regridded to the
atmosphere grid. **This is a science call for your supervisor**: required, optional, or
required only for regridded (`gr`) ocean data?

[Doesn't matter for these demos. For actual applications, we'll have to go back and look at the OMIP papers to figure out whether we need sftof in our calculations or not (from memory, I don't think we do in order to calculate total flux into the ocean from hfds)]

**A13. Physics index required at every level.** Costs 0.1% to 0.3% of datasets.
I'd require it. Agreed?

[As above, let the user be able to inject this. My suggestions of levels above should resolve this question I hope]

**A14. The CMIP5 ladder.** fx is `r0i0pN`, one per experiment, so two levels: same
experiment, then any experiment, always the same model and physics index. CMIP5 has no
grid label, so a model with two atmosphere grids could not be told apart; I have not
found one. Agreed?

[Hopefully my comments above answer this. If not, ask]

**A15. Retire `via`, `match` and `MatchLevels`.** They were the prototype's. I'd drop
all three, and the PLAN's tests that exist only for them. A one-word answer is enough.

[Agree]
