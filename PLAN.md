# esmporium plan

What we are building, in the order we mean to build it.

Last updated: 2026-12-16

## What changed about this document

Until now there were two plans:

- esmporium's own search-and-database track, numbered `PR1` … `PR9` (this file)
- the requirements track, numbered `R0` … `R13`, which lived in
  [esmporium-processing/PLAN-REQUIREMENTS-TO-ESMPORIUM.md][plan-req]

[plan-req]: https://github.com/esmporium/esmporium-processing/blob/plan/PLAN-REQUIREMENTS-TO-ESMPORIUM.md

The two tracks have now met. A `Requirement` is
what you search for (`search(requirement)`), what you compile into a search plan
(`to_search_plan`) and what you solve against the
database (`DatabaseCatalogue` plus
`solve`). Keeping two lists stopped making sense the
moment the order of work started interleaving them, so everything that is left is one
numbered sequence, grouped into four phases.

Every step says which old number it was (`was PR4`, `was R6`), because changelog
entries, code comments and PR descriptions refer to those. Nothing has been thrown
away: the completed steps and the original framing of each track are preserved
verbatim in the appendices at the bottom.

## Note while we are still in the development phase

We are in the developement phase and over the course of this plan we will be making changes
and updates to the database and schema. You do not need to worry at all about breaking the
API or database caused by migrations, because there are no users of this package. You have
full freedom because the plans to build up the package into a working prototype will require
breaking the current database logic. Please keep this in mind for all future prompts.

## The pipeline we are filling in

```text
        what an analysis needs                        what ESGF has
        ──────────────────────                        ─────────────

             Requirement                        ┌────────────────────────┐
                  │                             │  ESGF search APIs      │
                  │  to_search_plan             │  (Solr, STAC east,     │
                  ▼                             │   STAC west, bridge)   │
             SearchPlan ───────── search ──────►└───────────┬────────────┘
                  │                                         │
                  │                                 parsed documents
                  │                                         ▼
                  │                             ┌────────────────────────┐
                  │                             │  esmporium database    │
                  │                             │  Dataset, versions,    │
                  │                             │  raw documents, API    │
                  │                             │  health                │
                  │                             └───────────┬────────────┘
                  │                                         │
                  │            DatabaseCatalogue            │
                  └──────────────► solve ◄──────────────────┘
                                     │
                                     ▼
                       SolveResult: satisfied / unsatisfied
                                   / ambiguous / couldnt_answer
```

Everything still to do either **widens that loop** (more tables below `Dataset`: file
access, ancestry, downloads) or **sharpens the left-hand side** (more node types and
checks above `Leaf`), or **runs the loop for real** (a watched search on the server,
and then downloading what it finds).

One stage joins the loop rather than widening it: **`enrich`**, between the database
and `solve`, which records the time information ESGF's search APIs do not publish.
That is step 12c, and it is why `SolveResult` has a fourth mapping: a group we could
not answer yet is not a group with no data.

```text
  Phase 1 ─────────► Phase 2 ─────────► Phase 3 ─────────► Phase 4
  watch what         get the data       say what we        load it, and
  changes                               need precisely     tidy up

  steps 1–5          steps 6–11         steps 12a–18       steps 19–24
```

Phases are groupings rather than gates. Phases 1 and 2 are complete, and phase 3 is
where the work is, but phase 4's steps 21 and 22 are ready whenever we want them.

## The steps

What each step is for, and whether it is done. Step numbers are what changelog
fragments, code comments and the design notes cite, so a step keeps its number once
work on it has started: 12a, 12b and 12c are one body of work with three deliverables,
and they share PRs. Steps not yet started are numbered in the order we mean to do them.

`Needs` is what has to land first. Everything not done is either **ready** (nothing
blocks it) or **blocked by** something named, so "not started" never has to be
interpreted.

