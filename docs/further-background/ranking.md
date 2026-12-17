# Step 17: `prefer` becomes `rank`

**As built** in [#101](https://github.com/esmporium/esmporium/pull/101), as planned below.

## Why

`prefer` breaks ties between candidates for a role: `prefer={"grid_label": ("gn",
"gr")}` means "if both are there, use gn". It has five limits, all written down
already in the code or the design note:

1. **The user cannot say which preference matters most.** Facets are applied in
   alphabetical order (`for facet in sorted(preferences)` in `solve.py`), so
   `grid_label` always outranks `variable`, whatever the user meant. The design note
   leaves "what happens when two `prefer` entries disagree" open.
2. **It cannot rank versions.** `find` chooses a dataset's version (newest) before
   `prefer` ever runs, so "prefer v20191112 if it is there" has nowhere to go.
3. **It cannot be a function.** The note on `Requirement.prefer` says pluggable
   ranking "has to arrive the way `Constraint` does: a pydantic model stored with
   its import path", and waits for that.
4. **Unmodelled facets live in a second field**, `prefer_other_terms`, always applied
   after the modelled ones.
5. **"Only the latest" is a filter** (`LATEST_NOT_RETRACTED`), where it should be a
   preference. Step 16 deletes the filter, so this step adds the
   preference.

## Two choices, not one

There are two different choices in a solve, made in two places, and a ranking can
apply to either:

```text
                  ┌──────────────────────────────────────────────┐
  CHOICE 1        │ find: which VERSION of each dataset           │
  (per dataset,   │                                               │
   in find)       │   tas gn:  v2019  v2020  v2021   → one        │
                  │   tas gr:  v2020                 → one        │
                  │   rule today: newest                          │
                  │   step 17:   version_rank                     │
                  └──────────────────────────────────────────────┘
                                       │ one entry per dataset
                                       ▼
                  ┌──────────────────────────────────────────────┐
  CHOICE 2        │ _choose: which DATASET fills the role         │
  (per role,      │                                               │
   per group)     │   tas gn v2021    tas gr v2020   → one        │
                  │   rule today: prefer, then cardinality        │
                  │   step 17:   rank, then cardinality           │
                  └──────────────────────────────────────────────┘
```

**Decided: two stages** ([R1](#decisions)), with two settings, `version_rank` and
`rank`. The alternative, one ranking over every version of every dataset, breaks
two things already relied on:

```text
  ONE STAGE, every version a candidate:

  Cardinality.ALL (ensemble spread over a model's variants):
     wanted:  r1 v2021, r2 v2020, r3 v2020                  (one per variant)
     got:     r1 v2019, r1 v2020, r1 v2021, r2 v2020, ...   (every version)

  Cardinality.ONE, no ranking given:
     tas gn v2019, tas gn v2021   → AMBIGUOUS
     every dataset with two versions becomes ambiguous: 11% of CMIP6 tas
```

and it undoes PR R3's "an entry is a version, chosen once by `find`". Two stages keep
both.

## The shape

```python
requirement(
    name="...",
    tree=...,
    group_by=("model", "variant_label"),
    rank=(
        FacetRank("grid_label", ("gn", "gr")),      # applied first
        FacetRank("variable", ("uas", "sfcWind")),  # breaks what is left
    ),
    version_rank=(
        LatestFirst(),                              # ESGF's flag first
        NewestVersion(),                            # then newest (the default, alone)
    ),
    allow_retracted=False,                          # from step 16
    version_pins=(...),                             # from step 16: exclusions
    cardinality=Cardinality.ONE,
)
```

### A ranker

A ranker is a pydantic model with one method, stored with its import path, exactly
the way a `Constraint` is:

```python
class Ranker(Protocol):
    def rank(self, candidates: Sequence[CatalogueEntry]) -> Sequence[int]:
        """One number per candidate; lower is better. Never drops one."""
```

Rankers in a tuple are applied **in order**, each narrowing to its best, which is
today's algorithm with the order now the user's:

```text
   candidates:            tas gn r1    tas gr r1    uas gn r1
   FacetRank(grid_label):     0            1            0      → keep gn ones
   FacetRank(variable):       1            -            0      → keep uas
   left: uas gn r1   → satisfied
   (two left → cardinality decides: ONE is ambiguous, ALL keeps both)
```

A ranker can never refuse: an unlisted value ranks after every listed one, as
`prefer` does today. Refusing is what filters (and queries) are for.

### Built-in rankers

| Ranker | Stage | Replaces | Ranks |
|---|---|---|---|
| `FacetRank(facet, order)` | `rank` | `prefer={facet: order}` | by a modelled facet's value |
| `FacetRank(facet, order, other_terms=True)` | `rank` | `prefer_other_terms` | by a facet as a search document names it, unchecked |
| `NewestVersion()` | `version_rank` | "newest by version string" in `find` | 8-digit dates first, then descending (step 16's fix) |
| `LatestFirst()` | `version_rank` | `LATEST_NOT_RETRACTED` | versions ESGF flags `latest` first |

There is no soft pin (`PreferVersions` in the first draft): a hard pin from step 16 is
enough ([R5](#decisions)).

**Nothing is silently added to break a tie.** The first draft appended
`NewestVersion()` to every `version_rank` so that two versions of one dataset could
never tie. Instead, as you suggested, a tie left after every ranker is reported:

```text
  version_rank (per dataset, in find)     rank (per role, in _choose)
  ───────────────────────────────────     ────────────────────────────
  default (NewestVersion(),): never ties  ties go to cardinality, as today:
  user's own tuple, 2+ versions left:       ONE → ambiguous, naming each
    → ambiguous, naming the versions        ALL → keeps every one
  version_rank=() : "never choose for me"
    → ambiguous whenever 2+ versions
```

So both stages end the same way: anything still tied is `ambiguous`, never a quiet
pick. `version_rank=()` is exactly step 16's `one_version_only=True`, so that flag is
deleted here and `version_rank=()` replaces it. (`find_datasets` called directly
lists them in `ambiguous`, as in 16.)

### Writing your own

```python
class PreferInstitution(BaseModel):
    model_config = ConfigDict(frozen=True)
    institution: str

    def rank(self, candidates):
        return [0 if each.institution == self.institution else 1 for each in candidates]

requirement(..., rank=(PreferInstitution(institution="MOHC"), FacetRank("grid_label", ("gn",))))
```

Stored as `{"type": "mypackage.rankers:PreferInstitution", "institution": "MOHC"}`,
so the requirement reloads and hashes exactly as one with a user-defined
`Constraint` does today.

### No shorthand

`rank` takes rankers only: `rank=(FacetRank("grid_label", ("gn", "gr")),)`. The
`prefer={...}` dict is removed, not carried over as a shorthand ([R4](#decisions)).
Every `prefer=` in tests, scripts and docs is rewritten. The order of the tuple is
part of the requirement and of its hash, because it changes the answer.

## How rankers are stored: import path, not a registry

The PLAN's first instinct was a registry: store a name, and have the user pass a
`prefer_registry` at run time, as normalisers work. **Decided instead: the
`Constraint` pattern** ([R2](#decisions)), a pydantic model stored with its import path. What goes
wrong with each:

```text
  REGISTRY (name in the database, function supplied at run time)

  stored:  rank=["prefer_mohc"]
  run 1:   solve(req, rank_registry={"prefer_mohc": prefer_mohc_v1})
  run 2:   solve(req, rank_registry={"prefer_mohc": prefer_mohc_v2})   ← edited
           same hash, different answer, nothing recorded
  run 3:   solve(req)   ← forgot the registry: error, on every solve, search
           and by-id helper which touches the requirement
  parameters (which institution?) need a new name per value: prefer_mohc,
  prefer_ncar, ... or a second, unhashed, config channel

  IMPORT PATH (the Constraint pattern)

  stored:  rank=[{"type": "pkg:PreferInstitution", "institution": "MOHC"}]
  run 1/2: the class is imported by path; its fields are in the hash
           editing the class's CODE still changes the answer under the same
           hash -- the one drawback, which the registry has too
  run 3:   nothing to forget
```

Both have the "code changed, hash did not" gap; only the registry adds a thing to
forget and has no place for parameters. The import path also reuses tested
machinery: `_load_constraint`'s import-and-resolve, `NotSerialisableConstraintError`'s
check that it is a pydantic model, and `UnresolvableConstraintError`.

**"Code changed, hash did not" is accepted, not solved.** A requirement's hash covers
a ranker's import path and fields, never its code, so editing a ranker's code changes
answers under the same hash. The same is already true of a user-defined `Constraint`.
Anything that can be injected carries this risk; the price of injection is accepting
it. The `Ranker` protocol's docstring says so, as should `Constraint`'s.

## What moves where

- `UnrankableFacetError` and `_check_project_facets_are_shared` (the "a CMIP5-only
  facet quietly ranks every CMIP6 dataset last" guard) move from `_choose` into
  `FacetRank`, because they are facts about ranking by a facet, not about ranking.
- `check_grouping_facets_are_modelled` checks each `FacetRank` without
  `other_terms=True` when the requirement is built, as it checks `prefer` today.
- `_ambiguous_message` stops quoting the `prefer` dict and asks each ranker to
  describe itself (`describe() -> str`, required on the protocol, [R9](#decisions)),
  so a custom ranker appears in "ranking by X did not narrow this to one".
- step 16's `one_version_only` is deleted, replaced by `version_rank=()`.
- `facets_read` (what `find` must load, step 2's `needs_facets`) asks each ranker
  which facets it reads, as `SiblingMatcher.facets_read` does.
- `version_rank` is handed to every `find`, and so is part of every lookup key, as
  `allow_retracted` is.

## How it reaches `find`

```text
  SQL: every version of every matching dataset which passes the exclusions
       (allow_retracted, version pins)                    ← step 16
           │
           ▼ Python, per dataset
  version_rank, in order                                ← step 17
           │
           ▼
  one entry per dataset, as today; a dataset whose versions are
  still tied is reported (ambiguous in a solve)
```

The SQL already orders by version and the Python already keeps one per dataset
(`_newest_per_dataset`); this replaces "keep the first" with "rank, keep the best".
Version rankers see only one dataset's versions at a time, so they cannot compare
datasets, and dataset rankers never see two versions of one dataset.

## Tests

`test_rank_applies_in_the_order_written`, `test_rank_order_is_part_of_the_hash`,
`test_rank_refuses_a_dict`, `test_unlisted_value_ranks_last_not_dropped`,
`test_user_defined_ranker_round_trips`, `test_ranker_must_be_a_pydantic_model`,
`test_unresolvable_ranker_import_path`, `test_facet_rank_other_terms_unchecked`,
`test_unrankable_facet_raised_by_facet_rank`, `test_latest_first`,
`test_version_tie_after_rankers_is_ambiguous`, `test_empty_version_rank_is_one_version_only`,
`test_ranker_without_describe_refused`,
`test_cardinality_all_still_one_per_dataset`,
`test_ambiguous_message_describes_each_ranker`; and every `prefer=` in tests, scripts
and the design note rewritten.

## Not in this PR

- Rankers that need more than the entries, e.g. "prefer versions we have a local
  copy of" or "prefer the version this tracked requirement used last time". Both are
  good uses, and both need database access inside a ranker. The protocol is kept to
  `rank(candidates)` so these can come later as a second, optional method, the way
  `ChecksItsLeaf` sits beside `Constraint`. See [R7](#decisions).
- Ranking siblings or aux candidates with the user's `rank`: their choice is made
  by the per-project matchers (`sibling_matching.py`, and step 18's aux linkers, which
  take their own rankers when the links are written), with fixes as the override.
  See [R8](#decisions).

## Decisions

Answered on the `-zn` branch, 2026-12-17. No open questions remain for this step.

| | Question | Decided |
|---|---|---|
| R1 | Two stages | Yes |
| R2 | Import path, not a registry | Yes; "code changed, hash did not" is an accepted risk |
| R3 | Rename to `rank`, fold `prefer_other_terms` into `FacetRank` | Yes |
| R4 | Order is part of the requirement | Yes, and the dict shorthand is removed |
| R5 | Soft pin (`PreferVersions`) | Not built: hard pins are enough |
| R6 | Default `version_rank` | `(NewestVersion(),)` |
| R7 | Rankers see only the candidates | Yes; "prefer what is downloaded" not needed |
| R8 | Siblings and aux keep their own matchers | Yes |
| R9 | `describe()` | Required |
| (new) | Tie left after every ranker | Reported as `ambiguous`, never broken by an appended `NewestVersion()` |
