# Step 16: version pinning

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
   └──────────────────────────────────────────────────────────┘
                     │
                     ▼
   entries:  ACCESS-ESM1-5 piControl tas v20191112   (pinned)
             CanESM5 piControl tas v20190429         (not pinned: newest)
```

[Add a flag that allows users to request an error if there is more than one entry
after dropping retracted vresions and pinning, rather than the only option being to use the newest version of what is left]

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

So `to_search_plan` is unchanged. This reverses the PLAN's "`to_search_plan` sends
it"; see [V3](#questions).
[Good conclusion. Let's make sure this reasoning is captured in our search functions to explain 'why you can't use our stuff to search for a specific version']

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
[V1](#questions).

**C. Per dataset, on the requirement** (recommended).

```python
requirement(
    ...,
    version_pins={
        "CMIP6.CMIP.CSIRO.ACCESS-ESM1-5.piControl.r1i1p1f1.Amon.tas.gn": "20191112",
        "CMIP6.CMIP.CSIRO.ACCESS-ESM1-5.historical.r1i1p1f1.Amon.tas.gn": "v20191115",
    },
)
```

```text
  every find the solve makes gets the same pins, so they reach:
    the leaf's datasets           ✔
    siblings                      ✔  (found by find)
    aux datasets (step 18)        ✔  (found by find)
    controls through Ancestors    a pin on the parent's own key chooses its
                                  version; a pin on the child alone does not
                                  (see "Pins and parents" below)
  a dataset with no pin           → newest, as today
```

What goes wrong: hand-writing it is verbose, and a typo in a key pins nothing.
Both are answered by generating it: `SolveResult.version_pins()` gives the pins for
every version a solve chose, ready to hand back. "Solve once, lock, solve the same
way forever" is then two lines. A pin whose dataset no `find` returned is reported
(see [V4](#questions)), so a typo is visible rather than silent.

**D. A cut-off date on the requirement** (`published_on_or_before="20210101"`).

```text
  every dataset: newest version on or before 2021-01-01
  ACCESS-ESM1-5 piControl tas   v20191112 v20191214 | v20210316   → v20191214
```

"The archive as it was on the day of the paper", across every model, with one
setting. It relies on version strings being dates, which is true for CMIP6 and
CMIP7 (every string measured was 8 digits) and **not** for CMIP5, where CEDA calls
versions `1`, `2` and `4`. It answers use 1 above well and uses 2 and 3 not at all,
so it is an addition to C rather than a replacement. See [V8](#questions).

## How pins behave

| Situation | Result |
|---|---|
| dataset pinned, pinned version present and not retracted | the entry **is** the pinned version |
| dataset not pinned | newest version which is not retracted, as today |
| pinned version absent (never saved) | the dataset is not found. The explanation names the pin and, for CMIP6 on STAC, says an index which keeps old versions (Solr) may hold it |
| pinned version retracted, `allow_retracted=False` | not found, the explanation naming the retraction |
| pinned version retracted, `allow_retracted=True` | the entry is the pinned version |
| several versions pinned for one dataset | any of them counts; the newest wins until step 17 lets a ranking choose |
| child pinned, parent not | the parent is the version the link chose, as today (see *Pins and parents*) |
| parent pinned to a version of the dataset the link names | the parent **is** the pinned version, replacing the link's choice; the explanation says the pin chose it |
| parent pinned to a version the linked parent dataset does not have, or one that is retracted (without `allow_retracted`) | unsatisfied, naming the pin and the versions the parent dataset does have |
| pin given in the requirement whose dataset no `find` returned | a note on the result, listing unused pins (see V4) |

`v20191112` and `20191112` are both accepted and stored without the `v`, because
Solr refuses `version=v20191112` and every stored version is written without it.
[Make a note that this is a confusing difference between the DRS (i.e. file paths) and the index. We just support both to avoid this confusion biting]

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

What a pin does along a chain:

```text
  pin on the child only      child   = the pinned version
                             parent  = the link's choice (prefers the child's batch)

  pin on the parent too      child   = the pinned version
                             parent  = the pinned version, if it is a version of the
                                       dataset the link names; the dataset itself is
                                       still the link's, which we never re-choose
                                       otherwise unsatisfied, naming the pin and the
                                       versions the parent dataset has

  pin on the parent only     the same: a pin is keyed by dataset, so it applies to
                             that dataset wherever it turns up
