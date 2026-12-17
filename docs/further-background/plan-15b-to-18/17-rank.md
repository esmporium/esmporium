# Step 17: `prefer` becomes `rank`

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
   preference. Step 16 deletes the filter (recommended), so this step adds the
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

**Recommended: keep them as two stages** with two settings, `version_rank` and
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
        PreferVersions({"CMIP6.CMIP....tas.gn": ("20191112",)}),
        NewestVersion(),                            # the default, alone
    ),
    allow_retracted=False,                          # from step 16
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
| `PreferVersions({key: versions})` | `version_rank` | nothing (new) | listed versions first, a "soft pin" |

`NewestVersion()` is always the last word, added if the user's tuple does not end
with it, because two versions of one dataset must never tie: a dataset is one entry.
[Can't we just raise an error instead if we end up with more than one dataset once all the rankers have been applied?]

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

### Shorthand

`rank={"grid_label": ("gn", "gr"), "variable": ("uas", "sfcWind")}` is accepted and
turned into `FacetRank`s **in the order written**. Today's `prefer` dict is stored
with sorted keys, so its order is not part of the requirement; after this step it is,
because it changes the answer.
[Get rid of the short-hand. We don't need it and the breaking change is fine]

## How rankers are stored: import path, not a registry

The PLAN's first instinct was a registry: store a name, and have the user pass a
`prefer_registry` at run time, as normalisers work. **Recommended instead: the
`Constraint` pattern**, a pydantic model stored with its import path. What goes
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

[Yep good. Note the 'code changed, hash did not' as an issue that we can't solve.
If you want to be able to inject things, you have to accept this risk.]

## What moves where

- `UnrankableFacetError` and `_check_project_facets_are_shared` (the "a CMIP5-only
  facet quietly ranks every CMIP6 dataset last" guard) move from `_choose` into
  `FacetRank`, because they are facts about ranking by a facet, not about ranking.
- `check_grouping_facets_are_modelled` checks each `FacetRank` without
  `other_terms=True` when the requirement is built, as it checks `prefer` today.
- `_ambiguous_message` stops quoting the `prefer` dict and asks each ranker to
  describe itself (`describe() -> str`), so a custom ranker's name appears in "ranking
  by X did not narrow this to one".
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
  version_rank, in order, then NewestVersion            ← step 17
           │
           ▼
  one entry per dataset, as today
```

The SQL already orders by version and the Python already keeps one per dataset
(`_newest_per_dataset`); this replaces "keep the first" with "rank, keep the best".
Version rankers see only one dataset's versions at a time, so they cannot compare
datasets, and dataset rankers never see two versions of one dataset.

## Tests

`test_rank_applies_in_the_order_written`, `test_rank_order_is_part_of_the_hash`,
`test_rank_dict_shorthand_keeps_order`, `test_unlisted_value_ranks_last_not_dropped`,
`test_user_defined_ranker_round_trips`, `test_ranker_must_be_a_pydantic_model`,
`test_unresolvable_ranker_import_path`, `test_facet_rank_other_terms_unchecked`,
`test_unrankable_facet_raised_by_facet_rank`, `test_prefer_versions_soft_pin`,
`test_prefer_versions_falls_back_to_newest`, `test_latest_first`,
`test_newest_version_always_breaks_version_ties`,
`test_cardinality_all_still_one_per_dataset`,
`test_ambiguous_message_describes_each_ranker`; and every `prefer=` in tests, scripts
and the design note rewritten.

## Not in this PR

- Rankers that need more than the entries, e.g. "prefer versions we have a local
  copy of" or "prefer the version this tracked requirement used last time". Both are
  good uses, and both need database access inside a ranker. The protocol is kept to
  `rank(candidates)` so these can come later as a second, optional method, the way
  `ChecksItsLeaf` sits beside `Constraint`. See [R7](#questions).
- Ranking siblings or aux candidates with the user's `rank`: their choice is made
  by the per-project matchers (`sibling_matching.py`, and step 18's aux ladder), with
  fixes as the override. See [R8](#questions).

[both good]

## Questions

**R1. Two stages.** `version_rank` (inside `find`, per dataset) and `rank` (in
`_choose`, per role). I'd keep two, for the Cardinality.ALL and R3 reasons drawn
above. One-word answer is enough.
[Agree]

**R2. Import path, not a registry.** I'd store rankers the way constraints are
stored, for the reasons drawn above, which reverses the PLAN's registry instinct.
Agreed, or is there something about normalisers' registry you want for rankers
specifically?
[Agree]

**R3. Rename to `rank`.** `prefer` → `rank` and `prefer_other_terms` → folded into
`FacetRank(..., other_terms=True)`. The PLAN keeps a separate `rank_other_terms`
field; with an ordered tuple the user can now put an unmodelled facet *before* a
modelled one, so the separate field (whose only job was "always after") is no longer
needed. I'd fold it in. `group_by_other_terms` is untouched.
[Agree]

**R4. Order is part of the requirement.** The dict shorthand keeps insertion order
and the order is hashed. That answers the design note's open question ("when two
entries disagree") with "the first one written wins". Agreed?
[Agree, but also note suggestion to remove short-hand above]

**R5. `PreferVersions` keyed by dataset.** A soft pin uses the same key as step 16's
hard pins ([X1](index.md#questions)). With `version_pins` (16) and `PreferVersions`
(17) there are two ways to name a version, one excluding and one ranking. I'd keep
both, since they are the two halves the PLAN describes. Do you want the soft one at
all, or is a hard pin enough for your use?
[I think hard pin is fine, see other comments though and clarify if anything is unclear]

**R6. Default `version_rank`.** `(NewestVersion(),)`, newest by version string, which
is what `find` does today. The alternative, `LatestFirst()` (ESGF's `latest` flag),
is a snapshot which nodes disagree on and which goes stale. I'd keep "newest" as the
default and offer `LatestFirst` for "what ESGF currently calls current".
[Agree]

**R7. Rankers see only the candidates.** `rank(candidates)` and nothing else, in this
PR. Database-aware ranking (local copies, last time's choice) as a later optional
method. Agreed, or is "prefer what we have already downloaded" wanted now? It would
save re-downloading when a newer version appears.
[Agree, don't need to prefer already downloaded now, there are other ways to pin to only downloaded datasets if that is needed]

**R8. Siblings and aux keep their own matchers.** The requirement's `rank` applies to
the datasets a leaf selects; which sibling or aux dataset matches is decided by the
per-project rules, with fixes to override. I'd keep it that way, since a sibling is
"the same simulation, another experiment", which is not a preference. Correct me if
you want `rank` to reach them.
[Agree]

**R9. `describe()` on the protocol.** Each ranker says what it does in words, for
"ranking by X did not narrow this to one". I'd require it (`FacetRank` writes
`grid_label: gn, gr`), with a fallback to the class name if missing, as messages
already fall back elsewhere. Required or optional?
[Required]
