# Plan for steps 15b to 18: `Spans`, version pinning, `rank` and `Aux`

Written 2026-12-17, while step 15 (`Sibling`, PR #92) is still being finished.
Revised the same day after review on the `-zn` branch: every doc now has a
**Decisions** table for what was answered, and **Questions** only for what is still
open.

This folder is the detailed plan for the four steps after `Sibling`. The aim is
that each step's logic, and as many of its questions as possible, are settled
before the work starts, so each PR can run straight through.

| Doc | Step | One line |
|---|---|---|
| [15b-spans.md](15b-spans.md) | 15b | A check on **one** dataset's own length: "the control is at least 30 years long" |
| [15c-spans-from-branch.md](15c-spans-from-branch.md) | 15c | "At least 150 years **from where the run branched**" |
| [16-version-pinning.md](16-version-pinning.md) | 16 | "Use **this** version of this dataset", as a filter |
| [17-rank.md](17-rank.md) | 17 | `prefer` becomes `rank`: ordered, pluggable, and able to rank versions |
| [18-aux.md](18-aux.md) | 18 | Cell areas and land/sea fractions, linked by an injectable linker and recorded as links |
| [ground-truth.md](ground-truth.md) | all | What live ESGF looked like on 2026-12-17, and how it was measured |

## How to answer the questions

Every doc ends with numbered questions, each with a recommendation. The numbers have
a letter for their step so they can be referred to across docs:

- `S` -- Spans (15b)
- `C` -- Spans from the branch (15c)
- `V` -- version pinning (16)
- `R` -- rank (17)
- `A` -- Aux (18)
- `X` -- cross-cutting, at the bottom of this page

Answer inline, on the PR or by editing the file: `@claude yes`, `@claude no, because
...`, or a correction of the question itself. A one-word answer is enough where you
agree with the recommendation.

## Where each step sits in the pipeline

The four steps touch four different places. That is the main reason they can be
four separate PRs.

```text
   Requirement
       │
       │ to_search_plan                        (none of the steps change this:
       ▼                                        V3 and A4 decided)
   search ──► database ◄── find_aux_by_id      ◄─────── 18: a new walk, like
       │          │                                      find_parents_by_id
       │          │
       │          ▼
       │   ┌─────────────────────────────────────────────────────────────┐
       │   │ find: one entry per dataset, being ONE of its versions      │
       │   │   exclusions:  allow_retracted, version pins     ◄── 16     │
       │   │   which version wins: newest, or a version rank  ◄── 17     │
       │   └─────────────────────────────────────────────────────────────┘
       │          │
       │          ▼
       │   per group, per leaf:
       │     _choose: which DATASET fills the role
       │       rank (was prefer): gn before gr, ...           ◄── 17
       │       cardinality: ONE (ambiguous if tied) or ALL
       │          │
       │          ▼
       │     lineage: Ancestors / Sibling
       │          │
       │          ▼
       │     aux: each chosen dataset's links, and its
       │          lineage members' links                      ◄── 18
       │          │
       │          ▼
       │     constraints: Covers, SameTimeRange, Spans,       ◄── 15b
       │                  SpansFromBranch                     ◄── 15c
       │          │
       ▼          ▼
   SolveResult: satisfied / unsatisfied / ambiguous / couldnt_answer
                                                  │
                     enrich_by_id_inputs ◄────────┤  (Spans asks for ranges, as
                     find_parents_by_id_inputs ◄──┤   Covers does)
                     find_aux_by_id_inputs ◄──────┘  18: new, as parents have
```

Read top to bottom, a dataset's journey is:

1. **found** by a search, every version of it, and saved;
2. **one version chosen** per dataset by `find` (steps 16 and 17 change *how*);
3. **one dataset chosen** per role, per group, by `rank` (step 17 renames and
   generalises `prefer`);
4. **its relatives attached**: control, sibling, and now aux (step 18);
5. **judged** by constraints (step 15b adds one).

## The PRs, in order

| PR | Step | What it does | Size |
|---|---|---|---|
| 15b | 15b | `Spans` constraint; use cases 09, ECS and TCR gain it | small |
| 15c | 15c | `SpansFromBranch`; ECS and TCR move to it | small |
| (small) | | sticky retraction in ingestion (timing free) | small |
| 16 | 16 | `DatasetRef`, version pins (filter), `allow_retracted` replaces `VersionFilter`, `one_version_only`, version ordering fixed | medium |
| (small) | | `ParentVersionFix`, if wanted (V13) | small |
| 17 | 17 | `prefer` → `rank`: an ordered tuple of rankers, pluggable, version ranking in `find`; ties reported, never broken silently | medium |
| 18a | 18 | aux links in the database: table, `SameRun` / `SameModelGrid` linkers, `find_aux_by_id` | large |
| 18b | 18 | `Aux` in requirements: roles, required/optional, `accept` checks, lineage, `NEEDS_FIND_AUX`, `missing_aux` | medium |
| 18c | 18 | `AuxFix`, the `cell_measures` note | small |

`allow_retracted` is placed in step 16 rather than 17 (the PLAN has it in 17).
See [V6](16-version-pinning.md#decisions): pinning is the first thing to need a
plain "may I have retracted data?" switch, and keeping the old three-way
`VersionFilter` alongside pins would mean designing their interaction twice.

Step 18 is split in two the way ancestry was (step 10 recorded parent links, step 11
read them in requirements). See [18-aux.md](18-aux.md#the-pr-split).

## What the four steps share

Three ideas recur, and are worth settling once:

**1. Naming a dataset: `DatasetRef`.** Version pins (16) and aux fixes (18c) both
name *one dataset*, whatever its version. They name it by **our own database ID**,
never ESGF's `id_project_specific`, which comes from ESGF and is not something we
control or check ([X1](#decisions)). Since an ID is unreadable, a small helper takes
an ID, filters on the `Dataset` table, or both:

```text
  DatasetRef(id=4821)                          the ID decides
  DatasetRef(model=..., experiment=..., ...)   the filters must match exactly one
                                               dataset, else an error naming 0 or all
  DatasetRef(id=4821, model=..., ...)          the ID decides, the filters double-check
```

Generated, not typed: `SolveResult.version_pins()` writes `DatasetRef`s with both. The
cost, accepted: an ID only means something in the database that issued it, so a
requirement with pins cannot move to another database (it fails loudly, through the
double-check) and hashes differently in each. Details in
[16-version-pinning.md](16-version-pinning.md#where-the-pin-is-written).

**2. "Record once, read when solving."** Parents work this way: a walk
(`find_parents_by_id`) records links, and `solve` reads them, saying
`couldnt_answer` / `NEEDS_FIND_PARENTS` when nobody has looked yet. Step 18 works the
same way (the PLAN's `via="link"`, with `via="match"` removed). Steps 15b and 15c read
enrichment the same way `Covers` does.

**3. A filter excludes; a ranking orders.** This is the line between 16 and 17, and
it is the PLAN's own: a ranking cannot refuse (a retracted version ranked last
still wins if it is the only one), so anything which must *exclude* stays a filter.

```text
              filter (16)                         ranking (17)
   "only these count"                  "of what counts, this one first"
   ───────────────────                 ─────────────────────────────────
   allow_retracted=False               newest version first (the default)
   version pin: v20191112              gn before gr
   result: a dataset can VANISH        result: a dataset never vanishes,
   (and the solve says why)            it just loses
```

**4. Enrichment and links are different things.**
<a id="enrichment-and-links-are-different-things"></a>
Three walks run between a search and a solve, and only one of them is enrichment:

```text
                   adds to ONE dataset version        records a RELATION between
                   facts about itself                 two dataset versions
                   ──────────────────────────         ────────────────────────────
  enrich_by_id     ✔ time range, calendar,            ✘
                     bounds, header attributes
                     (incl. branch_time, parent_*)
  find_parents_by_id                                  ✔ child version → parent version
                                                        (DatasetParentLink)
  find_aux_by_id                                      ✔ data version → aux version
                                                        (DatasetVersionAuxLink)

  solve asks with:  NEEDS_ENRICHMENT                  NEEDS_FIND_PARENTS / NEEDS_FIND_AUX
  inputs:           enrich_by_id_inputs               find_parents_by_id_inputs /
                                                      find_aux_by_id_inputs
```

The line: **enrichment** reads what a dataset version says about itself (its files'
times and headers) and never searches ESGF for other datasets. A **link walk** looks
for *other* datasets, searches ESGF for them, and records a choice between them, which
a fix can correct. `find_parents_by_id` reads facts that enrichment recorded (the
header's `parent_*` and `branch_time*`), but what it adds is the link, so it is a
link walk. The PLAN's "enrich this dataset to add the auxiliary links" should read
"run `find_aux_by_id`"; when this plan's decisions move into `PLAN.md`, the wording
moves with them.

## Order of the steps

The order is 15b → 15c → 16 → 17 → 18a → 18b → 18c, with the two small PRs
(sticky retraction, `ParentVersionFix`) wherever they fit. The PLAN's own order was
15b → 16 → 17 → 18. Nothing forces 18 to wait for 16 and
17: aux candidates come from `find` like everything else, and only *pinning* an aux
dataset's version needs 16. But step 19 (monthly downloads at scale) waits for 18,
so doing 18 sooner unblocks phase 4 sooner. See [X2](#decisions).

## Decisions

Answered on the `-zn` branch, 2026-12-17.

| | Question | Decided |
|---|---|---|
| X1 | The dataset key | Our database ID, through `DatasetRef` (ID, filters, or both). Not `id_project_specific`. Versions accepted with or without the `v`. Pins are not portable between databases, accepted |
| X2 | Order of the PRs | Kept, with 15c added after 15b |
| X3 | Breaking hashes | Once, at the end |
| X4 | Where this plan lives afterwards | Each doc becomes its feature's design note as its PR lands; decisions move into `PLAN.md`; this folder, `ground-truth.md` included, is deleted when 18b lands (anything worth keeping from `ground-truth.md` moves elsewhere) |
| (new) | Are finding parents and finding aux enrichment? | No: they are link walks. See *Enrichment and links are different things* above |

## Questions still open, across all docs

| | Doc | One line |
|---|---|---|
| S10 | [15b](15b-spans.md#questions) | `within` as `datetime.date`, half-open, first of a month |
| C1-C3 | [15c](15c-spans-from-branch.md#questions) | name; how exact "starts at the branch" is; order |
| V12 | [16](16-version-pinning.md#questions) | `one_version_only`: `ambiguous` in a solve, an exception only from `find_datasets` |
| V13 | [16](16-version-pinning.md#questions) | `ParentVersionFix`: own small PR after 16, or in 16 |
| A16-A20 | [18](18-aux.md#questions) | same-run check; ties; fixed vs monthly aux; `cell_measures` note; one linking policy per database |