```

This changes what `parent_of` does since R3, where the filter only checked the link's
version: a pin now **chooses** among the linked dataset's versions. The parent dataset
stays the link's; only its version moves. See [V11](#questions).

## `VersionFilter` becomes `allow_retracted`

The PLAN puts this in step 17. **Recommended: do it here** (see [V6](#questions)),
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

Recommended: retraction is sticky. A version is retracted if **any** document says
so, and a later "not retracted" never clears it, since ESGF does not un-retract.
That is a change to ingestion, not to pinning, so it could be its own small PR
before 16. See [V7](#questions).
[Yes put this as a small PR somewhere (before 16, or later also fine)]

**2. "Newest" is chosen by sorting version strings, which is wrong for CMIP5.**
`find_datasets` orders by `DatasetVersion.version` descending, as text. CEDA labels
some CMIP5 versions `1`, `2` and `4` where NCI uses dates for the same data, and as
text `"4"` sorts above `"20120727"`. Of 347 CMIP5 Amon tas datasets (historical and
rcp85), 35 have both kinds of string.

Recommended fix, in this PR since it is in `find`: dates (8 digits) rank above
anything else, then descending within each kind. See [V9](#questions).
[As good as we can do, and will be made more robust once we have prefer]

## What changes where

| File | Change |
|---|---|
| `requirements/catalogue.py` | `VersionFilter` deleted; `Catalogue.find(..., allow_retracted=, version_pins=)`; `parent_of(..., allow_retracted=, version_pins=)`: a pin on the parent's key chooses among the linked parent dataset's versions, replacing the link's version choice (a change from R3, where the version was only checked); `InMemoryCatalogue` groups entries by `id_project_specific` to apply pins; `passes_version_filter` replaced |
| `requirements/tree.py` | `Requirement.versions` → `allow_retracted: bool`; new `version_pins: dict[str, tuple[str, ...]]`, keys checked for shape, versions normalised (no `v`); `requirement()` gains both |
| `requirements/solve.py` | lookup keys carry `allow_retracted` rather than a filter; explanation for a pinned dataset not found; unused-pins note; `SolveResult.version_pins()` |
| `db/database_catalogue.py` | `version_clause` → a retracted clause; pins applied in `_newest_per_dataset` (rename: `_version_per_dataset`); version ordering fixed; `parent_of` reads the link's `parent_dataset_id` and, when that dataset is pinned, looks up the pinned version instead of `parent_dataset_version_id` |
| `db/results_to_database.py` | sticky retraction (if V7 says so) |
| `db/*` by-query helpers | `versions=` → `allow_retracted=`, plus `version_pins=` |
| `search/search/planning.py` | nothing (V3) |
| tests | every `versions=` use (56 across `src`, `tests` and `scripts`), renamed; `test_search_to_solve_recorded.py`'s two retraction tests re-read, as `catalogue.py` asks |

## Tests

`test_pinned_version_found_when_not_latest`,
`test_pinned_version_absent_is_unsatisfied_naming_the_pin`,
`test_pinned_retracted_version_fails_with_reason`,
`test_pinned_retracted_version_used_with_allow_retracted`,
`test_pin_applies_to_a_sibling`, `test_child_pin_leaves_parent_to_the_link`,
`test_parent_pin_chooses_parent_version`,
`test_parent_pin_not_a_version_of_the_parent_is_unsatisfied`,
`test_cut_off_date_does_not_apply_to_parents` (if V8),
`test_pin_accepts_leading_v`, `test_pin_set_chooses_newest_pinned`,
`test_unused_pin_is_noted`, `test_version_pins_round_trip_from_a_solve`,
`test_cmip5_date_version_beats_short_version`, `test_retraction_is_sticky` (if V7),
and the requirement hash test showing pins are part of identity.

## Not in this PR

- Ranking versions, and "prefer the latest" as a ranking: step 17.
- Sending pins to a search (V3). [And this never will be based on the reasoning above, which is a good decision I think]
- Pinning by anything other than dataset key (e.g. by a facet pattern, "every
  ACCESS model at v2019*").

## Questions

**V1. Where the pin is written: per dataset on the requirement (C).** I'd do C, with
`SolveResult.version_pins()` to generate it, because our requirements fan out over
many datasets and a version only means something for one: a version is a
publication date shared by thousands of datasets, so on its own it names none of
them. The key is ESGF's own name for the dataset minus its version, already on every
entry, and usually generated rather than typed.

B (a bare version on a leaf) is the PLAN's shape and is a real option as shorthand
for a leaf whose query names exactly one dataset, refused when the leaf selects more
than one, since that is where it goes wrong. It saves typing the key in that one
case, at the cost of a second way to pin. I'd still start with C alone and add B if
writing keys by hand turns out to be common. Do you want B in 16?

[Just C is good. Include an example in at least one docstring to show how to get the pins without doing it all by hand]

**V2. Raw queries get pins too.** `find_datasets` and the three `by_query` helpers
gain `version_pins=` beside `allow_retracted=`, because they share `find`. The PLAN
said to leave the `by_query` helpers alone; I'd add the argument since it costs one
line each and answers your "could a raw query ask for a version". Agreed?

[Agree]

**V3. Search unchanged: fetch every version, choose locally.** I'd keep the search
as it is, reversing the PLAN's "`to_search_plan` sends it", for the three reasons
above (about 12% saving, per-dataset pins would multiply searches, it reaches
nothing new). The one cost: a pinned old CMIP6 version is found only if a Solr or
bridge search saved it, because STAC holds almost no old CMIP6 versions. The "not
found" explanation will say so.

[Agree]

**V4. A pin whose dataset nothing found.** A note on the result ("2 pins matched no
dataset this requirement selected: ..."), not an error. A lock file from one solve
can be reused for a narrower requirement, so an unused pin is not always a mistake,
but a typo has to be visible. Note, or error?

[Note]

**V5. When a pinned dataset is unusable, can another dataset take its place?**
Example: `gn` is pinned to a version which has since been retracted, and `gr` is
also published. With pins as a filter, `gn` vanishes and `rank` picks `gr`, with a
note saying the pin could not be honoured.

```text
  candidates:   tas gn  (pinned v2019, retracted)   tas gr  (v2020)
  filter:       tas gn  ✘ excluded                  tas gr  ✔
  result:       satisfied with gr, note: "the pin for ...gn... could not be
                honoured: v2019 is retracted"
```

The alternative is that an unhonoured pin fails its role outright. I'd let the
substitute through with the note, because the pin was about *which version of gn*,
not *use gn*. If you want "use gn", that is `rank` (or the query). Agreed?

[Agree. The unused pin will show up in the result too so you can always see that a pin wasn't used]

**V6. Move `VersionFilter` → `allow_retracted` into this step from 17.** I'd move it,
for the reason above. It also deletes `LATEST_NOT_RETRACTED` here, a step earlier than
"prefer the latest" exists as a ranking, which is fine because nothing outside tests
uses it.

[Yes move now]

**V7. Sticky retraction.** A version is retracted if any saved document says so,
never cleared by a later document. I'd do it, as a separate small PR straight before
16, since it changes ingestion and every `find`, not just pins. Or do you know of
ESGF un-retracting a version, which would make this wrong?

[Agree with sticky retraction. Do it whenever you think]

**V8. A cut-off date (D)?** `published_on_or_before="20210101"` is cheap (one SQL
clause) and gives "the archive as of the paper" for CMIP6 and CMIP7 in one setting.
It does not work for CMIP5's `1`/`2`/`4` versions. I'd leave it out of 16 and list it
as a follow-up, to keep the PR to one idea. Want it in? Whenever it lands, it applies
only to the datasets `find` chooses, **never to parents**: a child routinely predates
every release of its parent (see *Pins and parents*), so a cut-off before the parent's
first release would end the chain.

[Keep it out forever. People can just use SolveResult.version_pins() to get their pins, we shouldn't pretend date based pinning will work]

**V9. Fix version ordering here.** 8-digit dates above anything else, then
descending. I'd fix it in this PR, since it is in the function this PR rewrites.
Step 17 will then make "newest" one ranking among others, and keep this ordering as
what "newest" means.

[Agree]

**V10. The CMIP5 dataset key.** A CMIP5 `id_project_specific` names a bundle of
variables (`cmip5.output1.CSIRO-BOM.ACCESS1-0.historical.mon.atmos.Amon.r1i1p1`), so
a CMIP5 pin needs the variable too. I'd accept `"<id>|<variable>"` for CMIP5 keys and
plain `"<id>"` for CMIP6 and CMIP7, checked when the requirement is built. See also
[X1](index.md#questions). Or key every project on `(id, variable)` for uniformity?

[See answers in index.md]

**V11. Does a child's pin carry to its parent?** No: the parent keeps the version its
link chose, which already prefers a release from the child's own publication batch.
A pin on the parent's own key chooses the parent's version from the dataset the link
names; only a version that dataset does not have (or a retracted one, without
`allow_retracted`) is unsatisfied. A rule tying the parent to the child, such as
"parent on or before the child's version", is rejected: a child routinely predates
every release of its parent (UKESM1-0-LL historical v20190406, piControl first
released 20190410), so it would end real chains. This replaces the PLAN's "a pin on a
child carries, a pin on a parent checks". Agreed?

[Either do what you suggest here.

A slightly better idea may be to say, "If you want to update a child-parent link, then you have to do that in the database via a fix. You can't pin parent versions as part of requirements." That keeps the choice of parent in one place (the database) rather than two (the database, with an override that does not follow the usual fixes path)]
