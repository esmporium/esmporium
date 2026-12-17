# Plan for steps 15b to 18: `Spans`, version pinning, `rank` and `Aux`

Written 2026-12-17, while step 15 (`Sibling`, PR #92) is still being finished.

This folder is the detailed plan for the four steps after `Sibling`. The aim is
that each step's logic, and as many of its questions as possible, are settled
before the work starts, so each PR can run straight through.

| Doc | Step | One line |
|---|---|---|
| [15b-spans.md](15b-spans.md) | 15b | A check on **one** dataset's own length: "the control is at least 30 years long" |
| [16-version-pinning.md](16-version-pinning.md) | 16 | "Use **this** version of this dataset", as a filter |
| [17-rank.md](17-rank.md) | 17 | `prefer` becomes `rank`: ordered, pluggable, and able to rank versions |
| [18-aux.md](18-aux.md) | 18 | Cell areas and land/sea fractions, found narrow-to-broad and recorded as links |
| [ground-truth.md](ground-truth.md) | all | What live ESGF looked like on 2026-12-17, and how it was measured |

## How to answer the questions

Every doc ends with numbered questions, each with a recommendation. The numbers have
a letter for their step so they can be referred to across docs:

- `S` -- Spans (15b)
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
       │ to_search_plan                        (none of the four change this,
       ▼                                        if V3 and A5 go as recommended)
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
       │     constraints: Covers, SameTimeRange, Spans        ◄── 15b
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
| 15b | 15b | `Spans` constraint, use case 09 gains it, ECS/TCR examples | small |
| 16 | 16 | version pins (filter), `allow_retracted` replaces `VersionFilter`, version ordering fixed | medium |
| 17 | 17 | `prefer` → `rank`: an ordered tuple of rankers, pluggable, version ranking in `find` | medium |
| 18a | 18 | aux links in the database: table, per-project ladder, `find_aux_by_id` | large |
| 18b | 18 | `Aux` in requirements: roles, required/optional, lineage, `NEEDS_FIND_AUX` | medium |

`allow_retracted` is placed in step 16 rather than 17 (the PLAN has it in 17).
See [V6](16-version-pinning.md#questions): pinning is the first thing to need a
plain "may I have retracted data?" switch, and keeping the old three-way
`VersionFilter` alongside pins would mean designing their interaction twice.

Step 18 is split in two the way ancestry was (step 10 recorded parent links, step 11
read them in requirements). See [18-aux.md](18-aux.md#the-pr-split).

## What the four steps share

Three ideas recur, and are worth settling once:

**1. A dataset key.** Version pins (16), version preferences (17) and aux fixes (18)
all need to name *one dataset* regardless of version. The database already has
one: `Dataset.id_project_specific` (e.g.
`CMIP6.CMIP.CSIRO.ACCESS-ESM1-5.piControl.r1i1p1f1.Amon.tas.gn`), carried on every
`CatalogueEntry`. For CMIP5 it names a *bundle* of variables, so it needs the
variable alongside it. See [X1](#questions).
[We want to use our IDs to identify datasets. Do not trust id_project_specific, that comes from ESGF and who knows what is in there.

The issue with using IDs is that they are integers, so aren't human readable.
Let's use a helper object that can take IDs or filters to apply to our dataset table.
If only the ID is provided, just use that to identify the dataset.
If only the filters are provided, use them to identify the dataset. If zero or more than one dataset matches, raise an error.
If both the ID and the filters are provided, use the ID to identify the dataset then make sure that it matches the given filters as a double check.
]

**2. "Record once, read when solving."** Parents work this way: a walk
(`find_parents_by_id`) records links, and `solve` reads them, saying
`couldnt_answer` / `NEEDS_FIND_PARENTS` when nobody has looked yet. Step 18 is
recommended to work the same way (the PLAN's `via="link"`, with `via="match"`
removed as you asked). Step 15b reads enrichment the same way `Covers` does.
[Agree]

**3. A filter excludes; a ranking orders.** This is the line between 16 and 17, and
it is the PLAN's own: a ranking cannot refuse (a retracted version ranked last
still wins if it is the only one), so anything which must *exclude* stays a filter.

```text
              filter (16)                         ranking (17)
   "only these count"                  "of what counts, this one first"
   ───────────────────                 ─────────────────────────────────
   allow_retracted=False               newest version first (the default)
   version pin: v20191112              prefer v20191112 if it is there
                                       gn before gr
   result: a dataset can VANISH        result: a dataset never vanishes,
   (and the solve says why)            it just loses
```

[Agree]

## Order of the steps

The PLAN's order is 15b → 16 → 17 → 18. Nothing forces 18 to wait for 16 and
17: aux candidates come from `find` like everything else, and only *pinning* an aux
dataset's version needs 16. But step 19 (monthly downloads at scale) waits for 18,
so doing 18 sooner unblocks phase 4 sooner. See [X2](#questions).

## Questions

**X1. The dataset key.** Pins (V1), version preferences (R5) and aux fixes (A12) all
name one dataset, whatever its version. I'd use `(id_project_specific, variable)`,
written as the dataset's id string with `variable` added only where the project
bundles variables (CMIP5), and accept `"v20191112"` or `"20191112"` for the version
part when a full versioned id is pasted. It is already on every entry, it is what
ESGF calls the dataset (minus the version), and users can copy it from a search
result. Correct me if you would rather key on facets (model, experiment, variant,
...), which reads better but is longer and differs per project.
[See above. I am fine with "v20191112" or "20191112", see comments elsewhere]

**X2. Order of the PRs.** Keep 15b → 16 → 17 → 18a → 18b? I'd keep it: 15b is small
and finishes 15's use cases while they are fresh, and 16 and 17 change `find`, which
18b's aux lookups go through, so doing 18 last means its `find` calls are written
once against the final signature. The cost is that phase 4 starts later.
[Order is fine]

**X3. Breaking.** Every stored `requirement_hash` changes in 16 (pins), 17 (`rank`,
`allow_retracted`) and 18b (`Leaf.aux`). `CMIP-Output-Tracking` uses neither
`prefer` nor `versions` today (checked), so the only work there is clearing or
re-stemming tracked searches, once, after 18b. I'd do it once at the end rather
than after each PR. Agreed?
[Agree]

**X4. Where this plan lives afterwards.** When each PR lands, its doc here either
becomes the design note for that feature (as `data-requirements.md` did for R0) or
is deleted, with the decisions moved into `PLAN.md`. I'd fold the decisions into
`PLAN.md` and delete this folder when 18b lands, keeping only `ground-truth.md`
(or merging it into an existing background doc). Your call.
[Move docs to design notes as we go. Move decisions into `PLAN.md` and delete this folder when 18b lands (including `ground-truth.md`, that should be moved elsewhere if we want to keep it)]