| # | Step | Phase | Needs | Status |
|---|---|---|---|---|
| 1 | CORDEX integration test: `other_terms` from search to solve | 1 | — | done · [#57](https://github.com/esmporium/esmporium/pull/57) |
| 2 | Make `find` ~6x cheaper (`needs_facets`) | 1 | — | done · [#58](https://github.com/esmporium/esmporium/pull/58) |
| 3 | Track changes in search results | 1 | — | done · [#59](https://github.com/esmporium/esmporium/pull/59) |
| 4 | Nice summaries of results and of changes | 1 | — | done · [#61](https://github.com/esmporium/esmporium/pull/61) |
| 5 | A live pattern-effect watch on the server, emailing us | 1 | 3, 4 | done · in `CMIP-Output-Tracking` |
| 6 | Data access tracking (`DataAccess`, `File`) | 2 | — | done · [#62](https://github.com/esmporium/esmporium/pull/62) |
| 7 | Downloads, and the data-node access layer | 2 | 6 | done · [#63](https://github.com/esmporium/esmporium/pull/63) |
| 8 | Download parallelisation and per-data-node caps | 2 | 7 | done · [#64](https://github.com/esmporium/esmporium/pull/64) |
| 9 | Deploy downloading off the watched searches | 2 | 5, 7, 10 | done · in `CMIP-Output-Tracking` |
| 10 | Dataset ancestry | 2 | 6, 7 | done · [#65](https://github.com/esmporium/esmporium/pull/65), [#66](https://github.com/esmporium/esmporium/pull/66) |
| 11 | `Ancestors` lineage in requirements | 2 | 10 | done · [#67](https://github.com/esmporium/esmporium/pull/67) |
| **12a** | The `Constraint` protocol, nothing shipped | 3 | 11 | done · [#69](https://github.com/esmporium/esmporium/pull/69) |
| **12b** | `Covers`: the constraint itself | 3 | 12c PR D | done · [#69](https://github.com/esmporium/esmporium/pull/69), [#72](https://github.com/esmporium/esmporium/pull/72), [#73](https://github.com/esmporium/esmporium/pull/73), [#85](https://github.com/esmporium/esmporium/pull/85) |
| **12c** | Enrichment: the time information ESGF does not publish | 3 | 12a | done · [#70](https://github.com/esmporium/esmporium/pull/70) to [#88](https://github.com/esmporium/esmporium/pull/88) |
| 13 | `any_of`, `optional` | 3 | — | done · [#90](https://github.com/esmporium/esmporium/pull/90) |
| 14 | `scope` and `SameTimeRange` | 3 | 12c PR R2 | done · [#91](https://github.com/esmporium/esmporium/pull/91) |
| **14a** | CF calendar aliases are one calendar | 3 | 14 | done · [#93](https://github.com/esmporium/esmporium/pull/93) |
| 15 | `Sibling` | 3 | 14 | done · [#92](https://github.com/esmporium/esmporium/pull/92) |
| **15b** | `Spans`: a minimum length for one dataset | 3 | 15 | done · [#96](https://github.com/esmporium/esmporium/pull/96) |
| **15c** | `SpansFromBranchPoint`: N years from where the run branched | 3 | 15b | done · [#97](https://github.com/esmporium/esmporium/pull/97) |
| 16 | Version pinning | 3 | — | done · [#99](https://github.com/esmporium/esmporium/pull/99) |
| 17 | Rework `prefer` | 3 | 16 | done · [#101](https://github.com/esmporium/esmporium/pull/101) |
| 18 | `Aux` | 3 | — | done · [#102](https://github.com/esmporium/esmporium/pull/102), [#103](https://github.com/esmporium/esmporium/pull/103), [#104](https://github.com/esmporium/esmporium/pull/104) |
| **19a–19e** | Library fixes found while deploying step 19 | 4 | 18 | done · [#109](https://github.com/esmporium/esmporium/pull/109), [#105](https://github.com/esmporium/esmporium/pull/105) to [#108](https://github.com/esmporium/esmporium/pull/108) |
| 19 | Monthly CMIP7 and CMIP6 downloads on the server | 4 | 18 | ready |
| 20 | Data loading | 4 | — | needs a design pass first |
| 21 | Dataset clash handling | 4 | — | ready |
| 22 | Ingesting from a local source | 4 | 10 | ready |
| 23 | Daily CMIP5/CMIP6 downloads, using what is already local | 4 | 22 | blocked by 22 |
| 24 | Clean up, including retiring the prototype | 4 | 18 | ready |

Steps 5, 9 and 19 live in the `CMIP-Output-Tracking` repository rather than here, which
is why they carry no esmporium PR: this package is the library, and the watched
searches and the downloads off them are a deployment of it.

**Step numbers have moved twice.** First, 12a, 12b and 12c were steps 12, 13 and 12.5,
and 13 to 22 were 14 to 23; PR descriptions written before 2026-11-24 use those
numbers. Second, on 2026-12-15, with 12c done and nothing after it started, steps 13
onwards were put into the order we will do them, and two new steps joined:

| Now | Step | Was |
|---|---|---|
| 13 | `any_of`, `optional` | 13 |
| 14 | `scope` and `SameTimeRange` | 14 |
| 15 | `Sibling` | 18 |
| 16 | Version pinning | *new* |
| 17 | Rework `prefer` | 16 |
| 18 | `Aux` | 15 |
| 19 | Monthly CMIP7 and CMIP6 downloads on the server | *new* |
| 20 | Data loading | 17 |
| 21 | Dataset clash handling | 19 |
| 22 | Ingesting from a local source | 20 |
| 23 | Daily CMIP5/CMIP6 downloads, using what is already local | 21 |
| 24 | Clean up | 22 |

PR descriptions written before 2026-12-15 use the old numbers for these. No changelog
fragment cites a step number; the code comment and the design notes which did were
updated with the move.

## The work, in the order we are doing it

One row per PR. `Steps` is a list, because this is where the steps interleave: `#69`
shipped the protocol and its first constraint together, and PR D finishes the data and
the constraint at once.

| PR | What it does | Steps | Status |
|---|---|---|---|
| [#69](https://github.com/esmporium/esmporium/pull/69) | the `Constraint` protocol, with `Covers` as its first implementation | 12a, 12b | done |
| [#70](https://github.com/esmporium/esmporium/pull/70) | the enrichment design note, part one | 12c | done |
| [#71](https://github.com/esmporium/esmporium/pull/71) | **PR A** — the time value types, the per-project filename readers, calendar arithmetic over `cftime` | 12c | done |
| [#72](https://github.com/esmporium/esmporium/pull/72) | **PR B** — the new `Covers` (explicit `mode`, no fractional years, `fx` refused out loud), `couldnt_answer`, `enrichment_inputs` | 12c, 12b | done |
| [#73](https://github.com/esmporium/esmporium/pull/73) | **PR B2** — coverage along a chain | 12c, 12b | done |
| [#74](https://github.com/esmporium/esmporium/pull/74) | the design notes [part two](docs/further-background/enrichment-sources.md) and [part three](docs/further-background/enrichment-storage.md) | 12c | done |
| [#76](https://github.com/esmporium/esmporium/pull/76) | `PLAN.md` and part one brought back in step with parts two and three | 12c | done |
| [#77](https://github.com/esmporium/esmporium/pull/77) | **PR R1** — the values carry their units and only say what was published: `extent` returns a `Span`, two axes are comparable only on the same units and calendar, `BranchPoint` keeps published floats and gains a child axis, no default calendar, `PublishedRange` holds the stamps as published, `measure_version` renamed `combine_file_ranges` | 12c, 12b | done |
| [#78](https://github.com/esmporium/esmporium/pull/78) | **PR R2** — `Covers` maps a child onto its parent through both ends of the branch point, checks axes where it computes, and loses `align`. `Position` (a number with its axis), `BranchPoint` built from two, the per-project `branch_time_in_child` registry, every join checked on both sides | 12c, 12b, 14 | done |
| [#79](https://github.com/esmporium/esmporium/pull/79) | **PR R3** — a catalogue entry is one `DatasetVersion`, chosen once by `find`; `parent_of` returns the parent version the link records, the filter only checking it; an unwalked lineage is `couldnt_answer` / `NEEDS_FIND_PARENTS` with `find_parents_inputs`; `EnrichmentInput.dataset_version_id`; `plan_downloads_by_query` plans the entries' versions | 12c, 11, 17 | done |
| [#80](https://github.com/esmporium/esmporium/pull/80) | time handling moved around: `Position` renamed `TimePoint`, `Span` replaced by the signed `TimeDelta` with an optional calendar, `datasets/calendars.py` folded into `datasets/time.py`, `TimePoint.delta_from` and `TimePoint.plus`, `Covers` padding stated in a calendar | 12c, 12b | done |
| [#81](https://github.com/esmporium/esmporium/pull/81) | **PR C1** — readers: one `ByteSource` (`RangeSource`, `LocalFileSource`, `HeldBytesSource`) fetching only what a reader asks for, within a byte and request budget; the classic parser walks the whole header and reads record values; `h5netcdf` for netCDF-4; `read_file_header`, `read_variable_attributes`, `read_first_and_last_time_bounds`; `RANGES_NOT_HONOURED` | 12c, 10 | done |
| [#82](https://github.com/esmporium/esmporium/pull/82) | **PR C2** — parsers, pure, one per source: `parse_search_record_time`, `parse_filename`, `parse_global_attributes`, `parse_variable_attributes`, `parse_variable_values`, each returning a `SourcedTimeRange` or a `NoRangeReason`; `compare_time_ranges` and `compare_branch_time_in_child`; the readers follow `climatology` bounds; parent parsing moved into `esmporium.enrich`; search records' time values on `ParsedDocument.time_values` | 12c | done |
| [#83](https://github.com/esmporium/esmporium/pull/83) | **PR C3** — storage: `FileMetadataDoc`, `FileTimeRange`, `DatasetVersionTimeAxis`, `DatasetVersionTimeRange` (with a `TimeRangeStatus`) and `DatasetVersionBranchPoint`, each with conversions to and from its value type; `DatasetVersionParent` renamed `DatasetVersionParentInfo`, its rows kept; `Assumption.BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND` | 12c | done |
| [#84](https://github.com/esmporium/esmporium/pull/84) | **PR C4** — `enrich_by_id`, serial: plan, retrieve (local copies first), parse, record; search records' time values recorded when a search is saved; one header read path shared with `find_parents`, keeping everything a header says (`FileMetadataDoc`, axes); branch points derived per pair of axes, and the check on branch-time fixes; `ParentInfoSource` folded into `InformationSource` | 12c | done |
| [#85](https://github.com/esmporium/esmporium/pull/85) | **PR D** — the catalogue serves it, and the integration tests that were the point: `CatalogueEntry.time_ranges` (every range row of the version, as `TimeRangeRecord`s) and the branch points on the edge (`ParentLookup` / `Lineage.branch_points`), loaded on `needs_time_info` when a constraint `reads_time_info`; `preferred_time_range(records, wanted=…)`, `fits_on` and `branch_point_on` in `esmporium.datasets`, the whole chain judged on one kind of axis; `CatalogueWithTimeInfo` deleted; `MissingTimeFact.TIME_BOUNDS`; the loop tested offline and live (`end_to_end_live`, `make test-end-to-end`), and `scripts/covers_demo.py` | 12c, 12b | done — **this finished 12b** |
| [#87](https://github.com/esmporium/esmporium/pull/87) | **PR P** — parallel enrichment: the netCDF-4 reader fetches outside `h5py`'s lock (`held_only`, `BytesNotHeldError`, `fetch` on every byte source), so threads read together; `executors: Mapping[ReadLocation, Executor]` replaces `max_workers` and local copies are read through it too; `ReadBudget`, with `HEADER_READ_BUDGET` and `TIME_BOUNDS_READ_BUDGET` (32 requests), `header_budget` and `time_bounds_budget` on `enrich_by_id` and an over-budget reason naming them; `TRUNCATED_HEADER` and `UNSUPPORTED_FORMAT` end the route loop (`stops_this_file`); `LocalHeaderReadRecord`, and the read's cost off `FileMetadataDoc` | 12c | done |
| [#88](https://github.com/esmporium/esmporium/pull/88) | **PR E** — downloading by id: `download_by_id` and `plan_downloads_by_id`, with `download` and `plan_downloads` renamed `download_by_query` and `plan_downloads_by_query`; `enrich_datasets` renamed `enrich_by_id` (its `inputs` now `dataset_versions`), beside a new `enrich_by_query`; `download_planned_files`, the fetch half of both downloads, public so a plan can be looked at first; `find_parents` renamed `find_parents_by_id` with its ids required, the catch-up walk now passing `get_ids_of_versions_with_parent_info`; `SolveResult.download_by_id_inputs`, the versions a solve chose, parents included, with `enrichment_inputs` and `find_parents_inputs` renamed `enrich_by_id_inputs` and `find_parents_by_id_inputs` | 7, 23, 12c | done — **this finished 12c** |
| [#90](https://github.com/esmporium/esmporium/pull/90) | `any_of` and `optional`: `AnyOf`, `OptionalNode`, the `ABSENT` status; alternatives named in explanations; candidates looked up by `LookupKey` rather than role path; use cases 06, 07, 08, 12 and 18; scenes 7 and 8 of `scripts/requirements_solve_demo.py` | 13 | done |
| [#91](https://github.com/esmporium/esmporium/pull/91) | `scope` and `SameTimeRange`: `Scope` and `scope()`, which prefix every role below them; `SameTimeRange` (pass, degraded naming the shared period, fail); `ChecksItsRoles`; `walk_constraints`; what `Covers` and `SameTimeRange` share moved into `recorded_ranges.py`; use cases 02 and 16; scene 7 of `scripts/requirements_solve_demo.py` on `scope`, and scene 9; `scripts/ecs_demo.py`, ECS against live ESGF | 14 | done |
| [#92](https://github.com/esmporium/esmporium/pull/92) | `Sibling`: `Sibling` and `sibling_query`, the control found by facets (same model and physics index, preferably the same variant then institution, the variable reported the same way), ties left ambiguous; per-project `SiblingMatcher`s, overridable through `solve`'s `sibling_matchers`; sibling fixes (`SiblingFix`, `SiblingFixKey`, `sibling_fixes_from_mapping`) through `solve`'s `sibling_fixes`, re-exported from `esmporium.fixes`; `SameTimeRange` allowed on a leaf with a lineage; sibling queries in the search plan; parent `fixes_from_mapping` and `fixes=` renamed `parent_fixes_from_mapping` and `parent_fixes=`; use cases 09 and 10; scene 10 of `scripts/requirements_solve_demo.py`; `scripts/erf_demo.py`, ERF against live ESGF | 15 | done |
| [#93](https://github.com/esmporium/esmporium/pull/93) | CF calendar aliases are one calendar: `canonical_calendar` and `CALENDAR_ALIASES`, applied where a `TimeAxis` or `TimeDelta` is built; `FileTimeRange.calendar_raw` keeps the name as published | 14a | done |
| [#96](https://github.com/esmporium/esmporium/pull/96) | `Spans`: one dataset at least so long, optionally inside a half-open window of two `TimePoint`s, with an `ideal_at_least`; on a leaf with or without a lineage, refused as a scope's own constraint; the fixed-fields build check and `described_range` moved into `recorded_ranges.py`; use cases 01, 02 and 09; `erf_demo.py --transient` enriches and checks the control | 15b | done |
| [#97](https://github.com/esmporium/esmporium/pull/97) | `SpansFromBranchPoint`: the run's data starts exactly at its own `branch_time_in_child` (on its dated axis once bounds are read) and is long enough from there; read from the run's own header (`CatalogueEntry.own_branch`, `OwnBranch`), so no parent need be found; CMIP5 assumes its first bound; `enrich_by_id(parent_fixes=)`; `branch_time_in_child` fixes for CMCC-CM2-HR4 and KIOST-ESM; use cases 01 and 02 | 15c | done |
| [#98](https://github.com/esmporium/esmporium/pull/98) | sticky retraction: a version is retracted if any document said so, a node disagreeing is logged; `SearchRunVersion.retracted` folds the same way | 16 | done |
| [#99](https://github.com/esmporium/esmporium/pull/99) | version pinning: `DatasetRef` and `VersionPin` on the requirement, applied in `find` (never sent to the search, never to parents); `VersionFilter` replaced by `allow_retracted`; `one_version_only`; `FoundDatasets`; `SolveResult.version_pins()` and `notes`; `newest_first` ordering, also for parent versions | 16 | done |
| [#100](https://github.com/esmporium/esmporium/pull/100) | `ParentVersionFix` and `PARENT_VERSION_FIXES`: which release of the parent a child's link uses, applied by `find_parents_by_id(parent_version_fixes=)` and recorded as `ParentVersionChoice.FIXED` | 16 | done |
| [#101](https://github.com/esmporium/esmporium/pull/101) | `prefer` → `rank`: an ordered tuple of rankers stored by import path (`FacetRank`, your own), `version_rank` in `find` (`NewestVersion`, `LatestFirst`), ties reported never broken silently, `one_version_only` → `version_rank=()`, `facet_checks.py` | 17 | done |
| [#102](https://github.com/esmporium/esmporium/pull/102) | **18a** — aux links in the database: `DatasetVersionAuxLink` (one per data version and aux variable, `FOUND` / `NONE_FOUND` / `AMBIGUOUS`), injectable `AuxLinker`s (`SameRun`, `SameModelGrid`) with `AuxRanker`s offered, `find_aux_by_id` with one narrow search per model, grid and variable; `scripts/find_aux_demo.py` | 18 | done |
| [#103](https://github.com/esmporium/esmporium/pull/103) | **18b** — `Aux` in requirements: `Aux(variable, required)`, `with_aux`, aux roles below their leaf (`nbp.sftlf`, `control.nbp.sftlf`), `Catalogue.aux_of`, `NEEDS_FIND_AUX` with `find_aux_by_id_inputs`, `SolveResult.missing_aux`; `atmos`/`land`/`ocean` helpers and use cases 13 and 19; the 15b-18 plan docs moved into design notes | 18 | done |
| [#104](https://github.com/esmporium/esmporium/pull/104) | **18c** — `AuxFix` and `AUX_FIXES`: applied by `find_aux_by_id(fixes=)` before any linker, recorded with `source=FIX` and the fix's `why` | 18 | done |
| [#109](https://github.com/esmporium/esmporium/pull/109) | **19a** — no search request while the session holds a SQLite transaction: the file-access processor tells its observer after the page commits (and rolls a failed page back), `find_aux_by_id` and `find_parents_by_id` commit before each request; [the note on 19a to 19e](docs/further-background/deployment-fixes-19.md) | 19a | done |
| [#105](https://github.com/esmporium/esmporium/pull/105) | **19b** — `find_parents_by_id` carries on past versions the facts provider could not read, listing them in `ParentWalkResult.without_facts`; `NoParentFactsProviderError` only when no provider was given | 19b | done |
| [#106](https://github.com/esmporium/esmporium/pull/106) | **19c** — `find_aux_by_id`'s default search saves the aux datasets' files | 19c | done |
| [#107](https://github.com/esmporium/esmporium/pull/107) | **19d** — `SameModelGrid()` ranks by `CLOSEST_FIRST`, `FIXED_FIRST`, `NEWEST_VERSION` by default | 19d | done |
| [#108](https://github.com/esmporium/esmporium/pull/108) | **19e** — `build_health_selector` skips a host with 3 failed calls and none successful in the last day (`skip_after_failures`, `skip_within`); `aggregate_host_health(since=)`, `get_failing_hosts` | 19e | done |

R1 to E are [step 12c](#12c-enrichment-the-time-information-esgf-does-not-publish)'s,
and that section says what each one is for. A PR joins this table when it is planned
and is marked done when it lands.

## Why the order is what it is

Four things about this order are not obvious, and all are worth knowing about. The
`Needs` column says *what* blocks what; these are the reasons the sequence is what it
is rather than the other way round:

- **Data access tracking (step 6) comes before ancestry (step 10).** The obvious
  order is the reverse, with ancestry throwing file information away and `File`
  arriving afterwards. This way round, ancestry can link a fact read out of a file
  header to the file it came from as it goes, instead of us coming back to add that
  link later.
- **All the download work (steps 7-9) comes before ancestry (step 10) too**, which is
  step 6's argument applied one step further. Downloads and ancestry need the same
  brand-new layer -- pick a data node from the routes step 6 recorded, fetch over
  HTTPS, classify the failure, record node health, rank next time, retry then fall
  back to the next mirror -- and neither can skip it. The search side already has
  that shape for search APIs (`search/health.py`, `db/search_health.py`,
  `search_api_facade/selectors.py`); data nodes needed the twin.

  So the question was never "ancestry or downloads" but *which step should be
  carrying that layer while it is being built*. Downloads is the thin wrapper on top
  of it: a streamer, a path, a checksum. Ancestry is the thick one: parent-query
  generation, a fixes mechanism, a cross-dataset cache, recursion to a stopping
  point. Building the shared layer inside the thick step would have meant one PR
  doing two hard new things at once.

  Note the consequence for step 9: the deployment it describes wants to follow
  parents back to `historical`, which is ancestry, so that part of it has to wait for
  step 10 even though the downloading itself does not.
- **`Sibling` (step 15) came long after `Ancestors` (step 11).** Ancestors is
  what the live searches need (parents back to `historical`); siblings are not needed
  until the ERF use cases.
- **`SameTimeRange` (step 14) and `Sibling` (step 15) go back to back**, as two PRs.
  The ERF use cases compare a run with its sibling control over the same period, which
  is exactly the check `SameTimeRange` makes, so `Sibling` is the first thing that
  needs it.
- **Version pinning (step 16) and reworking `prefer` (step 17) go together**, as two
  PRs. Both live where `find` chooses which version an entry is: a pin is a filter
  ("only this one") and `prefer` a ranking ("this one if it is there"). `prefer` used to
  wait for `Aux`, on the grounds that by then we would know the candidate lists in
  every node type. That reason did not hold up: every node type's candidates come from
  the same `find`, as `CatalogueEntry`s, and `Aux` only adds more `find` calls, so
  the dependency was dropped.
- **Downloading at scale (step 19) waits for `Aux` (step 18)**, the last piece of the
  language our analyses need (cell areas, land and sea fractions), so what we download
  in bulk is chosen by requirements that can say everything they need. It does not
  wait for ingesting from a local source (step 22): it is monthly data, which step 9's
  rule (a clean archive, with only the expensive daily CMIP6 held back) already allows.
- **12a, 12b and 12c are one body of work split three ways**, which is why single PRs
  move several of them and why the three share a number. The split is by *kind*, not
  by order: 12a is the extension point (a protocol, with nothing shipped through it,
  which is what proves it is one), 12b is the constraint users actually want, and 12c
  is the information the archive does not publish and without which 12b can only ever
  answer against a hand-written catalogue. Building them in that order was right --
  the protocol could be proven without a constraint, and the constraint could be
  proven in memory without a database -- but none of the three is finished until
  12c's PR D runs 12b against a real one.

## Where we are, in a paragraph

**Phases 1 and 2 are complete.** Searching every API with every query class, recording
their health, parsing results into `Dataset`s, tracking what changes between searches,
summarising it, data access routes, downloads with node health and ranking, ancestry,
and `Ancestors` in requirements all work -- and the watched searches and the nightly
downloads off them run in `CMIP-Output-Tracking`, which is steps 5 and 9.

**Phase 3 is the requirement language, and 12a, 12b and 12c are done.** Enrichment
records the time information ESGF does not publish -- ranges, axes and branch points,
read from search records, filenames and file headers, in parallel and within a budget
-- and `Covers` answers against it, from search to an answer against live ESGF.
`SolveResult` hands the versions it chose to `enrich_by_id` and `download_by_id`.
Step 13 is done too, so a requirement can say "this or else that" and "this if it is
there", and step 14 is done, so one role can be used in several named parts and their
datasets checked for spanning the same period. Step 14a is done too, so two CF names
for one calendar count as one. Next is step 15; the order from there is in
the steps table, and the reasons are in
[Why the order is what it is](#why-the-order-is-what-it-is). **Phase 4 has not
started**: it opens with downloading monthly data at scale on the server (step 19)
once `Aux` lands, and step 20 (data loading) wants a design pass of its own before it
is picked up.

## Before the two plans merged

Everything below landed before this file became one numbered sequence, so it is
recorded by its old track number rather than by a step. The search-and-database track:

| Was | What landed | PR |
|---|---|---|
| PR1 | Search, against all our query classes and APIs | [#14](https://github.com/esmporium/esmporium/pull/14) |
| PR1.5 | Search API health recording | [#16](https://github.com/esmporium/esmporium/pull/16) |
| PR1.7 | Picking an API using recorded health | [#18](https://github.com/esmporium/esmporium/pull/18) |
| PR2 | Parsing results into `Dataset`s | [#25](https://github.com/esmporium/esmporium/pull/25) |
| PR2.2 | Tests that `other_terms` reaches the request | [#37](https://github.com/esmporium/esmporium/pull/37) |
| PR2.5 | Pagination | [#40](https://github.com/esmporium/esmporium/pull/40) |
| PR3 | The `search` entry point, and parallelisation | [#41](https://github.com/esmporium/esmporium/pull/41) |
| PR3.3 | Splitting `search.py` into a package | [#42](https://github.com/esmporium/esmporium/pull/42) |
| PR3.5 | Concurrent saving, dataset clashes under races | [#43](https://github.com/esmporium/esmporium/pull/43) |
| — | Facade fixes, `get_n_matches` moved onto the APIs | [#49](https://github.com/esmporium/esmporium/pull/49) |
| — | Keep both ESGF-NG mirrors' documents (`search_host`) | [#54](https://github.com/esmporium/esmporium/pull/54) |

The requirements track, whose `R` numbers are its own and have **nothing** to do with
step 12c's corrective PRs R1 to R3:

| Was | What landed | PR |
|---|---|---|
| R0 | The design note, [docs/further-background/data-requirements.md](docs/further-background/data-requirements.md) | [#44](https://github.com/esmporium/esmporium/pull/44) |
| R1 | Entries, facets and matching (`CatalogueEntry`, `Catalogue`, `matches`) | [#46](https://github.com/esmporium/esmporium/pull/46) |
| R2 | `Leaf`, `all_of`, `Requirement`, `.where()` | [#47](https://github.com/esmporium/esmporium/pull/47) |
| R3 | `solve` — the skeleton closed | [#48](https://github.com/esmporium/esmporium/pull/48) |
| R4 + R12 | `search` takes a `Requirement`, `to_search_plan`, `DatabaseCatalogue` | [#51](https://github.com/esmporium/esmporium/pull/51) |

`PR3.6` and `PR3.7` are gone from the list of work: `PR3.6` was "go and do the
requirements plan", which is what `R0`–`R4` were, and `PR3.7` was "use `Requirement`
in search", which is what `R4` did. `PR3.7`'s one remaining idea — auto-generating a
requirement's name with a timestamp — is no longer wanted:
`Requirement.name` is required and chosen by
the user, so there is nothing to generate. What is left of `PR3.7` is the name-clash
handling, which is part of step 3.

Every PR number in this file is taken from the `changelog/<PR>.<type>.md` fragment
names, so they should be right, but they were not checked against GitHub -- worth a
glance.

---

# Phase 1 — watch what changes

The loop in the diagram above closes today, but nothing yet *remembers* an answer, so
nothing can tell us what changed. This phase makes a search's results comparable over
time, makes the comparison readable, and then points it at real data on the server.
Steps 1 and 2 come first because they are small and because step 1 covers a path
(`other_terms`) that steps 3–5 will lean on.

## 1. CORDEX integration test: `other_terms` from search to solve
DONE: See PR #57
*New step.*

`other_terms` is the one path where a facet travels from the user to the search API
with no translation and no checking, and it is now also a path through grouping
(`group_by_other_terms`),
tie-breaking (`prefer_other_terms`)
and matching (both catalogues). [#37](https://github.com/esmporium/esmporium/pull/37)
checked only the first hop — that the same request gets built — and unit tests cover
each later hop separately. Nothing yet runs the whole length of it.

CORDEX is the honest test case, because `cordex-cmip6:driving_source_id` is a real
facet that no `Dataset` column holds and that no query
class names, which is exactly the situation `other_terms` exists for.

- [ ] add an integration test that searches for CORDEX data with a leaf constrained
      only through `other_terms`, saves the results, and then solves against
      `DatabaseCatalogue`, grouping on
      `cordex-cmip6:driving_source_id`
    - the assertion that matters is that the driving model reaches the solver's group
      key, having been read back out of a stored search document rather than a column
    - mark it opt-in, like our other network tests
- [ ] while we are here: check the value of `project` CORDEX data actually comes back
      under on each facade, and that our facade selection sends a CORDEX query
      somewhere that answers

This step is also a demonstration of the expensive shape named in step 2: a leaf
constrained only through `other_terms` cannot become SQL, so it pulls every row the
versions filter allows, and every stored document with it.

## 2. Make `find` ~6x cheaper (`needs_facets`)

DONE: See PR #58

*New step.* The note this comes from is in
`src/esmporium/db/database_catalogue.py`, above `_documents_by_dataset`:

> The cost is one fetch plus one JSON parse per stored document per `find`, and it is
> the bulk of a `find`: measured over 20,000 datasets with one 57-key Solr document
> each, the fetch-and-parse is ~59% of the time and flattening ~25%, so skipping the
> documents entirely would be roughly a 6x saving. We cannot skip them from here,
> because `Catalogue.find` is given a query and not the `group_by`/`prefer` which
> decide what else will be read. Giving it that — e.g.
> `find(query, *, needs_facets=...)` — is the optimisation to reach for, and it is a
> change to the protocol, so it is not done here. Note also that `solve` calls `find`
> once per leaf and then once per leaf per group, so the repetition matters more than
> the parse does.

A 6x speed-up is worth having now rather than later, because every step from here on
runs `solve` more often and over more rows: step 3 solves the same requirement
repeatedly to diff the answers, step 5 does it on a schedule on the server, and
phase 3 adds node types that each solve more leaves.

- [ ] add `needs_facets` to the `Catalogue` protocol
      and to both implementations. `InMemoryCatalogue` can ignore it; the point is
      that `DatabaseCatalogue` can skip the document fetch and parse entirely when no
      document-only facet is wanted
- [ ] derive what is needed from the requirement (the leaf's query, `group_by`,
      `group_by_other_terms`, `prefer`, `prefer_other_terms`, and whatever
      `versions` needs) and pass it down
      from `solve`
- [ ] deal with the repetition too, since the note says it matters more than the parse
      does: `solve` asking the same `find` once per leaf and then once per leaf per
      group is work we should be able to do once

Tests:

Unit tests:

- [ ] a catalogue spy asserting that no documents are read for a requirement that
      needs no document-only facet, and that they are read when one is wanted
- [ ] the same requirement gives the same `SolveResult` whether or not the documents
      were skipped — this is the test that stops the optimisation changing answers

Not a test:

- [ ] a demo script we can run against a populated database to confirm the saving is
      real, in the style of `scripts/requirements_solve_demo.py`. Numbers in the PR
      description, not in an assertion

## 3. Track changes in search results
DONE: See PR #59

*Was PR4.*

Tracking changes in search results over time by tracking `Requirement`'s in the database

In the database, if a user tries to perform two searches which are the same `Requirement`, but they only differ by name,
the user should be able to choose what happens:
a) the name of the search is overwritten in the database
b) an error is raised
c) the search goes through but the old name is kept.
Make raising an error the default: we don't want people losing the ability to find the old name of their search by accident
and we don't want to support multiple names for a given search. Use an Enum (maybe best `StrEnum`) to represent the different options.

Check that we can track searches (i.e. `Requirement`'s) in our database
Check that we can repeat a search, given its `Requirement`'s ID or name (a user set thing) alone
Check that we can identify when, for a given search (i.e. `Requirement`),
metadata associated with a Dataset changes e.g. a Dataset goes from being not retracted to retracted

`canonical_json` and
`requirement_hash` (from R2) are the
primitives this is built on: the hash is the identity a stored requirement is found
by, and the name is the label a human uses. "This requirement became satisfiable" is
the difference between `solve` at t1 and `solve` at t2, so the snapshot of a solve is
the other thing worth storing.

This is also the step to consider the ramifications of search results returning different facet values for the same facet (i.e. the reason we include search_host)
Need to think about this though... perhaps that is more for different hosts than different search on the same host...

Tests:

Unit tests:

- [ ] handling of clashes in names (unit test because this logic test should be able to be done without a database connection if we get the abstraction right)
- [ ] passing of clash handling parameters from `search` down to low level functions (use mocking so this test is only checking parsing, not other behaviour)

(maybe we'll move some of the integration tests below in here if we can make them fast enough)

Integration tests:

- [ ] update existing tests to handle `search`'s new API
- [ ] searching with two requirements that only differ by name raises by default (parsing and other behaviour handled above)
- [ ] `search` tracks the search (i.e. `Requirement`) in the database
- [ ] we have a `rerun_search_esgf`, which works based on the requirement's name or ID alone (not sure if we need a specific function for this or we just make `search` handle requirement names, let's think about it). Re-running records the information required to see how dataset entries have changed over time
    - there's probably quite a few cases to consider here e.g. new dataset version, version goes from not retracted to retracted, dataset is no longer available (should never happen, because ESGF returns retracted and not retracted results by default, but it might look like data disappeared if a user set retracted=false in their search)
    - all of this tracking behaviour should also work if we just call `search` again with the same requirement (i.e. there should be some common path between the two, if we keep `rerun_search_esgf` and `search` separate)

## 4. Nice summaries of results and of changes

*Was PR5.*

Helpers for making nice summaries of search results and changes in search results over time.

Let's put these helpers in esmporium, they're cheap and useful to others.
Let's drive their development based on what we see in the 'live' watch above (step 5).
I expect we'll just want to be able to convert search results to pandas' dataframes
because then we can just use tools like https://pypi.org/project/pandas-diff/
(although maybe there is a smarter, database native way to do this rather than going through pandas...).
Then we'll also have nice formatters, which initially we'll just put in our 'live test' repo
but we can move out into `esmporium` core when we're happy with them.

Tests:

Unit tests:

- [ ] Start from whatever intermediate changes object our low-level functions return (which I assume we'll need to have) and then run the formatter and check the formatted output
    - I would do this with pytest regressions by just saving the formatted output to a file, that is the easiest way to check output and changes over time in my experience (better than hard-coding strings to compare to in tests)
- [ ] parsing of formatting and other options through the higher-level API

Integration tests:

- [ ] Pre-load a database, then get the summaries
    - this is the kind of function we would use in our 'live tests' repository
    - this test is testing the actual function we care about: given I have a database, get me the summary
    - here we only test one path through (e.g. our default)
    - the unit tests then cover all the formatting options and behaviour and parameter parsing so we end up being confident that all the functionality works, without having to run lots of expensive integration tests

## 5. A live pattern-effect watch on the server, emailing us

DONE: in the `CMIP-Output-Tracking` repository, not here.

*Was PR4's live tests, narrowed to one search.*

Set up a search for pattern effect on the server and start emailing ourselves and see
what happens. One search, running for real, is what will tell us whether steps 3 and 4
produced something useful — and it is cheap to extend once it works.

- [x] set up a new repo and, on the CMIP6 server, set up the pattern effect search as
      a 'watched' search. Once a day, re-run it. If there are changes, email you and me
- [x] see what happens: the formatters in step 4 should be driven by what these emails
      make us wish for

Then: we will add other searches as our requirement specification functionality
improves. The queue, in the order the requirement language will make them expressible:

- [ ] Pattern scaling search: monthly tas for historical plus any of the `scen7-` experiments
    - email you, me and Spencer
- [ ] Malte search: CMIP7 daily and monthly for any experiment for the following variables: clt-evspsbl-hurs-huss-mrso-pr-psl-rlut-rsds-rsdt-rsut-rtmt-sfcWind-tas-tasmax-tasmin-ts-uas-vas
    - email you, me and Malte
- [ ] Gregory search: (you know this one)
    - email you and me
- [ ] Gang's search: (need to ask him)
    - email you, me and Gang

---

# Phase 2 — get the data

Everything in phase 1 is about metadata we already have. This phase adds the rows
below `Dataset` that say where the bytes are, how datasets are related to each other,
and what we have actually pulled down — and then starts pulling it down.

## 6. Data access tracking

*Was PR7.* Note the swap: this now comes **before** ancestry (step 10), so that
ancestry can record which file a fact came from while it is reading it, rather than us
adding that link afterwards.

Adding File i.e. data access tracking

Note that I think we should call this data access rather than file in preparation for the day when some data is made available by e.g. zarr archives, which aren't really 'files' in the way we normally think about it.
This probably means we'll need a DataAccess table with a type column, and only 'file' types have links to a `File` table (which then has further links to a `FileAccess` table). Other types would have different access patterns and information.

*What was built instead, as of PR62:* `DataAccess` has **no type column**, and there
is no `FileAccess` table. `DataAccess.file_id` is nullable and that is the
discriminator — set means "this route serves one file", `NULL` means "this route
serves the whole dataset version" — so the only question a reader has to ask is
"file, or version?" rather than learning a type vocabulary first. What a type column
would have carried instead became two orthogonal columns, `service` (how the bytes
move) and `container_format` (what the bytes are), because a kerchunk reference set
is fetched over plain HTTPS and opened as zarr, so one column cannot say both. A
zarr or icechunk store needs more than a URL to open, and that extra information
arrives inside the API's own description of the route, which is kept verbatim in
`DataAccess.raw_json` — so it needs no column of its own until something is actually
published.

Use the old mermaid diagrams to help us think through the objects and tables we want (https://mermaid.live/edit#pako:eNqVV2- [ ]2zYQ_iuEvsTBbCOxncRxsAFBg67F2ixogg0YAgg0dbLZSKRKUmlcJ_99d5TkyBHtrf4kkvf63KvXkdAJRLMIzJXkC8Pze8XwdwvciOWXUrHn58FArxl-foZ8DsYuZcFmzIDQJrE7qK-44xbcuyVXC0BqofOidFCT169viP9C2VIrpL6Pltyyx-ps76MtroZsm_mTFtw13BbMIyQMTwqd-w8B72UGG50pHvbSP4esLbgB5eLa4PgBVo0IL7yl6FIIsNYzJfq7yjRP-BxJUqPzLk9Q2RJ4AoYVyKEdeuk0Mb6Nw7q6oJ9UjsmE3fzxemWdkWrBbAEi_mpR8H2ktMl5Ji1K_FaCWV2wRKYpQyglWNZyqcUPKik0io9Lk23rU2Uep7pUSffaOm0g6driuCvt63XCHTiZAxMG8DOJuevwOL5Ay3VBgecZEzzLEJmMzyFjPQUYD0zTb6VEfYeN-S_bKbjuCM25dWBijxhKr4M6YJfXVz6dBh-vEyjQdQx5ABOMy1cQXVulsk66kkxF2V33dWkEhF7gqcAY5JRggddHbiTHJ-90-BXzK8Tpdj0sjEx2yEsJTlBi1XlROpcYg9iA1Zn3MgR3k8frIDxceQQq3H9tBeKXphcE8E4qyVR07D0xDn5rtA03EgJ8tUQqREyv-vYCEcskXSQMi9qCL06nGff52GepNhgq45C2LXOudUYpbhE37HJuO-tJqfwBnUusBuynsU7jqu10UqnTVt56WOM5bKPXu3VQsMkFahHZsPHzMJSqlfytBCM8QGT4krCq0wy0ylYsB8cJatajVsXuPny8bUQfVG1zj4b9SVoT7a6AmoALJx-lW4VI5gbdX8bUMGKp4oqjQ1U5FJMHHnIPKY4LnTqGoFLjHcrkgmr4ERQBynT62mkbDMKtZDOB1rtyzavzyY1h3BvEHXkeU_8JNXKwizRuKsEH0S2h6lbU42UqBY2AXkvFM70eBpLYQJFJwcM6CGAUkRc09TA3vEGvtwG7Df_ejJgvl3-zDVNtLQ4YGlks0YL1HgAKy8h0eMJooym2zNzb1u3n47pTTU3jsKUxeoFleMEUjhSDg4Fw77WC0PcJq3geTNqfq7eAgEY4skqaEohmxrgwGid_ja5tswV7RC1LLEE82DLvtm_DxQN-hKqhznPunLEN-IQqGYbVusj0nCzCZzmnrYz1DkK1fhBCp11D3G8zgSqq1hysJXTblTiWV-g438JqM99rgfS-mfGtSNcb0_-IdwDSTZE3caxLfF99dUczbpNSUDQ_3N3d3NJuadgz-_MGrq8ub_Drd8SztAGZW2tRkxzWb134hAKrw0DjOlGtgbiE_WxJeh99zW_V-_5SxM_XUiQJrTrclFvUj2gXiGbOlNCPcsANkY6RD4ZPqRxR98ssNw_ERzwFV_9onTdsRpeLZTRLeWbxVBYU-PqvxoaEtinzDvdFF83OpudeRjRbR0_RbDA6Hw8no9Px6Gg8PR-NJuN-tMLr8dl0OB6fjKfjk-Oj0dHR5KUf_fBqj4fj6en5-PTkaHI8GZ-Npmf9CBKJa-fn6q-O_8fTj3jp9O1KicqKl38BECNB5A).

We want to avoid lots of project-specific fields if we can, but some might just make sense to keep (more tables, more problems, but maybe necessary).

Tests:

Unit tests:

- [ ] we can parse ESGF1 and ESGF-NG's raw JSON information about files into DataAccess, File, FileAccess etc. objects

Integration tests:

- [ ] Do a search query that gets file information from an ESGF API, assert that the expected data access information and links appear in the database
    - do this on all combinations of ESGF-1 ESGF-NG and CMIP5/CMIP6/CMIP7. Yes, that's more expensive, but it's also the key test so we are happy to pay that price

## 7. Downloads

*Was PR8.*

Two things step 6 found out by opening the routes it had recorded, which this step
needs before it writes anything (both are written up on
`esmporium.datasets.ContainerFormat`, with dates):

- **`container_format` is a routing hint, not a complete instruction.** `netcdf` is
  two on-disk formats -- classic and netCDF-4/HDF5 -- which need different readers,
  and ESGF serves both. So a download has to read a file's first four bytes to know
  how to open it, even though the route is already classified. Our records of netCDF
  routes were otherwise checked and correct: a `HEAD` returned exactly the `size` we
  had stored, and the file opened over HTTPS without being downloaded first.
- **Every kerchunk route ESGF-NG advertises is dead** (twelve of twelve sampled, 404,
  re-checked 2026-10-27). Virtual access is announced and not served, so a download
  step which believed the advertised `access` list would fail on every one of them.
  The whole-version branch of the model is not wrong -- the assets really are
  published -- but nothing can be fetched through it yet.
- **The DRS path is this step's to build, not the database's to store.** `File` had a
  `local_path` column holding the publisher's DRS-relative path; it was dropped,
  because it is the dataset's own project-specific id with its dots turned into
  slashes, plus the version and the filename, all of which are stored already (3761
  of 3761 live STAC file assets reconstructed exactly, 2026-10-28). It was also empty
  for every CMIP5 file and for any CMIP6 file a Solr host answered about, since Solr
  publishes no equivalent -- so a download step reading it would have worked for
  CMIP7, sometimes for CMIP6 and never for CMIP5. Deriving it works for all three,
  and where a file goes on *our* disk is this step's decision anyway.

Downloads
Tracking node health
Auto-preferencing nodes (but overridable by users)

Maybe too big and should be split, perhaps:

1. downloading a single file in isolation
1. tracking node health
1. parallelisation and (re-)queueing (will also require a basic selector function)
1. auto-selecting nodes based on health (fancy 'selector' function)

*What was built, and how it was split:* the four-way split above became **three of
four in one PR, with parallelisation left out**. The first, second and fourth went
together because they are one layer wearing three hats -- you cannot rank data nodes
without health, and health is only recorded by something that fetches -- while
parallelisation is genuinely separable and is next.

The package is `src/esmporium/downloads/`, mirroring `search/`:

| module | the search twin |
|---|---|
| `health.py` (`DataNodeCall`, `fan_out`) | `search/health.py` |
| `retry.py` (`build_download_retrying`) | `search/retry.py` |
| `fetching.py` (`fetch_to_path`) | `search/search/firing.py`'s `fire` |
| `selectors.py` (`DataNodeSelector`) | `search_api_facade/selectors.py` |
| `run.py` (`download_files`) | `search/search/run.py` |
| `routes.py`, `paths.py`, `errors.py` | — (new concerns) |
| `db/download_health.py` | `db/search_health.py` |
| `db/downloads_to_database.py` (`download`) | `db/search_tracking.py`'s `search_and_track` |

Six things are worth knowing, because four of them are departures from what this step
guessed and two are facts about ESGF we only learned by downloading:

- **Health is read over a *window*, and a selector can refresh itself mid-run.** This
  is the one place downloads genuinely needed something search does not.
  `build_health_selector`'s docstring says health "is read *once*, now, when the
  selector is built", which is right for a search measured in seconds and wrong for a
  download measured in days -- a selector built on Monday is still sending files to
  Monday's best node on Thursday. So `aggregate_data_node_health` takes `since`
  (default a week) and `build_refreshing_data_node_health_selector` re-reads on a
  timer (default three hours), lazily, with an injected clock so it is testable in
  milliseconds. Wire the observer up and a long download learns from its own
  experience as it goes.
- **Download health is ranked on reliability first, then throughput**, where search
  ranks on median response time alone. A node serving at 80 MB/s one time in five is
  worse than one serving at 20 MB/s every time, because each failure costs a timeout
  before you find out. It is also measured as *throughput*, not latency: the
  prototype wrote two nodes off as dead on a header-read timeout, and both then
  downloaded 2.1x and 3.9x faster than the probe suggested.
- **There is no default *ranking* of data nodes, on purpose.** Search ships a
  hand-curated ordered list of index nodes. There is no honest equivalent here: which
  data nodes hold a given file varies per file, and before anything has been
  downloaded there is nothing to rank by. So `DEFAULT_DATA_NODE_SELECTOR` does only
  the two defensible things -- drop what cannot be fetched, prefer HTTPS -- and
  otherwise keeps the caller's order. `build_data_node_list_selector` takes your own
  ranked list (with `only_listed=True` to pin a download to nodes you trust), and the
  health selector is what to use once there are measurements.
- **The DRS path is one layout for every project, and it is ours rather than a
  reproduction of anyone's.** This step already decided the path was ours to build;
  what it did not know is that reproducing real DRS is *project-specific*. The "3761
  of 3761 reconstructed exactly" result above is a CMIP7/STAC measurement; CMIP5's
  DRS puts the variable *after* the version, and one CMIP5 `id_project_specific`
  covers several variables. Faithful reproduction therefore needs per-project logic,
  which belongs on a facade or parser rather than in a path helper. So the layout is
  `<id_project_specific with dots as slashes>/v<version>/<filename>`, every component
  of which is `NOT NULL` in our schema -- so there is no path by which a missing
  facet becomes a literal `unknown` directory, which is what the prototype's
  `drs_path` did. `PathBuilder` is the seam for anyone who needs the publisher's real
  DRS.
- **ESGF sometimes publishes metadata that does not match the file it serves, and
  that needed its own outcome.** Live CMIP7 `areacella` for
  `CanESM5-1 piControl r1i1p2f1` is published as 52,597 bytes with one SHA256, and
  its data node serves a *complete*, valid netCDF-4 file of 44,638 bytes with a
  different one -- its URL carries an older version than its siblings, ten of which
  agreed exactly (2026-11-02). The node is behaving correctly; the publication is
  wrong. So `DownloadOutcome` distinguishes `SIZE_MISMATCH` (the node served exactly
  its own `Content-Length`, and the *index* is what disagrees) from `SHORT_READ` (the
  transfer was cut off). Only the second counts against the node. Collapsing them
  would have let every mis-published file slowly retire a healthy replica from the
  health ranking -- and since we rank nodes by health, that would steer downloads
  *away* from working nodes.
- **Authentication is a seam, not an implementation.** `fetch_to_path` and `download`
  take an `httpx.Client`, which carries a client certificate or credentials natively,
  so an authenticated download needs no new code here. A `401` is classified
  `NEEDS_CREDENTIALS`: recorded, never retried, and never held against the node. Note
  the ambiguity, which is written up on the enum: a node refusing an unauthenticated
  request *may* answer 403 instead, which we cannot tell from rate limiting without
  guessing at body text. (For what it is worth, `esgf-scraper` solved this with
  `pyesgf`'s `LogonManager` -> OpenID -> an X.509 cert at `~/.esg/credentials.pem`,
  which is exactly what an `httpx.Client(cert=...)` wants.)

Two tables were added: `DataNodeCallRecord` (append-only, one row per fetch *attempt*,
with throughput -- a general measure of ESGF data node health, not just download
bookkeeping) and `Download` (one row per `File`, with
`QUEUED/RUNNING/DONE/FAILED/GIVEN_UP`, a cumulative `attempts` and `last_error`). The
status column is what makes the queue durable: the prototype had no non-terminal
status at all, so it recomputed its work set by walking the disk on every run, and it
*overwrote* `attempts` with the current run's count -- so a file that had failed
twenty times looked like one that had failed once.

`scripts/download_cmip7_demo.py` runs the whole thing against live ESGF and prints
each stage. On the day it was written it fetched 6 CMIP7 `tas` files, 103 MB, all
SHA256-verified, at 0.55-0.87 MB/s per file.

Tests:

Unit tests:

- [ ] parsing of parallelisation and node preferencing options from high- to low-level functions
    - the node preferencing half is done (`tests/unit/downloads/test_selectors.py`): a
      selector threads from `db.download_by_query` through `download_files` to `download_file`,
      and an injected list or health selector is honoured all the way down.
      Parallelisation options do not exist yet, so that half is the next PR's.
- [x] automated node preferencing logic
    - e.g. when a node is marked as dead, what controls whether one node is picked over another
    - we should be able to do this with a mock node health table/object so it is only a test of the preferencing logic, free from actual database calls
    - done exactly that way: `rank_by_reliability_then_throughput` is tested against
      hand-built `DataNodeHealth` objects with no database in sight, and separately
      against real recorded rows. Also pinned: a node we have never used is tried,
      just not first; a 404 or a 401 does not count against a node; and the
      refreshing selector notices a node going bad mid-run (with an injected clock, so
      it takes milliseconds rather than three hours).
- [x] preparation of download calls
    - my assumption is that we'll a flow something like: 1) specify the data of interest (maybe using a query object, maybe something else) 2) find all the datasets in the database that match 3) identify datasets that aren't available locally 4) put those datasets in a queue 5) do the downloading 6) update the database with the local download information
    - we can test the flow up by mocking out step 5, so we should be able to make this test very fast and cheap but still check all the key pieces of logic along the way
    - the flow is exactly that, and it is `plan_downloads_by_query` -> `queue_downloads` ->
      `download_files` -> `record_result`. Tested both with step 5 mocked and with it
      replaced by an `httpx.MockTransport`, which turned out to be just as cheap and
      checks more. The query object is the *same* one a search takes, so "download
      what I searched for" needs no translation.
- [x] handling of node failures and other responses within the download call
    - mock out the actual node responses with specific behaviour (e.g. a node that fails after a given amount of time, a node that returns a 404)
    - make sure that the behaviour is handled correctly
    - should be able to keep this as an integration test, as we can just adjust the failure tresholds and 'slow response' times together so the test only waits e.g. 1 second before declaring a node as a failure but we have confidence about this 'identifying failing node' and config (so have at least some confidence that a failing node can be handled)
    - done as **unit** tests rather than integration ones, which is better than this
      asked for: `httpx.MockTransport` says exactly what the node does, so no
      thresholds have to be lowered and nothing waits at all. One test per branch --
      404, 410, 401, 403, 429 (with and without `Retry-After`), 503, 500, 418,
      connect timeout, read timeout, connect error, protocol error, truncated body,
      complete-but-wrong-size body, bad checksum -- plus the retry policy and mirror
      fallback on top. The whole download suite runs in 0.2s.

Integration tests:

- [ ] actual downloading in parallel
    - [x] populate a database with say 4 entries, then call download in a way that should only download two of them
    - [x] pick files/datasets we know are small (e.g. areacella files or setting this up in a way that means we only need to download two years of EC Earth data, which is in one year files that are tiny)
    - [x] actually download them
    - [x] check that the data is there, the database state is as expected etc.
    - **in parallel** was the one part outstanding when this was written, and step 8
      ([#64](https://github.com/esmporium/esmporium/pull/64)) is it.
      Everything else is done sequentially in
      `tests/integration/downloads/test_download_live.py`, opt-in behind
      `--run-downloads-data` / `make test-downloads`. `areacella` turned out to be the
      right call: CMIP7 `areacella` is 52,593 bytes, so the live test runs in about
      7 seconds. It also checks the second run downloads nothing, which is what makes
      step 9 safe to point at a nightly watch.

Not included:

- integration tests that hit a node we are confident is failing. I hope we can get the confidence we want from unit tests and can avoid having a live 'node failure wait' test. Let's make a note that we may want to revisit this decision in the test file
    - held to: there is no such test, and the note is in
      `tests/integration/downloads/test_download_live.py`'s module docstring. It also
      says what this leaves untested, which is worth knowing -- whether our
      *classification* matches what real broken ESGF nodes do. We have assumed, for
      instance, that an unauthenticated request for restricted data answers 401 or
      403, and a real node may do something else entirely.

## 8. Download parallelisation and per-data-node caps

*New step, split out of step 7.*

Step 7 is deliberately sequential. The seams parallelism needs are already in place,
which is most of why it was worth separating:

- `download_files` takes an `httpx.Client`, which is safe to share between threads;
- `record_data_node_calls` opens a fresh session per call and commits it on its own,
  so it is already thread safe;
- every database write goes through a function taking a session, and `db.download_by_query`
  already writes one row per file in its own transaction;
- `configure_sqlite_for_concurrency` already makes concurrent writers take turns, and
  `search` already proves the `ThreadPoolExecutor` pattern against it.

What this step adds:

- a `max_workers` on `download_files`, mirroring `search`'s;
- a **per-data-node cap**, which search does not need and downloads do: a hundred
  workers all pulling from one node is how we get ourselves rate limited, and
  `BLOCKED` already exists to notice when that happens;
- re-queueing, so a file that fails is picked up again within the same run rather
  than only on the next one.

What to be careful of, from reading the prototype: it grew an AIMD congestion
controller, data node eviction, affinity clustering and pre-flight liveness probing,
roughly 330 lines of generic scheduler, and **none of it ever fired against the real
network** -- its live runs totalled 9 files with zero timeouts, zero blocks and zero
mirror fallbacks. Start with a fixed cap and a thread pool; add adaptation only if
measurements ask for it.

## 9. Deploy downloading off the watched searches

DONE: in the `CMIP-Output-Tracking` repository, not here, like step 5. What esmporium
owes it is the library half, and the notes below are that: they are what the deployment
relies on, so they are the things not to break.

*New step.* Step 5 watches; step 7 can download; this is the two wired together on the
server, triggered off what the watch finds.

*Unblocked as of step 7.* The download half is `db.download_by_query(engine, query, root)`,
which plans, queues, fetches and records in one call -- the twin of
`search_and_track`. Three things about it matter for a server deployment:

- **It is safe to re-run.** A file already `DONE`, still on disk and still the right
  size is not planned again, so a nightly job does not re-pull the archive. That is
  checked by a live test.
- **It is resumable.** One row is written per file as that file finishes, in its own
  transaction, so a run killed on day two keeps day one. An interrupted transfer
  leaves a `.part` which the next run continues with a `Range` request.
- **Pass the refreshing health selector.** On a multi-day download, use
  `build_refreshing_data_node_health_selector(engine)` with
  `observer=record_data_node_calls(engine)`. The attempts the run records are what
  its own next refresh reads, so it moves away from nodes that go bad while it is
  running.

Still missing for a real deployment: a decision about disk. Nothing here caps total
size, and `plan_downloads_by_query` will happily plan a petabyte -- the only guard is that it
tells you how many files first, and `download_summary` tells you what is outstanding.
(Parallelism was the other gap, and step 8
([#64](https://github.com/esmporium/esmporium/pull/64)) closed it.)

One convenience this will want: **`download_by_id`**, which is
[step 12c](#12c-enrichment-the-time-information-esgf-does-not-publish)'s **PR E**
([#88](https://github.com/esmporium/esmporium/pull/88), done): solve, then
`download_by_id(engine, result.download_by_id_inputs, root)`.
`plan_downloads_by_query` takes the same query object a search takes, and a facet query cannot
name a list -- `facet_filters` refuses anything outside `DATASET_FACET_COLUMNS`, and a
facet query is a cross-product, so asking for two specific datasets returns four. An
id-based entry point is the only correct answer, and the ids it takes are version ids
(an entry's `id` since PR R3, [#79](https://github.com/esmporium/esmporium/pull/79)),
which is what a download is of.

We're going to be a bit stupid about this and just do a clean archive. The reason is that the logic for ingesting data that is already available locally will be tricky and I don't want us to get delayed worrying about that headache: downloading is not that expensive and we have to do it for CMIP7 anyway. We just need to be a bit careful to not re-download anything really expensive i.e. let's not start downloading any daily CMIP6 data until we have the 'ingest from local' functionality working (steps 22 and 23).

As soon as this and downloading lands, I would like to spin up and start doing tracking and downloading for scenario tas
(but only following parents back up to historical, not piControl):
I'm going to need it for a paper and it's a nice simple use case.

- [x] download data for the live searches in step 5 (except for Malte's daily data,
      let's check with him before we start downloading anything as we might actually
      run out of space if we do that)

---

## 10. Dataset ancestry

*Was PR6.* The "Not included: the File class, we will add it next" note that used to end
this step no longer applies — step 6 landed first, so file information is already
there and a fact read out of a header should be linked to the file it came from as it
is read.

Finding dataset ancestry

Note that this is currently huge.
Before we start implementing, let's think about how to split this up, perhaps:

1. functionality to find a file that belongs to a dataset
1. functionality to retrieve the header of a file (also includes tracking of node health for this retrieval and the same 'selector' idea as we have for search)
1. addition of information only accessible from file headers to dataset entries in the database (with the link between that information and the file it came from, which step 6 has made possible)
1. generation of a 'parent query' from a dataset in the database
1. (not needed, but noting): executing a parent query search and parsing results
1. linking parent and child datasets in the database
1. recursion i.e. adding ancestry back to a given level/experiment
1. caching/fast-path i.e. ensuring that we don't query again if we have information already or can get information from another dataset in the database (e.g. if we know parent for tas, we can use that to generate the parent query for rsdt, we don't need an rsdt file)

Also keep in mind that the above is very ESGF1 specific, the flow will likely be quite different for ESGF-NG so we'll need to think about that as we go too.

Will require adding the parent information to our dataset version table
Will require adding the file header query logic and parallelisation and node selection and health monitoring too
Will require adding some concept of fixes (initially do it in this package e.g. `src/esmporium/fixes`, can split out later) so we can inject corrected metadata on the fly

*Smaller than it was, now step 7 has landed.* "node selection and health monitoring"
is **done and reusable**: `esmporium.downloads` has the data node selection, health
observation, retry policy and failure classification, and
`db/download_health.py` has the recording and ranking. Ancestry should reuse those
rather than grow its own, which is exactly why downloads was moved in front of this
step (see the ordering note at the top).

What is genuinely left for this step is the part that is about *ancestry* rather than
about data nodes:

- reading a header, which step 7 deliberately does **not** do. `fetch_to_path` writes
  whole files and verifies digests; it never opens one, imports no netCDF library, and
  has no "fetch me just the first few KB" mode. That boundary is what kept step 7
  small, so this step adds the ranged read rather than finding one waiting for it.
- parent-query generation, the fixes mechanism, the recursion, and the cross-dataset
  fast path.

Two things step 7 learned that this step will meet:

- a `netcdf` route is two on-disk formats (classic and netCDF-4/HDF5) and the magic
  bytes have to be read to tell which, so a header reader cannot trust
  `container_format` alone. For what it is worth, every CMIP7 file downloaded so far
  has been netCDF-4 (`\x89HDF\r\n\x1a\n`).
- ESGF's published metadata and the served file can disagree
  (see step 7's `SIZE_MISMATCH` note), so a fact read out of a header may not describe
  the file the index thinks it describes. Linking a fact to the `File` it came from --
  which step 6 made possible -- is what makes that recoverable.

Tests:

Unit tests:

- [ ] we can navigate the ancestry in different cases
    - this is the key one because we should be able to cover lots of cases because the tests will be very fast as we will mock out all the calls to search and fetch file header etc.
- [ ] tests of file header retrieval that can use mocking
- [ ] tests of node health monitoring that can use mocking
- [ ] tests of node selection that can use mocking
- [ ] tests of node selection passing from high level down to low-level functions

Integration tests:

- [ ] start with a dataset, get its ancestry up to a given point, assert that all the expected parents and links end up in the database
    - [ ] key cases to cover
        - [ ] CMIP5 abrupt4xCO2
        - [ ] CMIP5 scenario
        - [ ] CMIP6 abrupt4xCO2 (pick a simulation with broken parent information here to test the fixes path)
        - [ ] CMIP6 scenario (or maybe even better, g6solar)
        - [ ] CMIP7 abrupt4xCO2
        - [ ] CMIP7 scenario
        - [ ] CMIP7 scenario extension when available
    - [ ] this will be very slow, because it will need to do lots of live API calls (ok, just make sure it is marked)
    - [ ] use parallelisation approaches and nodes that seem to be stable, so this test is as stable as possible
    - [ ] also assert that node health stats that we expect end up in the database
    - [ ] also assert that dataset information is updated as we expect
    - [ ] also assert that information which came out of a file header is linked to the file it came from
- [ ] 'fast path' testing i.e. pre-load a database with a dataset that already has all the parent information, then
    - [ ] test that if we ask for parent information to be added to this dataset again, no queries are actually done because all the information is already there
        - [ ] I don't think we need a `--force` flag that forces the queries to be re-run because the files attached to a dataset cannot be changed on ESGF without making a new version (and all of this parent stuff is version specific). This is one to check. A force flag isn't that expensive so maybe we just include it anyway, although it then means we have to track changes in parent information over time, which is tricky, so on second thoughts let's not include force for now, and we just note that this could be an issue in our docstring and wait and see if it is an issue before doing anything else.
    - [ ] test that if we ask for parent information of a dataset that should have the same parent information, no queries are done because we just use the parent information from the 'other' dataset instead
        - e.g. if we know parent information for tas, then we can get parent information for tos by just looking at the tas info, we don't need to re-query ESGF and read a file header
        - this tests the key optimisation that we need for large-scale parent attachment
        - we should note in our docstring clearly that this all relies on the assumption that we can do this 'cross-dataset' parent information jump. If we can't, the logic of this 'fast path' falls over (and then we'll need to introduce a `do_not_use_cross_dataset` flag or something, but again let's wait before doing that)

## 11. `Ancestors` lineage in requirements

*Was R5.* Step 7 puts parent links in the database; this is how a requirement asks for
them.

- `relations.py` (new): `RELATION_MODEL_CONFIG`, `Ancestors`, and `Lineage` with `index_of`.
  `Lineage` lives here rather than in `constraints.py` (which does not exist yet) because it is
  the resolved form of `Ancestors`/`Sibling` and solving needs it before any constraint exists;
  `constraints.py` imports it from here at step 12a.
- `catalogue.py`: `Catalogue.parent_of`, `InMemoryCatalogue.parents`, reference checking in
  `__post_init__`, and the `DatabaseCatalogue` implementation reading the links step 10 stored.
- `tree.py`: `LineageRelation` (one member for now), `Leaf.lineage`, `.with_lineage()`,
  `RESERVED_ROLES`, the leaf-role-versus-lineage-role validator, lineage entries in
  `role_paths`.
- `solve.py`: `_lineage`, `_ancestor_lineage`, `Resolved.lineages`, lineage role paths in
  `_eval_leaf`.

Role paths gain their second level here: `control.tas`, `chain.0.tas`.

Tests: `test_branch_chain_back_to_picontrol`, `test_bell_is_rooted_in_esm_picontrol`,
`test_lineage_role_names_where_it_stopped`, `test_catalog_rejects_unknown_references`,
`test_leaf_role_cannot_be_its_own_lineage_role`,
`test_role_names_are_free_unless_a_lineage_uses_them`,
`test_machinery_role_names_are_always_reserved`, no parent recorded, `max_hops` exhausted.

Use cases: `15-pattern-scaling`, `17-etccdi` — both have a lineage and no constraints.

What landed differently from the sketch above, and why:

- **The depth guard is `max_hops`, not `max_depth`**, defaulting to 16, matching
  `find_parents_by_id` exactly. One walk records the links and the other walks the links which
  were recorded, so one word and one number for one guard.
- **`roles.py` is a new module**, holding `ROLE_SEPARATOR`, `RESERVED_ROLES` and
  `check_role`. Both a leaf and a relation name roles, and the relations are imported by
  the tree, so the shared rule has to sit below both or the two could disagree about
  what a legal role is. `LineageRelation` went to `relations.py` for the same reason.
- **`Catalogue.parent_of` answers with a reason, not just a parent or `None`**
  (`ParentStatus`, `ParentLookup`). Step 10 was careful to distinguish "nobody has read
  a parent for this" from "this declares no parent", and collapsing the two here would
  have thrown that away -- a user told "no parent" would go looking for data rather than
  running `find_parents_by_id`. Step 12c keeps that distinction rather than folding it into
  `NEEDS_ENRICHMENT`: by its decision 34, `NOT_LOOKED_FOR` and `UNRESOLVED` put a group
  in `couldnt_answer` with a status pointing at `esmporium.db.find_parents_by_id`, the way
  `NEEDS_ENRICHMENT` points at the enricher. **PR R3
  ([#79](https://github.com/esmporium/esmporium/pull/79)) built it**: both report
  `NEEDS_FIND_PARENTS`, and `SolveResult.find_parents_by_id_inputs` hands back the version
  ids each lineage stopped at.
- **A satisfied lineage says how it was resolved**, in its explanation only
  (`ParentLookup.provenance`). A chain which rests on a hand fix, or on our own rule for
  which release of the parent to use, reads differently from one the archive published.
  Nothing is modelled, so step 12b's `Covers` is still free to decide whether that counts
  as degraded.
- **`SearchPlan.ancestry_until` landed here too**, which `planning.py`'s own note always
  said belonged to this step. `search()` is deliberately *not* wired to `find_parents_by_id`:
  populating the links stays an explicit call.
- **Every stored requirement's hash changed**, because `Leaf` gained a field and
  `identity_json` is a complete dump. Accepted while there are no users; step 17 owns
  the question of what the hash should cover.
- `Resolved.lineages` is `NodeResultOk.lineages` and `Solution.lineages`, the names
  those classes ended up with at step 3.

# Phase 3 — say what we need precisely

This is the rest of the requirement language. Three things make these steps cheap, and
they are why the phase can *mostly* run as a straight line -- the exception being 12a,
12b and 12c, which are one body of work split three ways and share their PRs:

- **The node types are purely additive.** The `Node` union had two members when this
  was written (`Leaf`, `AllOf`), and step 13 made it four. Each new node type is one more entry in that union plus one more
  branch in four small dispatch functions (`apply_to_leaves`, `walk_leaves`,
  `role_paths`, `_eval`). Nothing already written gets reshaped.
- **The design note is already in the docs** ([data-requirements.md](docs/further-background/data-requirements.md)),
  so each step can be read against a stated target.
- **The use cases grow step by step.** `tests/unit/requirements/use_cases.py` has one
  case today and each step adds the ones it unlocks, so every step ends with "and
  these real use cases now build and solve".

One thing has changed since this was written, and it affects every step below:
`to_search_plan` already exists (it landed with R4). So a new node type now lands in
**three** places, not two — the tree, the solver, and the search plan — and each step
needs the `to_search_plan` branch and test that the old R12 would have added at the
end. The old R12's `test_gcmagicc_includes_every_alternative_and_optional`,
`test_erf_includes_sibling_query` and `test_carbon_closure` are the shape of those
tests; they belong to steps 13, 15 and 14 respectively.

## 12a. The `Constraint` protocol, with nothing shipped

DONE: See PR #69. Nothing is outstanding here; 12b and 12c are the other two
deliverables of the same body of work.

*Was R6.*

- `constraints.py` (new): `Pass`/`Degraded`/`Fail`/`Outcome`, `GroupView`, the `Constraint`
  protocol, `NotAConstraintError`, `NotSerialisableConstraintError`, `_load_constraint`,
  `_serialise_constraints`, and the `Constraints` annotated field type.
- `catalogue.py`: `MetadataUnavailableError`, `Catalogue.metadata`,
  `InMemoryCatalogue.metadata_by_id`, and the `DatabaseCatalogue` implementation (which is
  what phase 2's file information unlocks).
- `tree.py`: `Leaf.constraints`, `.with_constraints()`, `Requirement.constraints`.
- `solve.py`: `_evaluate_constraints`, the `undetermined` status.

**Ship no constraint implementation in this PR.** The design note's central claim — constraints
are a pluggable protocol and the solver never special-cases `Covers` — is *provable* here,
because `Covers` does not exist yet and the only constraint under test is the user-defined
`AtLeastNDatasets`. This is the strongest single argument for doing any of this bottom-up, and
the PR description should say so.

Tests: `test_user_defined_constraint`, `test_missing_metadata`,
`test_missing_metadata_is_undetermined_not_passed`, `test_not_a_constraint`,
`test_constraint_which_is_not_a_pydantic_model`, `test_round_trip_user_defined_constraint`,
`test_with_lineage_and_with_constraints_reach_every_leaf`.

What landed differently from the sketch above, and why:

- **No `required_metadata()`.** The protocol is `evaluate` alone. Nothing called the
  other method -- not the solver, not the search plan -- and two comments in `solve.py`
  refuse exactly that: a thing is "deliberately absent rather than defined and
  unreachable". It comes back the day something pre-loads metadata the way
  `facets_read` feeds `needs_facets`, and because this is a protocol it can come back as
  an optional duck-typed method, so nothing written against the one-method version
  breaks.
- **`GroupView` is `ConstraintView`.** At a leaf it holds that leaf's roles and its
  chain, not the group's, so the old name was true only at the root. Named for who it is
  for instead, which is the one description true at all three attachment levels.
- **`notes` arrived here rather than at step 13.** `Degraded` needs somewhere to put its
  message, and a caller asking "which of my forty groups are degraded?" should not have
  to walk the explanation tree to find out. `NodeResultOk`, `Solution` and `_merge` all
  carry it. `choices` is still step 13's.
- **`NodeResultOk.lineages` is keyed by role path** (`Solution.lineages` is still the
  flat tuple it was). A check names the role it is talking about, so it has to be handed
  the chains under those names; recovering the key by searching `roles` for each chain's
  anchor is ambiguous when two leaves hold the same dataset.
- **There is no `metadata` API.** The sketch above has `Catalogue.metadata`,
  `MetadataUnavailableError` and `InMemoryCatalogue.metadata_by_id`; none of them
  landed. What landed instead is the pattern described in `constraints.py`'s module
  docstring: a constraint needing more than `Catalogue` provides declares a protocol
  beside itself, so `Covers` is a `Constraint[CatalogueWithTimeInfo]` with
  `get_time_range` and `get_branch_point` on it. That is the better shape --
  one generic `metadata(key)` would have been stringly-typed and uncheckable -- but
  see step 12c, which moves it again.
- **The `undetermined` status did not land either**, and nor did
  `ParentStatus.NOT_LOOKED_FOR` reporting as it, so "nobody has recorded this yet" was
  reported as "there is no data" -- the step-11 mismatch this bullet claimed to have
  closed. **Step 12c's PR B
  ([#72](https://github.com/esmporium/esmporium/pull/72)) closed it**, under a clearer
  name: `ExplanationStatusNotOk` gained `NEEDS_ENRICHMENT` and
  `MISSING_FEATURE_PLEASE_RAISE_ISSUE`, `SolveResult` gained its fourth mapping
  `couldnt_answer` and `enrich_by_id_inputs`, and `_evaluate_constraints` now catches
  `ConstraintNotEvaluableError` rather than every exception, so a typo inside a
  constraint is a bug again instead of an unsatisfied group. The parent half of it --
  an unresolved parent reported as "not yet", `NEEDS_FIND_PARENTS` -- landed in PR R3
  ([#79](https://github.com/esmporium/esmporium/pull/79)).
- **`requirement()` grew a `constraints` argument.** The field alone was not enough --
  the factory is the documented way to build one, so a requirement-level check would
  have been unreachable through it.
- **Every stored `requirement_hash` changed again**, as at step 11: `Leaf` and
  `Requirement` each gained a field and `identity_json` is a complete dump. Clear or
  re-stem any tracked search before its next run.

## 12b. `Covers`

DONE: the constraint landed across #69, #72 and #73, and was finished by
**12c's PR D** ([#85](https://github.com/esmporium/esmporium/pull/85)), which runs it against `DatabaseCatalogue` on enriched data.
12c's R1 ([#77](https://github.com/esmporium/esmporium/pull/77)) and R2
([#78](https://github.com/esmporium/esmporium/pull/78)) have already passed through
`covers.py`.

*Was R7.*

`constraints.py`: `TIME_RANGE`, `BRANCH_TIME_IN_PARENT`, `_as_year`, `_as_time_range`,
`Covers`, `_covers`. Carry the prototype's in-code note that branch-time handling needs to
become clearer, and easy for users to override, since recorded branch times often have bugs.

Tests: `test_covers_calendar`, `test_covers_branch_needs_ancestor`, `test_covers_needs_a_lineage`,
`test_covers_rejects_malformed_metadata`, `test_degraded_when_ideal_padding_not_met`,
`test_branch_chain_control_must_cover_child_and_parents`,
`test_end_and_the_lineage_role_name_mean_the_same_thing`.

Use cases: `01-tcr`, `03-tcre-flat10`, `04-tcre-1pct`, `05-zec-flat10`,
`11-tas-scenario-anomalies`, plus `TO_CONTROL`, `CONTROL_COVERS` and `CONTROL_IDEALLY_COVERS`.

**The constraint and the data under it have both shipped.** `Covers` landed
with [#69](https://github.com/esmporium/esmporium/pull/69), was rewritten by
[#72](https://github.com/esmporium/esmporium/pull/72) and learned the chain in
[#73](https://github.com/esmporium/esmporium/pull/73). Until then it had only run
against a test-only catalogue answering from hand-written dicts, so this step was
finished not by writing a constraint but by
[step 12c](#12c-enrichment-the-time-information-esgf-does-not-publish)'s **PR D**
([#85](https://github.com/esmporium/esmporium/pull/85)), which runs it against
`DatabaseCatalogue`. Two of 12c's corrective PRs have landed
here: **R1** gave the value types their units, and **R2** checks those units at every
computation, maps through `branch_time_in_child` rather than the child's own start, and
removed `align`.

The questions this section used to leave open -- which convention per project, what a
version whose files disagree or have gaps spans, and which calendar the numbers are in
-- are answered across the three enrichment notes, and the answers are: per-project
filename readers registered the way `PARENT_HEADER_READERS_BY_PROJECT` already are;
the time bounds for an exact start and end and the time variable's attributes for the
calendar, with filenames and search records as the cheap paths that they check; a
contiguity flag with `Covers` refusing a gapped range; and no fractional years in any
extent we state or compare.

Three things about the constraint itself changed when it met real data, and all three
are in those notes:

- **`Covers` grows a second mode, and stops defaulting anything.** `mode` is stated
  explicitly -- `"containment"`, or `"overlap"` with `min_overlap` -- because
  containment cannot be written as a number and inferring the mode from which
  arguments were given is the kind of default `group_by` already refuses. Setting
  `min_overlap` to the covered run's own extent reduces, term for term, to the
  containment check already implemented, so one private function serves both modes.
  **This was a breaking change to #69's signature**: every `Covers(...)` in
  `use_cases.py` and `test_covers.py` was rewritten. The soft `ideal_*` thresholds
  carry over, because they are `Degraded`'s only producer. *Done in
  [#72](https://github.com/esmporium/esmporium/pull/72).*
- **A direct parent first, then the chain.** #69's `_needed_span` walked a whole chain
  without the *rule* for one -- which branch point an overlap is measured from, what a
  parent running past its child means, what a gapped intermediate does -- having been
  written down, so #72 raised `NotImplementedError` beyond a direct parent until it
  was. The rule is part one's "Along a chain": the covered run and every parent up to
  the covering one are one continuous series, mapped a branch at a time, anchored at
  the bottom branch point. *Done in
  [#73](https://github.com/esmporium/esmporium/pull/73)*, which is what let
  `05-zec-flat10` and `11-tas-scenario-anomalies` cover their intermediate runs.
- **`fx` is refused out loud.** Coverage does not apply to a dataset with no time axis,
  and rather than hoping nobody attaches `Covers` to an `fx` leaf, this follows
  `LineageStartsAtTargetError`'s two tiers: refused when the requirement is built if
  the leaf can only select `fx`, failed when solved if it selects one among others.
  *Done in [#72](https://github.com/esmporium/esmporium/pull/72).*

The in-code note about branch-time handling needing to become clearer still stands, and
step 12c is where it is answered: a correction becomes a `FIX`-sourced row rather than
a catalogue wrapper, so it is recorded once instead of re-applied every run.

## 12c. Enrichment: the time information ESGF does not publish

DONE: R1 to E landed across #77 to #88; the last was PR E
([#88](https://github.com/esmporium/esmporium/pull/88)), downloading by id.

*New step.* Step 12b cannot be finished without a source of
start and end times, and step 12a left that open. This step is that source, and it is a
new pipeline step rather than a piece of either neighbour:

```text
Requirement --> search --> database --> ENRICH --> solve --> outcome
```

Three design notes, in this order:

| Note | What it settles |
|---|---|
| [enrichment.md](docs/further-background/enrichment.md) (part one, [#70](https://github.com/esmporium/esmporium/pull/70)) | decisions 1-23: what is stored, half-open ranges, natural versus rich values, the `Covers` question and its pictures, what is project-specific |
| [enrichment-sources.md](docs/further-background/enrichment-sources.md) (part two, [#74](https://github.com/esmporium/esmporium/pull/74)) | where each piece of information comes from, what it costs, how far it can be believed, and what reads it |
| [enrichment-storage.md](docs/further-background/enrichment-storage.md) (part three, [#74](https://github.com/esmporium/esmporium/pull/74)) | decisions 24-37: the tables, the enrich step, fixes, parallelism, and the PR ladder below |

**Read them before starting any of it.** What belongs here is the shape, the order of
work, and where we are up to.

### What is settled

- **Why store rather than compute during `solve`.** Lookups become free; a value set by
  a fix is recorded instead of recomputed every run; and it is where the information
  belongs. ESGF's search index not carrying it is a gap in ESGF, which we fill.
- **Six sources, each recorded as such**, with a trust order for time ranges: `FIX`,
  then `VARIABLE_VALUES`, then `FILENAME`, then `SEARCH_RECORD`. `GLOBAL_ATTRIBUTES`
  and `VARIABLE_ATTRIBUTES` say nothing about a range, so they sit outside that order.
  A search record gives a version's first and last time value for nothing, since they
  arrive with the search; a filename gives per-file stamps and so the gaps between
  files; the global attributes give the parent and the branch times and **no start or
  end at all**; the time bounds give start and end exactly.
- **Retrieve once, parse everything.** One pure `parse_*` function per source, each
  returning everything that source can say, and one retrieval handed to every parser
  that applies — so a 64 KiB prefix read for a parent also yields the calendar.
- **Expensive retrievals are asked for, never defaulted into**, and only the **first
  and last** time bounds of a file are ever read. Checking a file's contents for gaps,
  irregular steps or missing values is a different and much more expensive thing, and
  is not enrichment.
- **A fast path may guess, if the guess is named and the slow path can check it.**
  Filename ends, search-record points, the width of a reporting interval and a missing
  `branch_time_in_child` all rest on an assumption; each stored value names its
  assumption, and each answer built on one says so.
- **Disagreements between sources are kept and surfaced, never overwritten.** The more
  trusted row answers, and the answer says how to check it.
- **Readers: our own classic netCDF parser and `h5netcdf`, over one byte source** that
  is either HTTP ranges or a local file, so local and remote share every parser and
  every test. No `netCDF4` extra. The classic parser is written from the format
  specification, citing the grammar rule each piece implements.
- **Ranges are half-open, and the column says so**: `[start, end_exclusive)`, so the
  extent is one subtraction with no `+1` and two files are adjacent exactly when
  `previous.end_exclusive == next.start` — which is what gap detection is. The
  off-by-one lives in one named conversion, and the raw stamps are kept per file. This
  is the trap part one calls out as having caught many people before: a yearly dataset
  published as 1850 to 1860 is eleven years, not ten.
- **Natural values are a 1-based ordinal step count with no epoch**, because a count of
  years or months is the same count in every CF calendar — which is why monthly and
  yearly data never need a file opened. Rich values carry udunits' own
  `days since 1850-01-01` spelling.
- **Five new tables**: `FileMetadataDoc` (everything a read found),
  `FileTimeRange` (raw stamps and bounds, per file per source),
  `DatasetVersionTimeAxis` (units and calendar), `DatasetVersionTimeRange` (what a
  version spans, per source) and `DatasetVersionBranchPoint` (both ends of a branch,
  placed on the axes the two versions are recorded on). `DatasetVersionParent` is
  renamed `DatasetVersionParentInfo` in the same migration, so the new tables can be
  named in one pattern.
- **The branch point goes on the edge**, not on either dataset — a deliberate
  departure from ESGF, whose data model has no edges. The published floats stay
  untouched on the parent-info row; the derived positions are a table of their own.
- **Conversions happen at enrich time, not at solve time.** A published float is stored
  as published, and its position on the recorded axis is computed with `cftime` and
  stored beside it, so no solve converts anything and a monthly solve needs nothing
  extra installed. `cftime` stays an optional extra, and it is enrichment that needs it.
- **A catalogue entry is one *version* of a dataset**, chosen once by `find` with the
  requirement's `VersionFilter`, and `entry.id` is that version's id. A time lookup is
  handed no filter, so it could not otherwise know which version the rest of the solve
  read. **The parent's version is the one its link records**, the one `find_parents_by_id`
  chose and climbed from; `parent_of`'s filter only checks it, and a refused release is
  `NO_USABLE_VERSION` with no fallback. Built in
  [#79](https://github.com/esmporium/esmporium/pull/79).
- **Constraints switch from asking the catalogue to asking the entry.** Built in D ([#85](https://github.com/esmporium/esmporium/pull/85)):
  the generic `Constraint[CatalogueT]` stays for anything that is a *lookup* rather
  than a dataset fact, such as an aggregate over the catalogue, and
  `CatalogueWithTimeInfo` itself is deleted, having nothing left on it.
  `CatalogueEntry`'s "mirrors `Dataset`'s columns" docstring is rewritten rather
  than quietly broken.
- **`couldnt_answer` is the fourth `SolveResult` mapping**, which is what its docstring
  has always promised. It carries `NEEDS_ENRICHMENT` ("go and fetch it", with
  `enrich_by_id_inputs` ready to hand back to the enricher),
  `MISSING_FEATURE_PLEASE_RAISE_ISSUE` ("a fair thing to want, not supported yet") and
  `NEEDS_FIND_PARENTS` ("nobody has run `find_parents_by_id` for this yet", for a parent
  `NOT_LOOKED_FOR` or `UNRESOLVED`, with `find_parents_by_id_inputs` ready to hand back).
- **The calendar is not a global attribute.** Measured against this repository's own
  captured header prefixes, not assumed: `calendar` and the time units are attributes
  of the *time variable*, which `esmporium.headers` reads since C1
  (`read_variable_attributes`, `FileHeader.variable_attributes`). The CMIP5 netCDF3
  file's global attributes do not contain the word `calendar` anywhere. A missing
  calendar is an error listing the attributes found, not a silent default to
  `standard`.
- **Fixes outrank every published source**, with a mandatory reason and evidence, and a
  branch-time fix is refused if it places the branch outside the parent's recorded
  range.
- **Parallel enrichment is pluggable per place the bytes come from** (a data node or a
  local copy), and opt-in. Retrieving is where the time goes, and which retrievals are
  slow depends on the system — local reads included. Fixed pools, configurable;
  adaptation only if a measurement asks for it, which is step 8's lesson applied
  again. Threads, not processes: built in P ([#87](https://github.com/esmporium/esmporium/pull/87)), see below.

### What R1 to C4 leave for the rest of the ladder

What the later rungs build on, as it now is in code:

- **Every time number is read off a stated axis.** A `TimePoint` (called `Position`
  in R2) holds one number and its axis; `TimeRange` holds two `TimePoint`s on one axis;
  `BranchPoint` is two `TimePoint`s, `in_parent` on the parent's axis and `in_child` on
  the child's, or `None` where it was not published. Two time points are compared only
  when their axes are comparable: the same units, epoch included, and on a dated axis
  the same known calendar.
- **Lengths of time are `TimeDelta`s** (which replaced `Span`): a signed count of a
  step, and optionally the calendar it was measured in. `later.delta_from(earlier)` gives
  one, and `point.plus(delta)` applies one; the calendar arithmetic behind both
  lives in `esmporium.datasets.time`, which folded in `datasets/calendars.py`. Years
  and months measured in one calendar are refused on an axis in another; days are
  walked in any calendar. `Covers` keeps its own same-calendar check for branch
  mapping, because walking days and walking years come apart across calendars, and
  which one a user means is still to be decided.
- **`Covers` expects each end of a branch point on its own run's recorded range axis**,
  and fails loudly otherwise. That is what C4's derived branch point provides, and
  what D's `DatabaseCatalogue` has to hand back, built from the `in_parent_*` and
  `in_child_*` columns.
- **A child is mapped through both ends.** A point in the child's data lands on the
  parent's axis the same distance after the branch as it is on the child's, so the
  two may count from different dates. A different step, a natural axis against a
  dated one, or a different calendar is `MISSING_FEATURE_PLEASE_RAISE_ISSUE`.
- **What stands in for an unpublished `branch_time_in_child` is per project**, in
  `BRANCH_TIME_IN_CHILD_BY_PROJECT` in `esmporium.datasets`, so C4's enricher reads the
  same rule. CMIP5 is assumed to start at its first time bound, and every answer built
  on that names it, a pass included (as a solution note); a fix which states
  `in_child` replaces it. CMIP6 and CMIP7 publish it, so one missing is
  `NEEDS_ENRICHMENT`.
- **Every join along a chain is checked on both sides.** A child has to hold data at
  the step it branched at (`TimeRange.holds`, half-open), which is what catches a
  missing leading file; a parent in between has to run up to the branch
  (`TimeRange.runs_up_to`, `end_exclusive` included), so a scenario branching on the
  first instant after `historical`'s data joins up.
- **Every stored `requirement_hash` changed again with R2**, because `Covers` lost a
  field. Clear or re-stem any tracked search before its next run.
- **One read gives everything a header holds** (C1). `read_header(client, route,
  time_bounds=True)` returns a `FileHeader`: the global attributes, every variable's
  attributes, the layout, the cost (`bytes_read`, `n_requests`, `file_size`) and,
  when asked, `FirstAndLastTimeBounds`: the time variable's first and last values,
  its first and last bounds pairs, the bounds variable's name and the number of
  steps. The values are raw numbers as stored; C2's `parse_variable_values` turns them
  into a `TimeRange`, and C3's `FileMetadataDoc` maps onto `FileHeader`.
- **Local and remote reads share every reader** (C1). C4's `prefer_local` passes a
  `LocalFileSource` to `read_file_header` where `read_header` builds a `RangeSource`.
  Neither knows the project or the URL.
- **One pure parser per source** (C2), each returning everything that source says:
  `parse_search_record_time`, `parse_filename`, `parse_global_attributes`,
  `parse_variable_attributes` and `parse_variable_values`. A range is a
  `SourcedTimeRange` (range, `InformationSource`, `Assumption`); no range comes with a
  `NoRangeReason`. These, and `TIME_RANGE_TRUST_ORDER`, are in
  `esmporium.datasets.information`. C4 hands one retrieval to every parser that
  applies, and `compare_time_ranges` / `compare_branch_time_in_child` say where the
  sources disagree.
- **A multi-year climatology gives no range: labels first, then contiguity** (C2). A
  reporting interval in `CLIMATOLOGY_INTERVALS_BY_PROJECT` (CMIP5 `monClim`; CMIP6 and
  CMIP6Plus `monC`, `1hrCM`; none for CMIP7) or a `-clim` filename is believed over the
  bounds. Otherwise `climatology` bounds give a range only when every step starts where
  the previous one ended. The readers follow `climatology` as well as `bounds`, and
  `climatology` when a time variable carries both; every pair is read only when the
  bounds are stored in one piece (CMIP7, at no extra cost), otherwise the parse says
  `CLIMATOLOGY_BOUNDS_NOT_CHECKED`. `cell_methods` is not used. One CMIP6 `monC` file
  (E3SM-1-0 `phalf`) has bounds meeting end to end under all three climatology labels;
  the labels win.
- **Natural ranges from bounds are widened to whole steps** (C2): a part-month counts
  as covered, and the range names `PART_STEPS_COUNT_AS_COVERED` when that happened.
  The dated range is the bounds as published. `convert_time_range` and
  `widen_to_whole_steps` are in `esmporium.datasets`.
- **Search records' time values are read at search time** (C2): each API reads its own
  fields onto `ParsedDocument.time_values` (`datetime_stop` on ESGF-1's Solr,
  `datetime_end` on the bridge, `start_datetime`/`end_datetime` on STAC), and
  `parse_search_record_time` turns them into a range. Since C4 they are recorded when
  a search is saved (`save_search_record_time`): one `SEARCH_RECORD` row per version,
  the newest record read replacing an earlier one.
- **Parent parsing lives in `esmporium.enrich`** (C2): `parse_global_attributes`, with
  `GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT` for CMIP5, CMIP6 and CMIP7 (CMIP6's parser).
  `db/parent_headers.py` parses through it. `ParentInfoSource.FILE_HEADER` is now
  `GLOBAL_ATTRIBUTES`. CMIP6Plus is left unmapped, for a caller to add as
  `test_cmip6plus_registration.py` does for searching.
- **`parse_variable_attributes` takes every variable's attributes** (C2) and finds the
  time variable itself (`axis = "T"`, then `standard_name = "time"`, then the name
  `time`); `parse_variable_values` refuses values and attributes from different
  variables.
- **Settled in C4**: CMIP6's `month` frequency is one month in
  `DELTA_BY_REPORTING_INTERVAL`. **Still open**: whether CMIP7's `tclm`/`tclmdc`
  temporal labels (the start of `processing_id`) count as climatology labels. Only the
  facet listing has been seen, so a `tclm` and a `tclmdc` file have to be read first
  (filename, `climatology` attribute, bound contiguity, `cell_methods`); the evidence
  so far is in the TODO in `enrich/reporting_intervals.py`. Until then a CMIP7
  climatology's filename and search record give it a range.
- **Every enriched value has a table** (C3). Per file: `FileMetadataDoc` (one per
  file; the global and variable attributes as JSON, the layout, the cost, and where
  the bytes came from: `data_node_id`, `data_access_id` and `url`, or `local_path`)
  and `FileTimeRange` (one per file and source; the raw stamps or bounds, and the
  dated range read off them). Per version: `DatasetVersionTimeAxis` (one per source),
  `DatasetVersionTimeRange` (one per source and units, so a natural and a dated range
  sit side by side; a `TimeRangeStatus` says when there is none, and a unique index on
  `coalesce(units, '')` stops a second empty row) and `DatasetVersionBranchPoint` (one
  per `DatasetVersionParentInfo` row and pair of axes since C4, both ends on the two
  versions' axes).
- **Each table converts to and from its value type** (C3): `from_sourced` /
  `to_sourced`, `from_time_axis` / `to_time_axis`, `from_branch_point` /
  `to_branch_point`, `from_file_header`. C4 writes through them and D reads through
  them; a natural value which is not whole is refused on the way out.
- **What a derived row was derived from is a column** (C3). A branch point names the
  axis and range rows each end was placed with (`parent_axis_id`, `parent_range_id`,
  `child_axis_id`, `child_range_id`), so finding the branch points a better row makes
  stale is one query. A version range from a search record names its `raw_doc_id`; one
  combined from files names nothing, being every `FileTimeRange` of that version and
  source, and `n_files` shows when a file has been added since.
- **Disagreements between sources are not stored** (C3). Every source's row is kept,
  so `compare_time_ranges` can recompute one at any time; C4 logs them.
- **`enrich_by_id` fills the tables** (C4), in `db/enrichment_to_database.py`. It
  takes version ids or `SolveResult.enrich_by_id_inputs` unmodified; with no `sources`,
  each `MissingTimeFact` picks its cheapest source (`TIME_RANGE` the filenames, with no
  request; `CALENDAR` a header; `BRANCH_POINT` both, for the child and its resolved
  parent), and time bounds are read only when `VARIABLE_VALUES` is named.
  `plan_enrichment` skips what is recorded, so a run that stopped picks up where it
  stopped; it commits per batch, and returns an `EnrichmentReport` (rows written, what
  could not be enriched and why, disagreements between sources).
- **One read of a header, for parents and time alike** (C4).
  `db/file_headers_to_database.py` reads a downloaded copy first (`prefer_local`,
  `local_copy_for_file`) and a data node otherwise, and `record_file_header` keeps
  everything a header says: the `FileMetadataDoc`, the parent and the time axis.
  `find_parents_by_id`'s header provider goes through it too, and a header already read is
  parsed again from its `FileMetadataDoc` rather than fetched. One file's axis is
  recorded for every version of its simulation; a version's own file replaces the copy,
  and a difference is logged.
- **One vocabulary for where a fact came from** (C4). `ParentInfoSource` is gone, and
  `DatasetVersionParentInfo.source` is an `InformationSource` (`search_metadata` became
  `search_record`). Parents and ranges keep their own trust orders,
  `PARENT_INFO_TRUST_ORDER` and `TIME_RANGE_TRUST_ORDER`.
- **A branch point per pair of axes** (C4). `derive_branch_points` places the
  published branch times on every axis both runs' ranges are recorded on: one row for
  the natural axes, and one for the dated axes once both runs' bounds are read. **D
  picks the row whose units match the range it chose.** CMIP5 leaves `in_child` unset
  and names `BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND`, and has no branch point at all
  until a `ParentFix` supplies the units. A branch point is derived again whenever a
  batch writes a row for either run.
- **Only parent information is fixed** (C4). A branch-time fix is a `ParentFix`, and
  one placing the branch outside the parent's recorded data is refused
  (`BranchPointOutsideParentRangeError`). Fixing a time axis or a range is not built,
  because no case has been met; a file with no calendar is logged and gets no axis
  row, and a wrong range shows up as a disagreement, so either is the case to build
  one from.
- **Not done**: a version whose files grew since its range was combined is not
  planned again (`n_files` shows it; there is no refresh flag).
- **The first and last bounds cost 2 requests on the CMIP5 and CMIP7 files recorded,
  6 on the CMIP6 one** (C1), whose time values sit 128 MB and 216 MB into the file,
  **and 11 on ACCESS-CM2 `piControl`** (one 449 MB file of 6,000 steps, measured in
  P). What it costs follows the depth of the time variable's chunk index, not the
  file's size. The budget is 8 requests and 1 MiB for a header alone and 32 requests
  and 2 MiB with the time bounds (P). The recordings are in
  `tests/test-data/headers/`, made with `scripts/record_header_ranges.py`.
- **The live header tests still do not pass**, and not because of the readers: run on
  2026-12-11, 8 of 10 failed because their helper asks
  `https://esgf.ceda.ac.uk/esg-search/search` for file URLs and that now answers 404,
  and one because CMIP5 BCC-CSM1.1(m)'s `piControl` is not in the search index. The
  readers themselves read live CMIP6 files in D's end-to-end run. Still so on
  2026-12-14, after P: 7 of `test_header_read_live.py`'s tests fail on that 404,
  while the three `find_parents_by_id` header tests and both end-to-end tests pass.
- **Built in D** ([#85](https://github.com/esmporium/esmporium/pull/85), written up under "PR D" in part three): the entry carries its
  version's range rows and the lineage its branch points; why a version has no range
  decides what `Covers` asks for, so the solve and enrich loop always moves on
  (`TIME_RANGE`, then `TIME_BOUNDS`, never the same thing twice); a search record
  alone never answers, because it cannot see a gap; and the check's lengths
  (`wanted`) decide which row answers, natural before dated, with the whole chain on
  one kind of axis. That fixed a loop found while building it: six months of padding
  on yearly data asked for the calendar for ever. Requirements finer than a month are
  still refused; `wanted` already sends such a length to the dated rows.
- **Built in P** ([#87](https://github.com/esmporium/esmporium/pull/87), written up under "PR P" in part three):
  - **`h5py`'s lock had made threads read one at a time**, because our fetches ran
    inside its calls. The netCDF-4 reader now runs over only the bytes held, and a
    miss is fetched outside `h5py` before the read starts again: about 8 ms of parsing
    per restart against a round trip of a second or two, and no extra requests.
    Measured live, ten CMIP6 files with their time bounds on 8 threads: 70.7 s before,
    21.7 s after, 90.7 s one at a time. At the default of 2 reads per data node, files
    on one node go about twice as fast.
  - **Two other ways round the lock were measured and turned down.** Processes, because
    the session, the per-node limit, the selector and the health records would all
    have had to cross a process boundary. `pyfive`, because it reads a chunked
    variable's whole chunk index when it is opened: 63 requests for a CMIP6 header
    `h5py` reads in one, with identical answers.
  - **`executors` are keyed by `ReadLocation`** (`LOCAL`, `REMOTE`), not by header
    versus time bounds: that difference is a budget, not a pool. Suggested worker
    counts are in `enrich_by_id`' docstring, and both kinds of read record their
    cost, `LocalHeaderReadRecord` being the local twin of `HeaderReadCallRecord`.

### The PR ladder

```text
   built                    fix what is built        store and enrich         Covers on a real DB
   ──────────────────►  R1, R2, R3  ──────────►  C1, C2, C3, C4  ──────────►  D  ──────────►  P, E
   values, Covers           units, branch            readers, parsers,         integration     parallel,
   in memory                floats, versions         tables, enrich step       tests           download_by_id
```

Each rung, what it does and whether it has landed is one row of
[the work table](#the-work-in-the-order-we-are-doing-it) above; each is written up in
full under its own name in part three ("PR R1", "PR C1", and so on). A rung is **not**
a step of this plan: a step is a goal, a rung is a unit of work, and the whole reason
this step grew fifteen of them is that the goal is one and the work is not.

Ordering, stated once: R1 before R2, because `Covers` uses R1's types; both have
landed, and so has R3, which C3 is keyed on. C1 before C2 before C4; C1 to C4 have
landed, and so have D, P and E. **P came
after D**, so that it changed how retrievals are run rather than what they return. **E
was independent**, and landed last.

### What changed since this step was first written

Building A, B and B2, and reviewing them, overturned five things this step used to say.
They are corrected above; they are listed here because PR descriptions and code
comments written before 2026-11-16 still assume them:

- **two new tables** (`DatasetTimeRange`, `DatasetBranchPoint`) became **five**, with
  raw text per *file* because a version's range is combined from many files;
- **rich values come from a file header** became **from the time bounds**: no CMIP5 or
  CMIP6 file sampled carries `time_coverage_start` or `time_coverage_end`;
- **`cftime` at solve time** became **at enrich time**, with the derived positions
  stored, so nothing is converted while solving;
- **`Covers` for a direct parent only, with the chain as its own PR** — the chain
  landed in B2, and `Covers` lost `align` in R2 rather than keeping two alignment
  modes;
- **an entry is a `Dataset` row whose describing version is resolved per lookup**
  became **an entry is a version, chosen once**.

## 13. `any_of`, `optional`

DONE: See PR #90.

*Was R8.*

- `tree.py`: `AnyOf` (`min_length=2`), `OptionalNode`, `any_of`, `optional`, and the new
  branches in `apply_to_leaves`, `walk_leaves` and `role_paths`.
- `solve.py`: `_eval_any_of`, `_eval_optional`, `choices`, `notes`.
- `planning.py`: the `to_search_plan` branches, and
  `test_gcmagicc_includes_every_alternative_and_optional` — every alternative and every
  optional has to be searched for, because we cannot know which one exists until we look.

Two things become visible here and belong in the PR description. First, the third kind of "or"
— alias, fan-out, alternative — is complete. Second, **ambiguous results, and ones we could not answer,
are never skipped**: `any_of` stops at them rather than trying the next alternative, and
`optional` passes them on rather than treating them as absent, so a question we cannot
answer is never silently read as "no". (Step 12c is what gives "could not answer" a
name: `couldnt_answer`, carrying `NEEDS_ENRICHMENT` or
`MISSING_FEATURE_PLEASE_RAISE_ISSUE` as its reason.)

Tests: `test_alternative_chosen_in_order`, `test_alternative_applies_to_whole_lineage`,
`test_ambiguity_is_not_skipped_by_any_of`, `test_optional_run_with_too_short_control_is_absent`,
`test_optional_run_with_long_enough_control_is_used`,
`test_duplicate_roles_allowed_across_alternatives`.

Use cases: `06-zec-1pct`, `07-zec-bell`, `08-flat10-cdr`, `12-gcmagicc`, `18-amoc`.

What landed differently from the sketch above, and why:

- **No `choices`.** Which alternative an `any_of` used is in the explanation and the
  notes, and an analysis can tell from which roles are filled. Nothing read a
  structured field, so none was added.
- **An absent optional part has no field of its own either.** Its explanation line is
  `[absent]` (a new `ExplanationStatusOk.ABSENT`), a note says why, and its roles are
  missing from `Solution.roles`.
- **One thing already written was reshaped**, which "purely additive" above did not
  foresee: the solver's candidates were keyed by role path, and two alternatives may
  fill one role with different queries (GCMAGICC's daily and monthly `tas`, AMOC's
  `msftmz` and `msftyz`). They are now keyed by the question asked, `LookupKey`.
- **Alternatives are always named, never only numbered**: by their roles, or, where
  two would share that name, by the facets which tell them apart
  (`reporting_interval=day | reporting_interval=mon`), with the rank alongside
  (`alternative 2 of 2`). A status in a sentence reads as words
  (`is waiting to be enriched`), not as its raw value.
- **Two requirements are refused when built**: an `any_of` with two identical
  alternatives, since the second could never be used, and an `optional` as the whole
  tree, which would be satisfied by finding nothing.
- **Groups are still discovered from every leaf**, optional ones included, so a model
  which published only optional data is reported unsatisfied rather than not at all.
- **06, 07 and 08 use plain leaves** for `fgco2` and `nbp`, as 04 already did; step 18
  gives them their land and sea fractions.
- `role_paths` now means the paths a node *may* fill, and `test_use_case` checks that a
  solved group fills no more than those.
- Stored requirement hashes did not change: a tree without the new nodes serialises
  exactly as before.

## 14. `scope` and `SameTimeRange`

DONE: See PR #91.

*Was R9, where it was called `namespace`. Let's settle on `scope` unless the code reads
better the other way when we get there.*

- `tree.py`: `Scope`, `scope()`, the name validator, role prefixing.
- `solve.py`: `_eval_scope` and the scope-scoped `GroupView`.
- `constraints.py`: `SameTimeRange`.
- `planning.py`: `test_carbon_closure` — a scoped requirement compiles to the same
  searches, with roles prefixed.

**`SameTimeRange` inherits calendar alignment from step 12c.** By its decision 33,
`Covers` is only ever about branch alignment, and has had no `align` argument since PR
R2 ([#78](https://github.com/esmporium/esmporium/pull/78)), so comparing two datasets
on a shared calendar is this step's job and nobody else's. The developer note in
`covers.py` that draws the distinction -- a misaligned axis is normal for ancestry and
resolved by the branch point, while for a sibling pair it is a loud `Fail` because
something is wrong with the data -- points at this step. The value types, `TimePoint`,
`TimeDelta`,
the half-open convention (`TimeRange.holds`, `TimeRange.contains`) and the calendar
arithmetic are all in place, so what is left here is the comparison and the three
outcomes (identical passes, overlapping degrades naming the overlap, disjoint fails).

The third attachment level lands, completing the design note's table of where a check goes and
what its failure costs. Worth restating that there is deliberately no "one experiment" node:
that was four separable things in a trench coat — shared facets, a lineage, scoped checks and a
role prefix — and each now has one home.

Tests: `test_scopes_prefix_roles_and_can_nest`,
`test_scope_carries_cross_leaf_constraints`,
`test_cross_leaf_constraint_degrades_when_periods_differ`,
`test_cross_leaf_constraint_fails_when_periods_are_disjoint`,
`test_cross_leaf_constraint_is_scoped_to_its_scope`, and `test_round_trip_and_hash`
parametrised over `ECS` and `CARBON_CLOSURE` — the first requirements rich enough to be worth
round-tripping whole.

Use cases: `02-ecs`, `16-carbon-closure`, `16a-carbon-calibration`.

Lands just before `Sibling` (step 15), the first thing to need it.

Scene 7 of `scripts/requirements_solve_demo.py` (abrupt-4xCO2 required, abrupt-2xCO2
and abrupt-0p5xCO2 optional) named its roles by hand, `abrupt2x-tas`, because there
was no `scope`. It is now `scope("abrupt2x", ...)`, giving `abrupt2x.tas`, with a
`SameTimeRange` on each scope, and scene 9 shows one variable ten years short.

What landed differently from the sketch above, and why:

- **No `_eval_scope`-specific view.** The solver already threaded a role prefix
  through every node and `ConstraintView` already named roles relative to it, so a
  scope's checks see `tas`, not `abrupt4x.tas`, through the existing
  `_evaluate_constraints`.
- **A scope's own checks are its `constraints=`.** `.with_constraints()` on a scope
  still pushes each check down to every leaf, as on every other node, so it means
  one thing everywhere.
- **`SameTimeRange` is refused on a leaf**, where it would see one dataset and pass
  without comparing anything, and refused when built if it names a role its scope or
  requirement cannot fill, through a new optional hook, `ChecksItsRoles`, beside
  `ChecksItsLeaf`.
- **What it cannot compare, and what that is.** No range recorded: `NeedsEnrichment`,
  asking for the same fact `Covers` would. A gap, or two calendars: `Fail`. A count of
  months against a count of years, or dated axes in different units: `MissingFeature`.
  A role left unfilled (an absent `optional`, an unused alternative) is not compared,
  and the pass says so. Ranges are half-open, so two runs which only touch are
  disjoint.
- **What `Covers` and `SameTimeRange` share is in `recorded_ranges.py`**: whether a
  dataset has a range to judge, and how to ask the enricher for one. `SameTimeRange`
  imports nothing from `covers.py`, so the guard that nothing special-cases `Covers`
  still holds.
- **`16a-carbon-calibration` is dropped for now.** It is the carbon-closure
  requirement with the pools all required and `cLand` optional
  (`esmporium-processing/tests/unit/requirements/use_cases.py`, `CARBON_CALIBRATION`),
  so it is two lines to add beside `16-carbon-closure` when we want it.
- **`16-carbon-closure` uses plain leaves**, as 04, 06, 07 and 08 do, until step 18
  gives them their land fraction. It carries no `SameTimeRange`, as the prototype's
  did not.
- **No separate `test_round_trip_and_hash` over `ECS` and `CARBON_CLOSURE`**:
  `test_use_case` round-trips and hashes every use case, those two included.

## 14a. CF calendar aliases are one calendar

DONE: See PR #93.

*New step, added 2026-12-16.* A small PR straight after 14, before 15: the
Sibling branch rebases onto it. Lettered rather than numbered so no step after it
moves, as 12a to 12c and 15b are. It needs nothing from 15, and 15 needs nothing
from it.

CF names some calendars twice: `noleap` and `365_day`, `all_leap` and `366_day`,
`standard` and `gregorian`. Each pair is **one calendar under two names**, at every
frequency, daily included. That is a different question from two calendars which
really differ (`noleap` against `standard`), where whether it matters depends on the
frequency; that one stays `MissingFeature` in `Covers` and is not part of this.

**What the code does.** Every calendar check compares the name as published:
`TimeAxis.is_comparable_with` (`self.calendar == other.calendar`), the range and
point conversions in `datasets/time.py` that check `calendar !=`, `Covers` lining
up a child and parent (`covers.py`, `child.calendar != parent.calendar`), and
`SameTimeRange`'s different-calendars `Fail`.

**Measured (2026-12-16), from `scripts/ecs_demo.py --model CESM2`:**

- The names differ across experiments: the stored axes say `365_day` for the abrupt
  runs and `noleap` for piControl.
- **They also differ within one dataset.** CESM2 abrupt-4xCO2 tas v20190927:
  `..._000101-015012.nc` says `noleap` and `..._015101-019912.nc` says `365_day`
  (both headers read).
- The time axis is read from one file per simulation and copied to every variable
  in it. The stored `365_day` for tas came from rsdt's `015101-019912` file.

**Why nothing broke.** `preferred_time_range` and `Covers` take a natural-axis
range (a count of months or years, no calendar) before a dated one, branch points
are derived on natural axes wherever both runs have one, and even daily data gets a
month count (`natural_step_for`). So for CMIP monthly data the name is almost never
compared.

**Where it would break**, read from the code and not seen in a run:

- `SameTimeRange` would `Fail` on "different calendars" for dated ranges.
- `Covers` would answer `MissingFeature` for a child and parent "in different
  calendars".
- `--values` on CESM2: `parse_variable_values` records a dated range per file as
  well as a natural one, and `_combine` in `db/enrichment_to_database.py` would fail
  to put a `365_day` file onto a `noleap` one. It logs "cannot combine the ranges of
  a version's files" and the version gets no dated range. The natural range still
  combines, so the solve does not change.

**The fix:**

1. One alias map beside `_DAYS_PER_NOMINAL_STEP_BY_CALENDAR` in
   `esmporium/datasets/time.py` (`365_day` to `noleap`, `366_day` to `all_leap`,
   `gregorian` to `standard`), folding in that table's duplicate keys, so there is
   one list of CF calendar names rather than two which can drift apart.
2. Normalise once, where a `TimeAxis` is built, so every check above gets it,
   rather than loosening the strict same-calendar checks one by one (their comments
   ask that any loosening say which case it allows).
3. Tests: the aliases are comparable; `_combine` joins a `noleap` file with a
   `365_day` one; `SameTimeRange` passes across the aliases; `noleap` against
   `standard` is still refused.

**What was decided:**

- The database compares on the normalised name, and rows written before this are
  normalised when they load. The name as published is kept too, as with times'
  `start_raw`: `FileTimeRange.calendar_raw`, per file, because CESM2 mixes the
  names within one version. The per-version tables (`DatasetVersionTimeAxis`,
  `DatasetVersionBranchPoint`) get no raw column, since one version can have
  published two names. The whole header is still in `FileMetadataDoc`.
- The alias pairs are CF 1.11 §4.4.1 "Calendar", which publishes them as prose,
  so they are written out by hand; a test checks them against `cftime`.
- The names kept are the ones `cftime` gives back: `noleap`, `all_leap`, `standard`.
- Names are lower-cased first, as `cftime` does. No CMIP file with a capitalised
  calendar has been seen; this is inferred, not measured.
- `TimeDelta` is normalised as well as `TimeAxis`, so a `Covers` padding in
  `365_day` applies on a `noleap` axis.
- A name not in the map passes through unchanged and is not checked. Calendars
  which really differ, and typos, are still refused by the strict checks.
- `canonical_calendar` and `CALENDAR_ALIASES` are public, in `esmporium.datasets`.
- `proleptic_gregorian` is **not** an alias of `standard` (they differ before
  1582), and `julian` is its own calendar; the comment beside the map says so.

## 15. `Sibling`

DONE: See PR #92.

*Step 18 until 2026-12-15; was R10.* Lands right after step 14, whose
`SameTimeRange` is what the ERF use cases check between a run and its sibling.

`relations.py`: `Sibling`, `sibling_query`. `tree.py`: `LineageRelation` becomes
a real discriminated union on `kind`. `solve.py`: `_sibling_lineage`.
`planning.py`: `to_search_plan` learns to emit a sibling's query —
`test_erf_includes_sibling_query`. (The old plan had `sibling_query` living in
`relations.py` so that `compile.py` could import it when it arrived; the search plan
arrived first, so the import goes the same way, just sooner.)

Tests: `test_erf_control_found_as_sibling`, `test_lineage_kinds_round_trip`.

Use cases: `09-erf-transient`, `10-erf-timeslice`.

**Check a real pair before building this** (inferred on 2026-12-15, not measured).
`SameTimeRange` suits the timeslice case: piClim-4xCO2 against piClim-control, both
about 30 years. It may be the wrong check for the transient one, where piClim-histall
runs about 1850 to 2014 against a 30-year piClim-control climatology, so their ranges
would never match. And "the same period" compares year labels, so it relies on a model
labelling a run and its sibling control alike; a centre counting the control from
year 1 and the experiment from 1850 would fail a pair which is fine. Open one real
ERF pair's ranges first and decide from those.

*Checked on 2026-12-16 (CMIP6 Amon `rlut`, every piClim experiment).* Timeslice: 185
of 215 pairs had identical ranges, 21 overlapped (degraded) and none were disjoint, so
models do label a run and its control alike and `SameTimeRange` fits. Transient: 0 of
76 had the same range, so 09 has no time check, and the length check is step 15b.

**Sibling fixes, added in the same PR (2026-12-16).** The rule leaves some choices
ambiguous (MIROC6 published piClim-control as r1i1p1f1 and r11i1p1f1), and a user who
knows the answer needs a way to say so. `solve(..., sibling_fixes=...)` takes
`sibling_fixes_from_mapping({SiblingFixKey(...): SiblingFix(variant_label, reason)})`:

- **Key:** project, model and sibling experiment, optionally narrowed to the run's
  experiment and/or variant. The most specific fix wins. Two fixes that tie, one
  naming only the experiment and one only the variant, are refused if they disagree.
- **A fix chooses the simulation.** It overrides the physics index and the
  preferences, and the explanation says when the physics index differs. The variable
  must still be reported the same way.
- **A fix whose sibling isn't found is unsatisfied, naming the fix.** It never falls
  back to the rule.
- **Every matcher is handed the fix**, so a custom one can use or ignore it.
- **No fixes ship.** Fixes are not part of the requirement, so its hash is
  unchanged.
- **Where the code lives:** `esmporium/requirements/sibling_fixes.py`, because
  `esmporium.requirements` may not import `esmporium.fixes`. The names are
  re-exported from `esmporium.fixes`.
- **Parent fixes renamed:** `fixes_from_mapping` is now `parent_fixes_from_mapping`,
  and the `fixes=` argument of `build_header_facts_provider` is now `parent_fixes=`.

**Why siblings are matched when solving rather than stored:** see *Sibling
relationships in the database* under
[Out of scope](#out-of-scope-named-as-follow-ups).

## 15b. `Spans`: a minimum length for one dataset

*New step, added 2026-12-16.* The follow-up to step 15, and the PR straight after it.
It shares 15's number because it finishes 15's use cases, as 12a, 12b and 12c share
one: numbering it 16 would have moved every step after it again.

**Why.** Transient ERF (`09-erf-transient`) compares piClim-histall, about 1850 to
2014, with the mean of a piClim-control. `SameTimeRange` is the wrong check there:
measured on 2026-12-16, 0 of 76 transient pairs (CMIP6 Amon `rlut`) had the same
range, and they never will. So step 15 gave 09 no time check at all, and a
piClim-control of any length is accepted. What the analysis needs is "the control
is at least 30 years long", which is a check on one dataset by itself.

**Done in [#96](https://github.com/esmporium/esmporium/pull/96)**, as planned in
[15b-spans.md](docs/further-background/spans.md) (decisions S1 to
S10). `Spans(role=..., at_least=..., ideal_at_least=..., within=...)`: a gap fails, a
window is two `TimePoint`s, half-open, and there is no `at_most` and no relative
length. Use cases 01 (80 years), 02 (150 years) and 09 (the control, 30 years) carry
it; 15c moves 01 and 02 to `SpansFromBranchPoint`.

## 15c. `SpansFromBranchPoint`: N years from where the run branched

*New step, added 2026-12-17*, split out of 15b on review: "we have 100 years, but not
from the branch point" must not be a surprise. **Done in
[#97](https://github.com/esmporium/esmporium/pull/97)**, as planned in
[15c-spans-from-branch-point.md](docs/further-background/spans-from-branch-point.md),
with two changes decided before the build: the branch is read from the run's **own**
header (`branch_time_in_child` on its own axis), so no lineage and no parent are
needed; and the start is compared exactly on the dated axis where the time bounds
have been read, to the month where only the filenames have. Use cases 01 and 02 moved
to it from `Spans`.

## 16. Version pinning

*New step, added 2026-12-15.*

As a user, I want to ask for one particular version of a dataset -- "ACCESS-ESM1-5
piControl tas, v20191112" -- rather than only "ACCESS-ESM1-5 piControl tas, latest".
The pinned version then has to carry through search, enrich and download whenever the
requirement drives them.

Done alongside step 17, as the PR before it: a pin is the filter half of the question
"which version?", and `prefer` is the ranking half.

### What already works

- **Search already brings old versions back.** We never send `latest=`, so every
  version an API returns is parsed and stored as a `DatasetVersion`, with `version`,
  `is_latest` and `retracted` beside it.
- **Everything after `solve` already works on versions.** Since PR R3
  ([#79](https://github.com/esmporium/esmporium/pull/79)) a catalogue entry *is* one
  version, and since PR E ([#88](https://github.com/esmporium/esmporium/pull/88))
  `SolveResult.download_by_id_inputs` hands the versions a solve chose to `download_by_id`,
  as `enrich_by_id` takes them. If `solve` picks v20191112, enrich and download follow
  with nothing new.

### What is missing

A requirement cannot name a version. `Requirement.versions` is a `VersionFilter`
(`ANY`, `NOT_RETRACTED`, `LATEST_NOT_RETRACTED`): it applies to the whole requirement,
and none of its members names a value.

### What ESGF does, measured live on 2026-12-15

Dataset: ACCESS-ESM1-5 piControl r1i1p1f1 Amon tas gn, which has three versions on
NCI: v20191112, v20191214 and v20210316 (latest).

| Search API | Returns old versions unasked? | Filters on version? | Old version's files download? |
|---|---|---|---|
| Solr, `esgf.nci.org.au` | yes, all three | yes, `version=20191112`; **`version=v20191112` finds nothing** | yes, all three (HTTP 206 on a range request) |
| ESGF1.5 bridge, `esgf-node.ornl.gov` | yes, the ones it holds (v20191214, and v20210316 from three nodes; not v20191112) | yes; an absent version gives zero, not an error | not tried |
| STAC east and west, CMIP6 | **effectively no**: one non-latest record in all of CMIP6, and it is retracted. This dataset is not indexed at all | yes, as `properties.version`; a bare `version` is refused unless one collection is named | not tried |
| STAC east and west, CMIP7 | yes: 1,310 non-latest records | yes | yes, for the one tried |
| | **but only one of the 1,310 is not retracted** | | |

What follows from that:

- **A pin can be sent to every API**, as `version` on Solr and the bridge and as
  `properties.version` on STAC, with the leading `v` stripped.
- **Today, old CMIP6 versions are only findable through Solr or the bridge.** A pinned
  CMIP6 search sent only to STAC will usually find nothing, and esmporium reports that
  as the empty result it is. What an index holds is the index's business, not ours:
  we do not encode "STAC has no old CMIP6", which may stop being true (there is talk
  of putting all of CMIP6 on STAC), and a user who wants old versions can search
  another index.
- **For CMIP7, an old version is today almost always a retracted one.** So "pinned but
  retracted" is the common case, not an edge case, and needs a deliberate answer. This
  is a measurement of 2026-12-15, not a rule: it will change as more CMIP7 versions
  are published, and nothing should depend on it.
- **Old versions' files are still served**, at least by NCI, so a pin does not end in
  a download that cannot happen. Worth re-checking on other nodes when we get here.

### The shape we expect

- **The pin goes on the leaf**, e.g. `.where(version="20191112")`, because one
  requirement may pin one dataset and not its neighbours. Whether it is a field on
  `Leaf` or a facet-like term is for the PR to decide. Both `20191112` and
  `v20191112` are accepted, and stored one way.
- **A pin is one version or a set of them**, e.g.
  `.where(version=("20191112", "20191214"))`. A set says which versions count; when a
  dataset has more than one of them, `find` still chooses one, the newest, until
  step 17 lets the requirement rank them.
- **It is applied inside `find`, not as a `Constraint`.** `find` chooses an entry's
  version once (the newest that passes the `VersionFilter`), and a constraint only
  judges that choice afterwards: it would reject the newest version and never see
  the pinned one.
- **`to_search_plan` sends it**, so the search asks for the version rather than
  fetching every version and filtering locally. It is sent to whichever APIs the
  caller chose, unchanged: a pinned CMIP6 search to STAC goes to STAC, and is not
  rerouted to Solr or refused.
- **Ancestry: a pin on a child carries, a pin on a parent checks.** A parent's version
  is the one its link records, not one we choose (R3). Pinning a child's version
  therefore pins its parent's too, through the link. Pinning a parent's version can
  only check that link, and a mismatch is unsatisfied, naming both versions.
- **Pinned but retracted fails**, with a reason naming the retraction; `versions=ANY`
  is how a user says they want it anyway. The docs must say this plainly: by default
  esmporium never hands you retracted data, pinned or not, and getting it is an
  explicit opt-in.
- **The `by_query` helpers are left alone** (`enrich_by_query`, `plan_downloads_by_query`,
  `download_by_query`). They take a facet query, not a requirement; a requirement's
  pinned version reaches enrich and download through `download_by_id_inputs` and the
  `by_id` functions already.
- **Every stored `requirement_hash` changes**, because `Leaf` gains a field. Accepted.

Tests (names to settle in the PR): `test_pinned_version_found_when_not_latest`,
`test_pinned_version_absent_is_unsatisfied`,
`test_pinned_retracted_version_fails_with_reason`,
`test_pinned_child_version_carries_to_parent`,
`test_pinned_parent_version_mismatch_is_unsatisfied`,
`test_pinned_version_reaches_search_plan_without_v`,
`test_pinned_version_set_chooses_newest_pinned`.

**Done in [#99](https://github.com/esmporium/esmporium/pull/99)**, as planned in
[16-version-pinning.md](docs/further-background/version-pinning.md)
(V1 to V13): pins per dataset by `DatasetRef` (our database ID, filters, or both),
`allow_retracted` replacing `VersionFilter`, `one_version_only`, and dates ranked above
CMIP5's short versions. `ParentVersionFix` followed in
[#100](https://github.com/esmporium/esmporium/pull/100) (16b, V13).

## 17. Rework `prefer`

*Step 16 until 2026-12-15.*

Fix up how we handle prefer. This needs to change from only being prefer with facets, to being more sophisticated. At minimum, prefer needs to be able to express the idea of preferring specific versions of datasets. Ideally, we should be able to pass an arbitrary function to prefer to so we can decide how to prefer, given the list of candidates. Giving this much flexibility will make the database handling trickier. For now, my instinct is to handle it how we handle normalisation. Write a string that identifies the prefer function in the database. Force the user to provide a `prefer_registry` so we can get the right function back at run time.

Concretely, that means:

- [ ] `prefer` can rank a dataset's **versions**, not just its facets. Today
      `Requirement.versions` says which
      versions *count* (a filter) and `prefer` says which candidate *wins* (a ranking);
      preferring a specific version falls between the two and neither can express it
- [ ] `prefer` can be an arbitrary callable, given the candidates and returning the
      ranking, with the facet-mapping form kept as the easy case
- [ ] stored the way normalisation is stored: the database holds a string naming the
      function (see `DEFAULT_NORMALISERS` and `NormaliseFunc` in
      `esmporium.search.result_normalisation` for the pattern we are copying), and the
      user supplies a `prefer_registry` at run time to turn that name back into a
      function
- [ ] decide what this does to `canonical_json`
      and `requirement_hash`: the hash is a
      requirement's identity for change tracking (step 3), so what the hash covers when
      `prefer` is a named function needs stating, not assuming
- [ ] `prefer_other_terms` keeps working on the same terms as now (unchecked,
      applied after the modelled facets), renamed `rank_other_terms`
- [ ] `VersionFilter` replaced by `allow_retracted: bool = False`, and `prefer` renamed
      `rank` (see below)

This lands right after version pinning (step 16), which adds the filter half of
"which version?"; this step adds the ranking half. It used to wait for `Aux`, so that
we would know the candidate lists in every node type first, but every node type's
candidates come from the same `find` as `CatalogueEntry`s, and `Aux` only adds more
`find` calls.

**`VersionFilter` shrinks to one setting, and `prefer` becomes `rank`.**

| Today | After this step |
|---|---|
| `versions=VersionFilter.ANY` | `allow_retracted=True` |
| `versions=VersionFilter.NOT_RETRACTED` (default) | `allow_retracted=False` (default) |
| `versions=VersionFilter.LATEST_NOT_RETRACTED` | deleted; "prefer the latest" is a ranking |
| `prefer={...}` | `rank=...`, which can rank versions and be a named function |

Ranking cannot replace the filter entirely, for three reasons:

- **A ranking cannot refuse.** Ranked last, a retracted version still wins when it
  is a dataset's only one. Never handing out retracted data unless asked is an
  exclusion, so it stays one.
- **They work at different levels.** The filter says which *versions* of a dataset
  count before `find` chooses one; `rank` chooses between *datasets* (gn or gr).
- **Exclusions reach the search and the database.** "Not retracted" and step 16's pin
  become SQL in `find` and parameters in a search; an arbitrary ranking function
  cannot.

So the filter keeps only what must exclude, and everything that orders moves to `rank`.
`allow_retracted` also reads as what it is in the docs: by default you never get
retracted data, and `allow_retracted=True` is the opt-in. Step 16's `versions=ANY`
becomes `allow_retracted=True` here. The same setting replaces `versions` on
`find_datasets`, `enrich_by_query`, `plan_downloads_by_query` and `download_by_query`.

One thing gets easier first: since step 12c's **PR R3**
([#79](https://github.com/esmporium/esmporium/pull/79)) a catalogue entry *is* one
`DatasetVersion`, with `version`, `is_latest` and `retracted` beside its id. So "prefer
a specific version" is ranking a field the candidates already carry, rather than
reaching back through a dataset to its versions. The gap between `versions` (a filter,
which says what counts) and `prefer` (a ranking, which says what wins) is still this
step's to close.

**Done in [#101](https://github.com/esmporium/esmporium/pull/101)**, as planned in
[17-rank.md](docs/further-background/ranking.md) (R1 to R9): two stages,
`rank` per role and `version_rank` per dataset, rankers stored by import path, the
dict shorthand removed, and a tie left after every ranker reported as ambiguous.

## 18. `Aux`

*Step 15 until 2026-12-15; was R11.*

- `relations.py`: `MatchLevels`, `STRICT_MATCH`, `Aux` (`role_name`, `required`, `match`,
  `via`, `also_for_lineage`) and its validators.
- `catalogue.py`: `Catalogue.linked`, `InMemoryCatalogue.links`.
- `tree.py`: `Leaf.aux`, auxiliary role paths, duplicate-auxiliary-role detection.
- `solve.py`: `_aux`, and auxiliary resolution in `_eval_leaf` including `also_for_lineage`,
  required-versus-optional, and the fallback-level note.

Switch the `atmos`/`land`/`ocean` test helpers on to their real `Aux` lists; the
twenty use cases are untouched. `04-tcre-1pct`, `06-zec-1pct`, `07-zec-bell` and
`08-flat10-cdr` use plain leaves for `fgco2` and `nbp` until then, and move on to the
`ocean`/`land` helpers here. Record in the PR description that `via="link"` is where all of
this should end up — esmporium links once at ingestion from each file's `cell_measures`
attribute or a fix, so every analysis reads the same answer instead of redoing the matching — and that
`via="match"` is the fallback for whatever is not linked yet. @claude I think I'd prefer to remove via="match" entirely. If there isn't a link, fail the solve and tell the user that they need to enrich this dataset to add the auxiliary links before solving again

Tests: `test_fx_not_matched_by_default`, `test_fx_matched_with_opt_in_fallback`,
`test_fallback_still_requires_same_grid`, `test_aux_via_link`, `test_fractions_are_not_linked`,
`test_land_and_ocean_fractions`, `test_missing_required_sea_fraction`,
`test_aux_only_for_the_anchor_dataset`, `test_aux_defaults_to_strict_match`,
`test_aux_needs_role_for_several_variables`, `test_aux_match_accepts_project_specific_facets`,
`test_duplicate_aux_roles`, `test_aux_needs_at_least_one_match_level`.

Use cases: `13-energy-balance`, `19-sea-ice`. All twenty now build and solve.

If this runs long, split at the `via` boundary: first `via="match"` with match levels and
required-versus-optional, then `via="link"` and `also_for_lineage`.

---

# Phase 4 — load it, and tidy up

**18a and 18b done in [#102](https://github.com/esmporium/esmporium/pull/102) and
[#103](https://github.com/esmporium/esmporium/pull/103)**, as planned in
[aux.md](docs/further-background/aux.md) (A1 to A20): links recorded by
`find_aux_by_id` with an injectable linker, read by a solve. The
`atmos`/`land`/`ocean` helpers now carry their `Aux`, which closes the deviation
noted under "Deviations still outstanding".

## 19. Monthly CMIP7 and CMIP6 downloads on the server

*New step, added 2026-12-15.* Like steps 5 and 9, this lives in `CMIP-Output-Tracking`
rather than here, so it carries no esmporium PR.

Once `Aux` (step 18) lands, the requirement language says everything our analyses
need, so start downloading at scale: monthly CMIP7, and probably monthly CMIP6.

- **Monthly, not daily.** That keeps it inside step 9's rule -- a clean archive, with
  only the expensive daily CMIP6 held back until ingesting from a local source works
  (steps 22 and 23) -- so it does not wait for step 22. Any monthly CMIP6 the server
  already holds is downloaded again; that is accepted while monthly data is cheap, and
  if it turns out not to be, that is the case for doing step 22 first.
- **Driven by requirements**: search, solve, then `enrich_by_id` and `download_by_id`
  on `SolveResult.download_by_id_inputs`. This is the first run of the whole loop at scale,
  so expect it to turn up the next round of loose ends -- how often ESGF's published
  sizes and checksums disagree with the files (the `SIZE_MISMATCH` loose end below)
  being the first we know of.
- **Check disk space first**, as step 9 warned.
- What we download here is what step 20 (data loading) will first be designed
  against, so its design pass can start while this runs.

## 20. Data loading

*Step 17 until 2026-12-15; was PR9.*

Data loading

This needs to be thought through more carefully before we get started.

- overall loading flow
- ability to override intermediate steps
- linking with `esmporium-fixes` package
    - make this package in this repository initially (just make it in a path like `src/esmporium/fixes`)
    - we will split out into a separate repository later
- live test is setting up our gregory and other calculations on the CMIP6 server
    - this will be what really drives our testing strategy, as only once we try and do this will we see the convenience functions that we actually want
- the step of then passing our results out to other places e.g. sharing them via a web site is a separate concern. We'll go and speak to Jared about REF integration (or not) before making decisions there. However, I would like our archive of processed CMIP7 (and CMIP6 and CMIP5) output to start building up on the server while we think about this 'public facing' option as it will take a while to download and crunch all this data.
- probably implement using the same type annotation trick or something similar so the user has a way to specify to esmporium what groups it wants and how it wants its data loaded. Might need to express that in a class too/instead (that matches some interface/protcol). We should write up some pseudocode before we start implementing.

Tests:

Unit tests:

- [ ]

Integration tests:

- [ ]

## 21. Dataset clash handling

*Step 19 until 2026-12-15; was PR5.5.*

Look in `schema.py` at the comment that starts with "TODO: work out how we handle clashes".
Then think about how we handle these cases.
Probably we will just write tests for each to lock down the behaviour,
but we might have to make some behaviour changes/add high-level helpers to get the behaviour we want.
The tests will probably all be integration tests because setting up the database for the test could be a bit involved/slow.

This is the deliberate, thought-through version of what
[#43](https://github.com/esmporium/esmporium/pull/43) had to fix under races:

"Concurrent saves of the same dataset reliably crash — 8/8 trials raised UnhandledDatasetClashError, misdiagnosing "another worker already saved this exact dataset" as a genuine unmodelled-facet clash.

So testing it now does mean fixing it now. And the fix is bigger than it first looks: the race isn't just the Dataset row. When I fixed that, the probe failed one step later on datasetversion. Every get-or-create in the ingest chain — dataset → version → data node → version–node link → raw doc → raw-doc link (~6 of them) — is select-then-insert, so each races. Making it safe is a concurrency-correctness pass over results_to_database, which is a different beast from "parallelise the query loop" — hence the deferral was legitimate, even if my comment undersold why."

See note in `test_health`

## 22. Ingesting from a local source

*Step 20 until 2026-12-15.* This is the headache step 9 deliberately deferred.

Adding datasets to the database because we found them on disk, rather than because a
search returned them. The column for this already exists —
`dataset_addition_source`, added in PR2 for exactly this — so the work is the path, not
the schema.

- [ ] walk a local archive, read what we need out of each file (the same header-reading
      step 10 built), and produce the same objects the search path produces
- [ ] the hard part, named up front: deciding when a local file **is** a dataset ESGF
      would have given us. Same dataset, same version, same enough to count as already
      downloaded? Get this wrong in one direction and we re-download; wrong in the
      other and we think we have data we do not have
- [ ] make it clear in the database which answer came from where, so a disagreement
      between a local file and a search document is debuggable

## 23. Daily CMIP5/CMIP6 downloads, using what is already local

*Step 21 until 2026-12-15.* Depends on step 22.

Downloading daily CMIP6/CMIP5 data, cogniscent of the data that is already available
locally. This is the expensive data that step 9's note said to leave alone until
'ingest from local' works — so this is where that guard comes off.

## 24. Clean up

*Step 22 until 2026-12-15; was R13, plus the loose ends from everything above.*

In esmporium-processing: delete `src/esmporium_processing/requirements/` and
`tests/unit/requirements/`, bump the esmporium dependency, and import `esmporium.requirements`
wherever analyses need it. `PLAN-REQUIREMENTS.md` and
`PLAN-REQUIREMENTS-TO-ESMPORIUM.md` can go, since their content now lives in
esmporium's docs and in this file.

This can happen as soon as nothing in esmporium-processing imports the prototype,
which is after step 18 — it sits here because it is tidy-up, not because it is blocked.

Also sweep, at this point:

- [ ] the import-boundary test question (see *Deviations still outstanding* below)
- [ ] the branch-time handling note carried into step 12b
- [ ] whatever "wait and see if this bites us" notes we wrote along the way and now
      have an answer for
- [ ] any row of the work table which never happened: drop it, and say why in the PR
- [ ] the three enrichment design notes (`enrichment.md`, `enrichment-sources.md`,
      `enrichment-storage.md`): fold them into one reference note on how enrichment
      works, with the decisions and their history at the back. Left alone at the end
      of 12c, because nothing was gained by a big docs-only PR then; keep the
      "settled decision N" numbers the code cites, or update those citations

---

# Decisions, conventions and loose ends

## Decisions taken up front (requirements track)

| Decision | Choice |
|---|---|
| Read-side dataset type | `CatalogueEntry`, kept separate from `DatasetFacets` and pinned by a drift test |
| Database-backed catalogue | **Done** at R4 ([#51](https://github.com/esmporium/esmporium/pull/51)); `InMemoryCatalogue` stays, for testing, likely forever |
| Use cases | Grown PR by PR inside esmporium's tests |
| Spelling | British English: `Catalogue`, `CatalogueEntry`, `InMemoryCatalogue`, `catalogue.py` |

The reasoning behind `CatalogueEntry` is preserved in Appendix B; it is still the
argument to point at when someone asks why there are two classes mirroring the same
facets.

## Per-PR conventions

- **Every PR updates this document**: its row in
  [the work table](#the-work-in-the-order-we-are-doing-it), the `Status` of every step
  that row names, and the body of the step it belongs to. A PR joins the work table
  when it is planned, not when it lands, so the table is also the queue. This file
  holds the order and the status; the design notes in `docs/further-background/` hold
  the reasoning. A PR which changes what a later step will have to do says so here, in
  that step.
- **A step's number is fixed once work has started against it, and never reused.**
  Steps not yet started are kept in the order we mean to do them, so a new goal is
  slotted in where it belongs and the unstarted steps after it shift up, rather than
  taking a fraction or a number out of order. Every move is recorded in
  [the steps](#the-steps) table's notes, and each moved step says its old number,
  because PR descriptions written before the move use it. 12a/12b/12c and the shift of
  13 to 22 happened while phase 3 was young; steps 13 onwards were reordered on
  2026-12-15.
- One changelog fragment per PR, `changelog/<issue>.<type>.md`, in the existing style: a
  sentence naming the new objects with `[...][]` cross-references.
- `esmporium/requirements/__init__.py` grows its `__all__` each PR, matching
  `esmporium/query/__init__.py`'s style.
- API docs are auto-generated from `docs/api/`, so new modules need no manual page.
- `make checks` and `make test` pass on every PR.
- Fast tests by default: anything slow or network-bound is marked and skipped unless
  opted in.
- Numpydoc docstrings on everything public, at the prototype's density.
- Each requirements PR's `USE_CASES` dict is strictly larger than the previous one's, and
  `test_use_case` round-trips, hashes, solves and (now that it exists) compiles every entry.

## Deviations still outstanding

The requirements prototype and what we are landing differ in a few places. Most are
already done; these two are not:

- **The import-boundary test inverts.** The prototype asserts that
  `esmporium_processing.requirements` imports only esmporium, pydantic and the standard
  library. In esmporium the mirror-image assertion is the useful one: `esmporium.requirements`
  may import `esmporium.query` and `DATASET_FACET_COLUMNS` from `esmporium.datasets`, and
  nothing else from `esmporium.search` or `esmporium.db`.
  ~~Unclear why we need this, maybe remove (at least chek).~~ **It stays**: step 12c
  found it load-bearing. `tests/unit/requirements/test_package.py` pins the exact set
  of esmporium packages `requirements` may import, and that set is what forces the
  calendar arithmetic and the no-time-axis vocabulary to live in `esmporium.datasets`
  rather than beside their neighbours in `esmporium.enrich`. The rule it enforces --
  anything a constraint reads at solve time lives in `datasets` -- is one the next
  constraint will meet too.
- ~~**The `atmos`/`land`/`ocean` test helpers start auxiliary-free** and gain their `Aux` lists
  at step 18.~~ **Done** in [#103](https://github.com/esmporium/esmporium/pull/103).

## Loose ends we have noticed but not scheduled

Not steps of their own, but written down so they are not lost:

- **ESGF publishes metadata that disagrees with the files it serves, and we now
  detect it.** Found while writing step 7's demo: CMIP7 `areacella` for
  `CanESM5-1 piControl r1i1p2f1` is published as 52,597 bytes with one SHA256, and
  its data node serves a complete, valid 44,638-byte netCDF-4 file with a different
  one (2026-11-02). Ten sibling files agreed exactly, so it is per-file rather than a
  broken node. A download of it fails with `SIZE_MISMATCH`, which is the behaviour we
  want -- we are not going to store a file that is not the file we asked for.

  The open question is what to *do* about it at scale. Options, none chosen: report
  upstream (as with the search mirror disagreement); keep a count per data node and
  per project so we can say how widespread it is; or allow a deliberate
  "take what the node has" override. Worth revisiting once step 9 is running and we
  can see how often it actually bites.

- **`merge_on_variable`.** `to_search_plan` deduplicates identical queries but does not
  yet merge two queries that differ only by variable into one search. It was on the old
  R12 list. It is a search-cost saving, so the natural time is alongside step 2 or
  whenever the live searches in step 5 make the cost visible.
- **Caching search results.** Still deliberately not done: if the user says 'search',
  we search (even if we already ran the same search 2 seconds previously) because the
  state of the ESGF database might have changed since we last looked (i.e. there is no
  sensible way to cache).
- **Preferencing search APIs by past performance beyond speed.** PR1.7 ranks by speed
  only; ranking by results-per-project was left for later.
- ~~**CF calendar aliases are treated as different calendars.**~~ Fixed by step
  14a ([#93](https://github.com/esmporium/esmporium/pull/93)).

## Out of scope, named as follow-ups

- **Storing requirements and solve snapshots.** `canonical_json` and `requirement_hash` (R2)
  are the primitives; the tables are ordinary esmporium tables now that requirements live here.
  "Requirement became satisfiable" is the difference between `solve` at t1 and at t2. (This is
  now step 3, rather than out of scope.)
- **Linking from `cell_measures`** at ingestion, which is what makes `Aux(via="link")` the
  default rather than the fallback. Lands between steps 6 and 18.
- **Backtracking.** Solving stays greedy: a choice made for one leaf is never revisited to
  satisfy another. [TODO: clarify what this means]
- **Narrowing auxiliary searches.** Auxiliary queries inherit nothing, so they find fx data for
  every model. If that proves too broad, narrow first and widen only when nothing is found, the
  way `ancestry_until` is handled. [I'm not convinced the logic of this is right, let's see when we get to auxiliary]
- **Sibling relationships in the database.** Come back to this. Ideally the database
  would record which runs are siblings, as it records parents. It doesn't yet, because
  the relationship is complicated: is the sibling the run you take a difference from,
  and must the two share a time axis? So for now siblings are matched by facets when
  solving (step 15), using rules and fixes the user passes in. This also points to a
  gap in how climate data is managed. Should it be easy to tell which experiments to
  compare with which, or is that a boundary where the user has to decide or know for
  themselves, because the information can't be provided in advance? It is probably a
  spectrum. For the ERF timeslice experiments the sibling control is essential:
  without it the calculation can't be done with confidence. For another kind of
  analysis, the user decides what to compare or bring together, and no index could
  capture the links they want to use. Step 15's rules and fixes sit at the
  user-decides end. (Raised in review of step 15, 2026-12-16.)
- **Calendars.** ~~`time_range` and `branch_time_in_parent` stay plain fractional
  years.~~ **Decided the other way at step 12c**, which stores natural units and,
  where the time variable's attributes give us one, a calendar. Fractional years looked
  simplest but quietly assume every year is the same length, which is false in four of
  the six CF calendars, so no extent we state or compare is ever in them. That is a
  rule about *our* numbers, not about published ones: a branch time published as a
  float is stored as that float with its units, untouched, and its position on the
  parent's recorded axis is derived beside it (12c's decision 31). `cftime` does the
  arithmetic, at enrich time.
- **Trust when loading.** Loading a serialised requirement imports constraint classes by name,
  so only load requirements you trust. Worth a docstring note, not a mechanism, for now.
  [We might be able to do something a bit safer with a specific loading function in the DB, let's see]
- **The `From(...)` / `GlobalMean` annotation layer** from `PLAN-LOAD-CLAUDE.md`, which is
  esmporium-processing's side of the boundary.

---

# Appendix A — the search track as originally written (`PR1` … `PR3.7`)

Kept verbatim, including the review replies, because the reasoning in the completed
steps is the record of why things are the way they are. `PR3.6` and `PR3.7` are here
because they were superseded rather than completed, as described at the top.

### PR1 Done, see https://github.com/esmporium/esmporium/pull/14

Add search

Check that we can execute searches using all our query classes.
Check that we can hit both the ESGF-1 and ESGF-NG APIs.
Check that we can track search API performance in a database.

Tests:

Unit tests:

- [x] conversion of query classes into ESGF-1 and ESGF-NG query parameters
    - no actual hit of the API, we just want to check the generated query parameters for each API
    - default is to always search so that retracted results are included too so we get tracking of when datasets go from not retracted to retracted (this means the retracted parameter will need to be passed every time I think, because ESGF's default is to not return retracted results)
- [x] check of retry logic i.e. make sure that retry wishes from the user are respected and passed through correctly
    - both retrying a given query with a given API and working our way through a list of APIs if the first one fails to give results (after retries)
- [x] *deferred to PR- [ ]5* check of search API performance database handling

Integration tests:

- [x] hit the APIs using all query classes and check that we get the results we expect. Run this on all combinations, even e.g. CMIP5 with ESGF-NG and CMIP7 with ESGF-1 We shouldn't get an error, we should just get no results.
    [x] check that all query - API combinations can be handled. Parse the returned JSON very roughly (proper parsing comes in the next PR) to check results are as expected.
        - only do 'plain' queries here, test the AND/OR logic of the ESGF APIs in a separate test below
        - the simplest will be e.g. CMIP5 with ESGF1
        - the most complicated will be a query using ESGFQuery that queries CMIP5, CMIP6 and CMIP7. This will require the queries to be split in parallel and retries of different end points for CMIP5 vs. CMIP6 vs. CMIP7. I guess the logic should be, if an end point gives no results, try the next one? For this PR, please just have some function like `end_point_selector` which is given the full query and the attempt number and returns the end-point to search. Give this sensible defaults but make sure that this function is injectable so a user can override the logic as they wish/need. This is what will also allow a user to effectively specify a queue of APIs to try as needed. For now, just combine the results in a basic dict with keys for each search e.g. `{"cmip5": cmip5_raw_json, "cmip6": cmip6_raw_json, "cmip7": cmip7_raw_json}` - we will clean this up in a follow up PR.
        - the form of this test will change in a follow up PR (and be easier to read and write) where we return Dataset objects rather than raw JSON (we will stop caring about the raw JSON format as it is only an intermediate). Please mark this test with this note
    [x] check the AND/OR logic of the ESGF APIs. Parse the returned JSON very roughly (proper parsing comes in the next PR) to check results are as expected.
        - the simplest test should not have any test of AND/OR logic, because the search is so simple. However, the test should somehow be parameterised/duplicated so that there are also tests that check the ESGF APIs' AND/OR logic too.
        - this is testing ESGF behaviour, rather than ours, but it's still key to test in case ESGF makes a change
        - the form of this test will change in a follow up PR where we return Dataset objects rather than raw JSON (we will stop caring about the raw JSON format as it is only an intermediate). Please mark this test with this note
        - do this only with our ESGFQuery class (don't worry about the specific ones, they're tested above), but this will need to be done on ESGF-1 ESGF-NG east and ESGF-NG west
    [x] deferred to PR1.5 check that the API health stats appear in the expected database
        - do this both for ESGF1 and ESGF-NG (don't worry about testing across all query classes though)
    [x] mark these tests so that they are opt-in. By default they should be skipped so that our 'main' test suite doesn't require slow ESGF queries to run
        - this pattern of keeping only 'fast' tests on the default testing branch is one we want to use throughout
        - we'll need different marks for different kinds of tests, that is ok
        - we'll probably want a 'run all' mark too for CI etc. Don't add it now, but just keep it in mind

Not included:

- converting results into Datasets
- preferencing API's based on past performance
    - we can add in such a helper later, if we want it. We're going to wait until we want it before we do this though
- tracking queries in our database, that comes later


### PR1.5 Done, see https://github.com/esmporium/esmporium/pull/16

Search API health
If this PR is small enough, consider also adding a selector function that picks the API to use based on health information (e.g. pick the API which has the fastest response with results for the given project)
search.py logging see comment to return failure reason rather than None? (see line 137 in search.py)

Tests:

Unit tests:

- [x] capturing of various paths e.g. successful search (make sure we store request plus time taken for response plus whether there were any results/number of results (so we can distinguish APIs with results for projects vs. those without)?), failure search (store request plus failure status code plus failure status message plus ?), any other paths (not sure what...). Mock out the search API so we control the response

Integration tests:

- [x] check that the API health stats appear in the expected database
    - do this both for ESGF-1 ESGF15-bridge and ESGF-NG (don't worry about testing across all query classes though). This can just be part of the existing integration tests, no need to add new tests.
        - only done on select queries: no point duplicating the tests across code paths that won't vary by search API (we think)

### PR1.7 Done, see https://github.com/esmporium/esmporium/pull/18

Use Search API health information from the database to select/rank APIs for the next request

This is an optional selector function to use if the SearchAPICallRecord table has data (any data, or only opt-in selector if the same request is being sent out? - maybe the latter?) This selector could take a few different formats: it could be based on no. results per request per host, or time per request per host, or results/time. Should this be a user decision, or we make that decision now? Our selector will rank the hosts based on database information, then return hosts based on that ranking (the search functions handle the logic around how many hosts are used, the selector functions don't need to worry about that logic at all).
ZN reply: it can only do something sensible if there is data. You have to decide what to do if the table has no data. I'd probably have a fallback option (e.g. the default selector) so that it doesn't blow up the first time it is used (and then kicks in once there is data)
ZN reply: I wouldn't do it only if the same request is being sent, but I can also see why that might be helpful. It doesn't really matter: we're just writing this as a convenience - users can always inject something else if they want so there is no real penalty to pay from getting this 'wrong'. Just use this PR as a chance to practice adding something and making decisions yourself with a lot of freedom. Maybe use a demo script that you can run repeatedly over different searches to help you figure out what is actually useful in practice.
ZN reply: it's all user decision. The point of the selector function being injectable is that the user can always choose to do something different.
ZN reply: all we want to demonstrate here is how such a selector could work, and to then put a couple that we think are most useful in the codebase so that a) others can get this without having to figure it out themselves and b) users have a template if they want to copy-paste then edit to get behaviour that is exactly tuned to their use case.

Where would a selector live? search_api.py?
ZN reply: ideally it should end up in search_api.py, next to the other in built selectors. However, given that it requires database knowledge, we might have to put it in `search_health` or somewhere else instead.

Update: Only rank by speed for this PR, leave project and more intelligent ranking (by results and speed according to project requests) for future PR.

Tests:

Unit tests:

- [x] I feel a little lost with tests still, but I will have a crack and you can provide feedback.
    - Test that a mock health table with various hosts with different results and request times (and attempt numbers) rank the way we want them to. Creates output of ranked hosts that can be injected back to search.
      ZN reply: yep this is what we want

Integration tests:

- [x] Are there any integration tests here? Feels like maybe just unit tests if we are only performing live tests on a single host?
    - ZN: yep no integration tests for this. The functionality is nice to have, not something we need to make bullet proof. Also setting up an integration test that was more than just running a bunch of searches then using this selector would be hard, and this simple integration test is very expensive to run and of very little value.

### PR2 Done, see https://github.com/esmporium/esmporium/pull/25

Converting search results into Datasets

Check that we can parse search results into Datasets
Check whether we can create a mermaid diagram that, by definition, stays in line with our code that we can put in our docs to show the links between things
Include pagination in this step (currently we know the number of results found for each search, but are only recording the first 10,000 in the raw_json). STAC and SOLR will be handled differently. ~SOLR can be paralelised and STAC (with east and west having slightly different naming conventions), have to be handled consecutively.~ defer parallelisation to PR3.5
Defer parallelisation to PR3.5 ~This is the first place where we will be parallelising (handling multiple pages of results via SOLR). There are notes in tests/integration/test_health.py about defering parallelisation testing, primarily regarding how we handle recording results to a dataset in paralel (must be handled specifically).~

Tests:

Unit tests:

- [ ] parse a response from ESGF1, ESGF15-bridge and ESGF-NG into Dataset objects
    - use the pre-saved responses from PR1
    - Open up pre-saved responses to tas and rlut (multiple variables, not just tas)
    - don't save the Datasets into the database - that is an integration test
    - this will require adding the dataset version and dataset location objects (and I guess then also tables). The dataset location link may need to be nullable, because it doesn't exist for ESGF-NG?
    - I think this will also require adding in the project-specific dataset tables so we can parse CMIP5, CMIP6 and CMIP7 results properly
    - please also include a `dataset_addition_source` or similar column (I'm not sure what the best name is). In future, we will also want to add datasets e.g. from local files and I think we'll want to be able to tell whether a file was added because it was found in a query vs. because it was found in local files.
    - Defer to PR2.5 ~Pagination: we want a unit test for the pagination behaviour~

Integration tests:

- [ ] Update the integration tests from PR1 so that they now check the created Dataset objects, rather than the parsed raw JSON
- Defer to PR2.5 ~Pagination: an explicit integration test for a search that returns around 30 000 results (so we need 3 queries to get everything)~
- Defer to PR2.5 ~We can get the integration test with SOLR. With STAC, we'll have to rely on mocking for now to test this and a proper integration test can wait until there are 10 000 records available. -> or perhaps not...~
- Defer to PR3.5 ~SOLR paralelisation and saving multiple pages of results to dataset concurrently.~

Not included:

- parent stuff, that comes later

### PR2.2 Done, see https://github.com/esmporium/esmporium/pull/37

Add tests that the same request is built if a user uses `other_terms` instead of our supported names.

They can be unit tests (I think).

This is how we check that `other_terms` will actually end up in requests to search APIs.

### PR2.5 Done, see https://github.com/esmporium/esmporium/pull/40

Pagination

Unit tests:

- test pagination against a mock end point

Integration tests:

- Pagination: an explicit integration test for a search that returns around >10 queries when we set limit to 3 (so we need multiple queries to get everything)
    - by fiddling with limits, we should be able to set up an integration test for both SOLR and STAC

### PR3 Done, see https://github.com/esmporium/esmporium/pull/41

Alter our search entrypoint

By this stage, we'll have two key functions (at least conceptually, maybe not in practice):

- [ ] `search`
- [ ] `parse_raw_json`
    - this will only parse into Datasets here. However, in future, this could also return DataAccess/File objects, so we need to be careful that the function signature and build of `parse_raw_json` accomodates for this (if not already, it should at least be clear how it would be modified to support DataAccess/File in future)

We want to add higher-level interfaces 'above' these.
For `search`, that means renaming the existing `search` to `search_single` (because it works with a single query) so we can then create our 'real' `search` function.
The new `search` function should handle splitting queries into project-specific queries, paralelise (although implementation is deferred until PR3.5), search ESGF, parse the raw JSON into datasets and save those datasets to the database.
We want it like this so that every search result goes in the database: that coupling is deliberate and, in many ways the point of esmporium. Users can use the low-level functions if they really want.

The new `search` function should take one or more queries.
In PR3.5, we will add handling of parallelisation of calls to `search_single`
(this is now simplified: we are going to set this up so that `search`
only ever passes queries that specify a single project to `search_single`
(we are never going to be fancy and put CMIP6 and CMIP6Plus searches together to save one query, because it makes implementation and error handling so much harder).

Add parallelisation in this PR. Parallelisation of search queries and saving (noting that we will not parallelise pagination). Only Solr (not STAC) could parallelised, and the benefits (time saved) would be small. Instead we will focus our attention on optimising other areas of the workflow to parallelise where we can really save.

My instinct is to do it this way. Check this plan with claude first.

Unit tests:

- [ ] When a number of searches are done in parallel using `search`, if the process is killed in the middle of the parallel work, the results from the searches that did succeed are still in the database
    - this is the key check that the saving is done as part of `search_single`, rather than only happening after all search results have been collected in `search`
    - I have no idea how to implement this, ask claude (I think it should be possible to somehow kill a function halfway through, maybe just by raising an otherwise unhandled error...)
    - not a perfect unit test, but should be fast to run (by using a mock search endpoint) so can stay here

Integration tests:

- [ ] Update the integration tests from PR2 so that they use `search` or `search_single` (as is appropriate for the test)
- [ ] Add test of executing multiple queries in parallel using `search`
    - in the docstring of `search`, note that performing multiple queries with this function will be (once we do PR4) the only way to get certain types of logic e.g. if you want to look for `tas` monthly and `ts` daily but exclude `tas` daily and `ts` monthly, you need to do two queries because the ESGF API will give you `tas` and `ts` monthly and daily if you put in a search like `variable=["tas", "ts"], frequency=["mon", "day"]` (this is definitely true for SOLR, for NG it's probably not quite like that as the CQL2 syntax probably allows better AND/OR control - let's defer really deep support that right now, we can come back to it in future if we ever decide that we really need that feature/control)

Not included:

- there is no deliberately no attempt to cache in anyway here. If the user says 'search', we search (even if we already ran the same search 2 seconds previously) because the state of the ESGF database might have changed since we last looked (i.e. there is no sensible way to cache).
-

### PR 3.3 Done, see https://github.com/esmporium/esmporium/pull/42

Split search.py into subfolders for clarity.

### PR 3.5 see https://github.com/esmporium/esmporium/pull/43

Concurrent saving to database from multiple parallel workers, dataset clash handling:

"Concurrent saves of the same dataset reliably crash — 8/8 trials raised UnhandledDatasetClashError, misdiagnosing "another worker already saved this exact dataset" as a genuine unmodelled-facet clash.

So testing it now does mean fixing it now. And the fix is bigger than it first looks: the race isn't just the Dataset row. When I fixed that, the probe failed one step later on datasetversion. Every get-or-create in the ingest chain — dataset → version → data node → version–node link → raw doc → raw-doc link (~6 of them) — is select-then-insert, so each races. Making it safe is a concurrency-correctness pass over results_to_database, which is a different beast from "parallelise the query loop" — hence the deferral was legitimate, even if my comment undersold why."

See note in `test_health`

### PR3.6 and friends

See https://github.com/esmporium/esmporium-processing/blob/plan/PLAN-REQUIREMENTS-TO-ESMPORIUM.md

@Anna let's discuss how to split this up.
It might make sense to execute the entire plan, or we might want to break it up somehow and do a couple of things in parallel.

### PR3.7

Use `Requirement` (from PR3.6) in search.
This is what we actually need to support all different ways of creating searches
and hence what we should link to when we think about 'tracking changes in search results over time'.
Include an optional name parameter in `Requirement`.

Update `search` so it only takes `Requirement` objects.

Unit tests:

- [ ] auto-generation of name for `Requirement` objects. Include a timestamp so collision of names is very unlikely
- [ ] AND/OR logic with `Requirement` and search (should be covered in PR3.6 mostly, we just have to make sure this applies to what we return from `search` or explicitly decide not to do this filtering on search results i.e. make the filtering database specific so we don't need both an in memory catalogue and a database catalogue)

Integration tess:

- [ ] update our `search` tests to use the new interface
- [ ] add `search` tests that use `Requirement`'s AND/OR logic (i.e. have multiple `Query`'s in the search that is generated by `Requirement`)


---

# Appendix B — the requirements track as originally written

From `esmporium-processing/PLAN-REQUIREMENTS-TO-ESMPORIUM.md`, written 2026-09-16.
Kept verbatim: the framing, the `CatalogueEntry` reasoning, and the steps which are
done (`R0`–`R4`). The steps which are still to come (`R5`–`R13`) are not repeated here
— they are steps 11, 12a–15, 18 and 22 above, carrying their original text.

One wrinkle to know when reading it: the table in that document drifted out of step
with its own sections. The table said `R4` was `to_search_plan`, while the section
bodies had `R4` as "`search` takes a `requirement`" and `R12` as `to_search_plan`. Both
landed together in [#51](https://github.com/esmporium/esmporium/pull/51), so it does
not matter any more, but the `R` numbers used above are the **section** numbers, not
the table's.

### Context

`PLAN-REQUIREMENTS.md` says where this is going: **requirements move into esmporium**, which
then owns the database, requirement-driven searches, solving, and storing requirements and
their results. esmporium-processing keeps only the analyses, which declare requirements. The
prototype was written to make that move mechanical — it imports only esmporium, pydantic and
the standard library, and a test enforces it.

What is left is the sizing problem: 3 305 src lines, 1 802 test lines and 20 use cases, to be
landed in 100–1000 line PRs.

Two obvious orderings both have a real cost. Starting from the high-level interface — the one
we actually care about — and building complexity outwards churns every PR and re-teaches the
mental model each time. Starting from the lowest-level pieces churns almost nothing, but
leaves each piece unmotivated: it is hard to see why `Aux.match` is a tuple of tuples, or why
a lineage's `role` is required, without the high-level context.

### The ordering: a walking skeleton, then thicken

Three small PRs build a thin end-to-end slice — entries and matching, `Leaf`/`all_of`/
`Requirement`, then `solve` — so that a requirement can actually be solved by **R3**, roughly
1 300 lines in. From there every PR adds exactly one concept.

Three things make the rest cheap:

- **The node types are purely additive.** After R2 the `Node` union has two members. Each
  later node type is one more entry in that union plus one more branch in four small dispatch
  functions (`apply_to_leaves`, `walk_leaves`, `role_paths`, `_eval`). Nothing already written
  is reshaped.
- **The design note lands first (R0),** so every low-level PR can be read against a stated
  target. This is the direct answer to "it is hard to see why the low-level pieces are how
  they are".
- **The use cases grow PR by PR.** `use_cases.py` starts at R3 with one case and each later PR
  adds the cases it unlocks, so every PR ends with "and these real use cases now build and
  solve". Every low-level PR gets a high-level anchor without anyone having to invent one.

Numbered `R0`–`R12` rather than continuing esmporium's `PR1…PR9`, because **nothing here
depends on esmporium's PR4–PR9**; this can run in parallel with them. Only the follow-up
database-backed catalogue is gated on PR6 (parent links) and PR7 (file information).

| PR | Concept added | src | tests | Use cases unlocked |
|---|---|---|---|---|
| R0 | The design note, as docs including ascii or other plain text diagram(s) | ~300 | — | — |
| R1 | Entries, facets and matching | ~310 | ~160 | — |
| R2 | `Leaf`, `all_of`, `Requirement`, `.where()` | ~565 | ~200 | — |
| R3 | **`solve` — end to end works here** | ~450 | ~475 | 14 |
| R4 | `to_search_plan` | ~150 | ~135 | —
| R5 | `Ancestors` lineage | ~325 | ~260 | 15, 17 |
| R6 | The `Constraint` protocol (no shipped checks) | ~425 | ~230 | — |
| R7 | `Covers` | ~190 | ~280 | 01, 03, 04, 05, 11 |
| R8 | `any_of`, `optional` | ~235 | ~300 | 06, 07, 08, 12, 18 |
| R9 | `namespace`, `SameTimeRange` | ~215 | ~270 | 02, 16, 16a |
| R10 | `Sibling` | ~110 | ~170 | 09, 10 |
| R11 | `Aux` | ~280 | ~400 | 13, 19 |
| R12 | `to_search_plan` |
| R13 | Retire the prototype | — | — | — |

Totals: ~3 255 src lines against the prototype's 3 305 — a useful check that the slices cover
the whole thing.

### Why `CatalogueEntry` and not `DatasetFacets`

`DatasetFacets` (`esmporium/search/result_parsing.py`) already mirrors `Dataset`'s facet
columns, so it is the obvious candidate. It is the wrong one, because it is the **write-side**
DTO: parsers produce it and `save_dataset` turns it into a row. It has no surrogate `id`
because the row does not exist yet, and it is `extra="forbid"` precisely so that a parser
which invents a facet fails loudly.

The solver needs the **read-side** projection of a row that does exist: a stable `id` — every
parent link, aux link, metadata lookup and error message keys off it — and a deliberately
*open* `extra`, which is the documented home for project-specific facets used by `group_by`,
`prefer` and auxiliary matching. Merging the two gives one class whose `id` is `None` half the
time and whose `extra` must be forbidden on one path and open on the other.
(Let's think about whether we call this `extra` or something else and how we handle it exactly.)

Inheriting is wrong for a smaller reason: `DatasetFacets` is `DATASET_FACET_COLUMNS` *plus*
`id_project_specific`, whereas `CatalogueEntry.facet()` answers only for
`DATASET_FACET_COLUMNS` + `extra`. A subclass would carry a required `id_project_specific`
field that `.facet("id_project_specific")` then refuses to answer for.

esmporium already has a convention for this exact shape of problem — two classes mirroring the
same facets, kept separate and pinned by a single assertion whose docstring says the
hand-written list is deliberate, because "changing our Dataset model is a big deal"
(`tests/unit/test_schema.py`, `test_dataset_facets_mirror_dataset_columns`). R1 follows it.

The name is `CatalogueEntry` rather than `DatasetRecord` or `DatasetCandidate` because, of its
33 use sites, only three are candidate-shaped (`_choose`'s parameter and `_eval_leaf`'s local).
The rest hold datasets already decided on — `ResolvedGroup.roles`, `Lineage.members`,
`GroupView.roles`, the parent from `parent_of`, the auxiliary data from `linked`, the subject
of `metadata(...)` — plus `InMemoryCatalogue.records`, which is simply the catalogue's
contents, with no requirement in sight. Naming it for the layer that owns it reads correctly
everywhere.

### The PRs

#### R0 — The design note, as docs

No code. Port `PLAN-REQUIREMENTS.md` into esmporium as
`docs/further-background/data-requirements.md`, and list it in `docs/NAVIGATION.md` under
*Further background*, beside *Dependency pinning and testing*. Add a `## Requirements (R0–R12)`
section to esmporium's `PLAN.md` holding the table above.

This is what makes the bottom-up half of the ordering tolerable. It lands the mental model —
the three kinds of "or", the three levels a check can be attached at and what each means when
it fails, what a role path looks like — before any of the pieces arrive, so every later PR can
be reviewed against a stated target.

Keep *Three kinds of "or"*, *The tree*, *Relations*, *Constraints*, *Solving*, *Flow and
storage*, *Queries and facets* and *Findings worth remembering*. Drop the prototype-specific
*Where this is going* and *Known limits*, folding the latter into this document's
*Out of scope* below.

#### R1 — Entries, facets and matching

New package `src/esmporium/requirements/`, with `catalogue.py` and `__init__.py`.

- `CatalogueEntry`: `id`, the nine `DATASET_FACET_COLUMNS`, `extra`, and `.facet(name)`.
- `set_facets(query)`, which flattens a `Query` including `other_terms`; `ClashingFacetError`.
- `matches(query, entry)`; `UnsupportedFacetError`.
- `Catalogue` protocol with `find` only. `InMemoryCatalogue` with `records` and `find`, plus
  the `__post_init__` uniqueness check.

Tests: port `test_matches`, `test_matching_unrecorded_facets_raises`,
`test_other_terms_are_facets_too`, `test_facet_set_twice`, `test_catalog_rejects_duplicate_ids`
and the `record()` helper. Add `test_catalogue_entry_mirrors_dataset_columns` directly below
the existing `test_dataset_facets_mirror_dataset_columns` in `tests/unit/test_schema.py`.

#### R2 — `Leaf`, `all_of`, `Requirement`, `.where()`

`tree.py`: `Leaf` (query, role, `Leaf.of`, role validator), `AllOf`, `all_of`, `as_node`,
`Requirement` (name, tree, where, group_by, prefer, cardinality), `canonical_json`,
`requirement_hash`, `add_facets`, `_normalise`, `effective_query`, `.where()`,
`apply_to_leaves`, `walk_leaves`, `role_paths`, `DuplicateRoleError`, `ConflictingFacetsError`.

The `Node` union is declared here with two members. Say in the PR description that every later
node type is an additive entry in that union plus a branch in four dispatch functions — that
property is what the whole ordering rests on.

Tests: `test_leaf_shorthand`, `test_leaf_needs_role_for_several_variables`,
`test_duplicate_roles_in_all_of`, `test_where_adds_facets_to_every_leaf`,
`test_where_contradicting_a_leaf_is_an_error`,
`test_requirement_where_contradicting_a_leaf_is_an_error`, `test_role_paths`,
`test_project_specific_facets_are_allowed_when_building`, `test_hash_changes_with_content`,
and a tree round-trip.

#### R3 — `solve`: the skeleton closes

`solve.py`: `Explanation`, `Resolved`/`Unresolved`/`NodeResult`, `ResolvedGroup`/
`UnresolvedGroup`/`SolveResult`, `_Context`, `_group_values`, `_eval_leaf` (no lineage,
auxiliary data or constraints), `_eval_all_of`, `_choose` (i.e. `prefer` and `cardinality`),
`_merge`, `_worst`, `_label`, `describe_query`, `solve`.

`solve(PATTERN_EFFECT, catalogue)` works. So do grouping and fan-out — `group_by` including
`variable` or `experiment` — which is the least obvious third of the design and is now
demonstrable rather than described.

Introduce `tests/unit/requirements/use_cases.py`, seeded with `14-pattern-effect`, the
auxiliary-free `atmos`/`land`/`ocean` helpers, the alias tuples (`CONTROL`, `SCENARIOS`,
`ABRUPT`, …), and `test_use_cases.py::test_use_case` parametrised over the `USE_CASES` dict —
round-trip, hash, and solve against `satisfying_catalogue`. Port `satisfying_catalogue` in its
`find`-only form; it grows a branch per PR alongside the feature it serves.
[We'll think about all these helpers. Lots of them either obscure what is actually going on,
or are things we can just put in the package so there'll be some thinking here.]

Tests: `test_all_satisfied`, `test_required_variable_missing`, `test_ambiguous_grids_and_prefer`,
`test_ambiguous_despite_prefer_says_what_was_preferred`, `test_explanation_is_readable`,
`test_project_specific_facets_come_from_the_catalogue`, `test_facet_no_dataset_knows_is_an_error`.

If this runs long, move the `use_cases.py` seed to R4; the skeleton itself is ~450 src and
~250 test lines.

#### R4 — `search` takes a `requirement`

Here is the first step to combining search and requirement logic. Update `search` to take a requirement, instead of a `QueryProtocol`. This will allow us to start performing live ESGF searches for simple use cases on CMIP7 data, to track what is currently available, what will be available in future (what was not satisfied becomes satisfied on another search). This will also mean we need to add a catalogue that is backed by our database, so we can test this live, rather than than only using the InMemoryCatalogue (we will keep the InMemoryCatalogue for testing, likely forever). We may need to update the catalogue protocol class too to make this work. If we need to make such a change, that is ok.

This PR will alter search test logic and may alter catalogue test logic. It will require us to add a database-backed catalogue and associated tests (potentially we should split this in three: 1) alter search to take a requirement 2) add a database-backed catalogue 3) add integration tests of specifying a requirement, performing a search (which saves everything it gets in a dumb way, rather than trying to be smart and only saving what is actually required) and then getting the trees which match the requirement using the database-backed catalogue).
