# Expressing analysis data requirements

Design note for the requirements system in `src/esmporium/requirements/`. It landed
ahead of the implementation (R0, see `PLAN.md`) so that every later PR can be read
against a stated target.

Written: 2026-09-14.
Updated: 2026-09-30

## Three kinds of "or"

| Kind | Example | Expressed as |
|---|---|---|
| Alias | `abrupt-4xCO2` / `abrupt4xCO2`, `fLuc` / `fLUC` | Tuple facet values in `Query` |
| Fan-out | Any of the piClim experiments, each analysed separately | `group_by` includes the facet |
| Alternative | `sfcWind` or (`uas` and `vas`) | `any_of(...)`: first that can be satisfied wins |

Most "or"s in the use cases are fan-outs.

## Groups

A requirement is solved **once per group**.
A group is a set of datasets from which we try to meet the requirement:
ECS across forty models is forty groups, each solved and reported on its own.

`group_by` on the `Requirement` names the facets to split on, so `group_by=("model",)`
gives one group per model. The groups are not listed up front. They are discovered
from what the search found — the distinct combinations of those facet values across
every leaf's candidates — so if twelve models published the variables you asked for,
you get twelve groups.

```text
group_by = ("model",)

  the tree                          the groups
  (written once)                    (discovered from the candidates)

      all_of                        ┌── CanESM5      ─┐
      /  |  \                       ├── MPI-ESM-LR   ─┤   the tree is solved
   tas  rsdt rlut                   └── ACCESS-CM2   ─┘   once for each
```

This is the difference between data an analysis needs *together* and data it repeats
*over*. Datasets needed together are separate leaves: ECS wants tas, rsdt, rlut and
rsut in the same group, so it has four. A facet the analysis simply repeats over goes
in `group_by` instead: pattern scaling's nine variables are nine separate groups, so
they are one leaf with `variable` in the group key, not nine leaves.

Within a group, a leaf is filled by **exactly one** dataset. Several surviving
candidates make the group `ambiguous`, none makes it `unsatisfied`, and every group
is judged on its own — one model can be satisfied while the next is not.

(That is `Cardinality.ONE`, the default. `Cardinality.ALL` is for an analysis
whose subject *is* the spread across candidates — see
[Which one gets picked](#which-one-gets-picked).)

## The tree

A requirement is a **tree**: one root node at the top branching downward to *leaves*
at the tips (drawn upside down, like a family tree). Two general terms recur
throughout this note:

- a **leaf** is a node with nothing below it — the end of a branch;
- an **internal node** has children and exists to group or wrap them.

The nesting is the point. A calculation's data needs are naturally "all of these,
and optionally those, or else that one", and a tree is what expresses that shape:

```text
Requirement                 ← root (an internal node; always has one child)
   └── all_of               ← internal node: needs ALL of its children
       ├── leaf: tas        ← leaf: one dataset, nothing below it
       ├── leaf: rsdt       ← leaf
       └── scope            ← internal node: wraps a child, renames its leaves
           └── ...
```

The building blocks, from the tips up. The one rule to hold onto is what each of them
takes: **a leaf takes a query, everything else takes nodes.** That is the quickest way
to tell a leaf from a container.

A leaf is built with `leaf(query=..., role=...)`, naming both of its parts rather than
inferring either: a leaf is where every fact about a dataset ends up, and neither what
it asks for nor what it is called is worth guessing at. Internal nodes, which handle
some of the logic, such as `all_of` and `any_of` take any number of children, and
`scope` takes a name as well as a child.

- **`leaf(query=..., role=..., aux=, lineage=, constraints=)`** — exactly
  one dataset per [group](#groups), because a leaf carries everything about one
  dataset and that is where the work happens. A facet with several values is an OR, exactly as in esmporium, so `variable=("fLuc", "fLUC")` takes either.
  The role says what the dataset is *for*, which is why pattern scaling's nine variables sit in one leaf called `field`,
  with the variable itself in the group key. See [A role is not a variable](#a-role-is-not-a-variable) below.
- **`all_of`, `any_of` (ordered) and `optional`** — build **internal nodes, not
  leaves**: each holds child nodes (leaves, or other internal nodes) and says how to
  combine them. `all_of` needs every child; `any_of` takes the first child that can be
  satisfied; `optional` includes its child when the child's own constraints are met,
  otherwise it is absent. They take *nodes* as arguments, whereas a leaf takes a
  *query*.
- **`scope(name, child, constraints=)`** — an internal node that prefixes roles, so the same role can appear twice (`abrupt4x.tas` and `abrupt2x.tas`), and holds checks which compare leaves.
- **`requirement(tree=, name=, group_by=, where=, prefer=, cardinality=, constraints=)`** — the root.
  `tree`, `name` and `group_by` are required: a grouping decides what one group is, so it is
  stated rather than defaulted. Write `group_by=("model", "variant_label")` when that is what you want.

Every node has the same three ways to say something about the leaves below it, and each pushes down to the leaves:

| Helper | Sets | Contradiction |
|---|---|---|
| `.where(query)` | facets on each leaf's query | raises `ConflictingFacetsError` |
| `.with_lineage(relation)` | how each leaf finds its control | raises `ConflictingLineageError` |
| `.with_constraints(*checks)` | checks on each leaf, one leaf at a time | adds |

`.where()` takes a query, in any style, rather than keyword facets — for the same
reason a leaf does. A query can name any facet, including one only a project names,
so `.where(QueryCMIP5(product="output1"))` works; keywords could only have reached
the facets `Query` declares, which made CMIP5's `product` a facet a leaf could hold
but nothing above it could add.

`Requirement.where` does the same thing for the whole tree, and raises the same
error when a leaf already sets a facet differently: **set each facet once.**

There is deliberately no node for "one experiment": that was four separable
things in a trench coat (shared facets, a lineage, scoped checks and a role
prefix), and each now has one home.

Role paths look like `tas`, `control.tas`, `chain.0.tas`, `nbp.sftlf`
and, inside a scope, `abrupt4x.control.tas`.

### A role is not a variable

Most of the roles above read like variable names, and that is a coincidence of the
analyses which happen to be drawn here, not what a role is. It is worth pinning down,
because `variable` does two completely different jobs depending on where it is put,
and only one of them has anything to do with roles.

Pattern scaling is the clearest case. It scales *a* field against global mean
temperature, and there are nine candidate fields. It does not need nine datasets
together — it needs one at a time, nine times over. So it is **one leaf, with nine
variables in its query, and a role which is not a variable name at all**:

```text
leaf(
    query=Query(variable=("tas", "tasmax", "tasmin", "huss", "pr",
                          "sfcWind", "ps", "rsds", "rlds")),   ← an OR: any one of these
    role="field",                                              ← ONE slot, named for
)                                                                what it is FOR

group_by = ("model", "variant_label", "experiment", "variable")
                                                   └────┬───┘
                                                 variable SPLITS the analysis

  role paths: {"field"}          one slot, not nine

  and the tree is solved once per combination:
      CanESM5 / r1i1p1f1 / ssp126 / tas    → field = one dataset
      CanESM5 / r1i1p1f1 / ssp126 / pr     → field = one dataset
      CanESM5 / r1i1p1f1 / ssp245 / tas    → field = one dataset
      ...
```

The two homes of `variable`, side by side:

```text
   variable in the LEAF'S QUERY          variable in GROUP_BY
   ────────────────────────────          ────────────────────
   "any of these will do"                "solve the whole tree
   pick ONE per group                     once per value"
   → one dataset                         → many groups
```

ECS is the other case, and the reason roles so often *look* like variables. It needs
tas, rsdt, rlut and rsut **in the same group**, to regress one against the others — four
different datasets, so four leaves. Naming each role after its variable is then simply
the clearest thing to call it. That is a fact about ECS, not a rule about leaves.

The test to apply: if the analysis wants these datasets *together*, they are separate
leaves; if it repeats *over* them, they are one leaf and a `group_by` entry.

#### Which one gets picked

"Any of these will do" still has to end in one dataset, so when a leaf's query lists
several values and the search finds more than one of them in a group, something has to
choose. Two settings on the `Requirement` do it, in this order:

1. **`prefer`** decides. It is a mapping of facet to values in order of preference,
   `prefer={"variable": ("sfcWind", "uas")}`, and the earliest value listed wins. It is
   not special to `variable` — `prefer={"grid_label": ("gn", "gr")}` breaks the same
   kind of tie on any facet, project-specific ones included.
2. **`cardinality`** says what happens if a tie *survives* `prefer` — because no
   `prefer` entry covers the facet they differ on, or because they are equal on it.
   `Cardinality.ONE` (the default) makes the group **ambiguous**;
   `Cardinality.ALL` keeps every remaining candidate.

```text
   group: CanESM5 / r1i1p1f1 / ssp126
   leaf query: variable = ("sfcWind", "uas", "vas")   ← any of these will do

   found in this group        prefer = {"variable": ("uas", "sfcWind")}
   ──────────────────         ────────────────────────────────────────
     sfcWind  ─┐
     uas      ─┼──► prefer ──►  uas is listed first
     vas      ─┘                → uas, and the group is SATISFIED

                              no prefer entry for variable
                              ────────────────────────────
     sfcWind  ─┐                Cardinality.ONE  → AMBIGUOUS
     uas      ─┼──►  tie   ──►                         (nothing is picked)
     vas      ─┘                Cardinality.ALL  → all three are kept
```

The important half of that is the second one: **ambiguity is an outcome, not a pick.**
A group is never satisfied by guessing, and an ambiguous group is reported rather than
quietly dropped, so the fix is yours to make — add a `prefer` entry, narrow the leaf's
query, or move the facet into `group_by` so the values stop competing.

Which is the case that does not arise: with `variable` in `group_by`, as in pattern
scaling above, several variables never tie, because each one is a group of its own.

Still to decide, and it needs the solver to be real before it is worth settling: what
happens when two `prefer` entries disagree, one facet favouring one candidate and
another facet favouring the other. `prefer` is written as a mapping, whose order is
deliberately not part of the requirement's hash, so it does not currently say which
facet outranks which.

#### One requirement, drawn in full

The diagram below draws one concrete requirement: equilibrium climate sensitivity
(ECS) — temperature and top-of-atmosphere radiation from the abrupt-4xCO2
experiment (optionally also 2x and 0.5x), each traced back to its piControl, which
must cover it. It shows the two things that are easy to miss in prose: the three
levels a check attaches at (leaf, scope, requirement), and how role names gain
their prefixes from the scopes above them. **Leaves are green; every other node is an internal
node (blue) that groups or wraps them** — `all_of` needs all its children, `optional`
may drop its child, and a `scope` renames the leaves below it.

```mermaid
flowchart TD
    R["<b>Requirement: ecs</b><br/>where reporting_interval = mon<br/><i>(requirement-level facet)</i>"]
    R --> A{{all_of}}
    A --> NS4["<b>scope: abrupt4x</b><br/>constraint: SameTimeRange<br/><i>scope level — compares the leaves below</i>"]
    A --> O2(["optional"])
    A --> O05(["optional"])
    O2 --> NS2["scope: abrupt2x<br/><i>same shape; dropped if its<br/>constraints can't be met</i>"]
    O05 --> NS05["scope: abrupt0p5x<br/><i>same shape</i>"]
    NS4 --> A4{{"all_of<br/>• where experiment = abrupt-4xCO2 / abrupt4xCO2 <i>(alias 'or')</i><br/>• lineage: Ancestors → role 'control'<br/>• constraint: Covers(control) — <i>leaf level, per leaf</i>"}}
    A4 --> T["leaf: tas"]
    A4 --> D["leaf: rsdt"]
    A4 --> L["leaf: rlut"]
    A4 --> S["leaf: rsut"]
    T -.->|fills| RP["roles:<br/>abrupt4x.tas<br/>abrupt4x.control.tas"]

    classDef leaf fill:#e8f5e9,stroke:#43a047,color:#1b5e20;
    classDef internal fill:#e3f2fd,stroke:#1e88e5,color:#0d47a1;
    class T,D,L,S leaf;
    class R,A,NS4,O2,O05,NS2,NS05,A4 internal;
```

## Relations

`group_by` applies to the datasets a leaf selects. Everything else hangs off one of those:

- **`Ancestors(until=..., role=..., max_hops=16)`** walks the parent links a parent walk recorded (`esmporium.db.find_parents_by_id`, from file headers or the search index depending on the project). `until` is a query, written in any style, and **every** facet it sets has to match — so in practice it names the experiment and nothing else, which is what "walk back to the control" means: `Query(experiment=("piControl", "esm-piControl"))`. Naming more is allowed and occasionally right, but note that a query written in a project's own names sets `project` for you, which then has to match too. `until` is tested against each *parent*, never against the dataset the lineage hangs off, so a chain can pass through a dataset of the kind it is looking for, stopping at the first parent which matches. It cannot *start* at one: `find_parents_by_id` stops at a dataset matching `until` and records no parent for it, so a lineage which began there would have nothing to walk, however many times the walk was run. A leaf which can only select such datasets is refused when the requirement is built; a leaf which selects one among others reports it unsatisfied when solved. To trace a dataset back to another of its own kind, say in `until` how the two differ, e.g. by naming the ancestor's `variant_label`. `role` is **required**, names the dataset it stops at, and is what constraints refer to: e.g. write `role="piControl"` when walking back to piControl, `role="historical"` when that is where you stop. The experiment (facet) value should be written correctly. No hardcoding of where to stop, that is the user's role. `max_hops` is a guard rather than the stopping rule, set well above any real lineage, and is the same guard under the same name as `find_parents_by_id`'s.
- **`Sibling(query, match_on=..., role=...)`** matches facets instead. piClim-histall and piClim-control are both children of piControl, so ERF needs this.
- **`Aux(query, required=, also_for_lineage=)`** is auxiliary data, **named explicitly** by the user: sftlf for land variables, sftof for ocean ones, and areacella, areacello or areacellr. There is no built-in mapping.
  - The solve only follows **links**, recorded once at enrichment so every analysis reads the same answer. There is no matching at solve time. A dataset with no link for the role is unsatisfied, with a reason saying how to create the link.
  - `also_for_lineage` (True by default) says whether the control needs the auxiliary data too.

Links are made at enrichment, in two ways:

- **Cell areas, automatically**, from each file's **`cell_measures`** attribute, e.g. tas → areacella. A file whose `cell_measures` is wrong is corrected through fixes.
  `cell_methods` names an area type, not a variable, so it isn't used.
- **Land and sea fractions, by opt-in rules**, because no attribute records them. The user passes rules to enrichment saying which fraction serves which variables, and how to match them: strict by default (model, grid, experiment, variant), with fallback levels opt-in.

A link goes from one dataset version to another and records what made it (`cell_measures` or the rule's name). A link to a retracted version is kept, and whether it may be used is decided at solve time, as it is for parents.

## Constraints

A `Constraint` returns `Pass`, `Degraded(msg)` or `Fail(msg)`.
`Constraint` is generic in the catalogue it needs.
A constraint which needs information the `Catalogue` protocol does not provide
defines a protocol next to itself which adds the methods it needs,
and is a constraint over that protocol.
That suits a question about the catalogue as a whole,
such as how many variants a model published, which is about other rows rather than any one dataset;
no shipped constraint needs one yet.
A fact about one dataset version goes on the entry instead:
`Covers` reads each entry's `time_ranges` and each lineage's `branch_points`,
and says so with `reads_time_info = True`, so the solver loads them.
A constraint which cannot answer returns `NeedsEnrichment` or `MissingFeature`,
or raises `ConstraintNotEvaluableError`, which is reported as unsatisfied;
anything else it raises ends the solve.

*Revised in step 12c's PR D.* This said `Covers` was a `Constraint[CatalogueWithTimeInfo]`,
adding `get_time_range` and `get_branch_time_in_parent`,
and that any exception was reported as a failure.
Enrichment moved the facts onto the entry and the edge
([enrichment.md](enrichment.md), "The design switch this forces"),
and PR B narrowed what is caught.

**Where a check goes decides what happens when it fails**, which is the point of
attaching them at three levels:

- **On a leaf** (most checks): it sees that dataset and its lineage. A failure
  fails that leaf, so an `optional` part around it is simply dropped.
- **On a scope**: it sees everything inside. This is the home for checks
  which compare leaves.
- **On the requirement**: it sees the whole group.

Shipped checks:

- **`Covers(role, target, mode="containment" | "overlap", min_overlap=, pad=, ideal_min_overlap=, ideal_pad=)`** — e.g. the control covers the dataset's span, mapped through branch times along the whole chain. `mode` is stated rather than inferred, because containment cannot be written as a number; `min_overlap` and `pad` are `TimeDelta`s, stated in no calendar, rather than fractional years, and calendars are handled. The `ideal_*` thresholds are the soft ones, and are what produce `Degraded`. `role` and `target` name datasets **as the lineage names them**, which is why a lineage's `role` is required: `Covers(role="control")` and `Ancestors(role="control")` are visibly the same thing. `"self"` is the anchor, `"chain.<i>"` an intermediate parent, `"end"` works without knowing the name. Two things are still moving: nothing records a time range yet, so against `DatabaseCatalogue` the group comes back in `couldnt_answer` with `NEEDS_ENRICHMENT` rather than as unsatisfied, and the `align` argument it still carries is removed in PR R2, after which comparing on a shared calendar is `SameTimeRange`'s job. See [the enrichment notes](enrichment.md) and `PLAN.md` step 12c.
- **`SameTimeRange(roles)`** — a cross-leaf check: a Gregory regression uses temperature and radiation together, so ECS puts this on its scope. Identical periods pass, overlapping ones degrade (naming the overlap), disjoint ones fail.

**Serialisation:** constraints are stored with their import path, so they must be pydantic models if their requirement is to be stored in a database. Solving does not need this.

## Solving

`solve(requirement, catalogue)` is greedy, with no backtracking. This choice means that we need to give clear error messages, to help users be able to spot places where there might be solutions that they could try. The setup below should also keep the door open to doing non-greedy solving too, but we are not implementing that now as we think that the cost of non-greedy search is not worth the benefit (which we expect to be very small). We will re-evaluate that once we start working with real data.

- **Groups** are the union of `group_by` values over every leaf's candidates.
- **Leaves** apply `prefer`, then work out their lineage, auxiliary data and own checks. If several candidates remain, the group is `ambiguous`.
- **Ambiguous results are never skipped**: `any_of` stops at them, and `optional` passes them on.
- **Output:** satisfied, unsatisfied and ambiguous groups, each with an explanation tree (`SolveResult.explain()`). Per node, `NodeResultOk` and `NodeResultNotOk` carry the roles, lineages, choices and notes that are merged upwards.

`Catalogue` is a protocol with `find`, `parent_of` and `linked`.
`find` and `parent_of` each have two implementations: `InMemoryCatalogue`, written out
by hand, and `esmporium.db.DatabaseCatalogue`, which answers from the dataset versions a
search saved and the parent links a parent walk recorded. An entry is one *version* of a
dataset: `find` chooses it once, with the requirement's `versions` filter, and a parent
is the version its link records. The two have to agree, and a
test holds them to it; the in-memory one is how each new piece of this design gets
written and is expected to stay. `linked` is still ahead of us, on both.

`parent_of` answers with a reason as well as a parent, because "nobody has read a parent
for this dataset yet" and "this dataset declares no parent" are different facts and only
the second is settled. Reporting the first as an absence would send a reader looking for
data which is very likely already published, so a lineage which stops there puts its
group in `couldnt_answer` as `NEEDS_FIND_PARENTS`, with the versions to hand
`esmporium.db.find_parents_by_id` in `SolveResult.find_parents_by_id_inputs`.

## Flow and storage

1. `to_search_plan(requirement)` returns one query per leaf: the leaf's own query with
   the requirement's `where` added, deduplicated so that two roles asking for the same
   dataset are searched for once. It lives in `esmporium.search`, beside the searching
   it plans, because reading a tree and firing searches at projects are two halves of
   one step. It will grow sibling queries, auxiliary queries and
   `ancestry_until` as the tree does, and merging leaves which differ only in variable.
2. `search(requirement)` fires those: each is split into one search per project it
   names, and every record that comes back is handed to the processor. Then parent links
   get added from file headers (PR6) and auxiliary files are added too (add PR number here).
3. `solve(requirement, catalogue)`.

**Searching saves everything it finds, not just what the requirement asked for**, and
that is deliberate. Working out what the records add up to is the solver's job, against
the stored data, which is what makes step 3 repeatable: search then solve with the same requirement
tomorrow and the difference between the two `SolveResult`s is what changed. A search
which filtered as it went would have thrown away the evidence needed to answer that.

```mermaid
flowchart LR
    REQ([Requirement]) --> SP["to_search_plan()"]
    SP --> Q["one query per leaf<br/>(+ siblings + auxiliary<br/>+ ancestry_until, later)"]
    Q --> SEARCH["search(requirement)<br/>one search per leaf per project"]
    SEARCH --> SAVE["save everything found<br/>(build_result_processor_factory)"]
    SAVE --> LINK["add parent links<br/>from file headers (PR6)"]
    LINK --> CAT[("Catalogue<br/>find · parent_of · linked")]
    REQ --> SOLVE["solve(requirement, catalogue)<br/><i>greedy, no backtracking</i>"]
    CAT --> SOLVE
    SOLVE --> RES["satisfied"]
    SOLVE --> UNS["unsatisfied"]
    SOLVE --> AMB["ambiguous"]
```

One thing to know before comparing two runs: **groups are discovered, so a group can
disappear rather than becoming unsatisfied.** If the only datasets a group was built
from stop being available, the group is not found at all the next time, and turns up in
none of the three outcomes. A group whose *other* leaf went away does become
`unsatisfied`, because the surviving leaf still discovers it. So the thing to diff day
to day is the set of resolved groups, not any one group's status.

### Which way the dependency runs

`search` imports `requirements`, never the other way round.

Step 2 above is the reason: `search` takes `Requirement` objects, so it has to import
them. That fixes the direction of the dependency for good, and makes the reverse an
error rather than a preference — `requirements` importing `search` is a circular
import, and both packages then fail to import at all with *"cannot import name ...
from partially initialized module"*.

**And the rule bites at import time, not just in principle.** It is worth writing the
chain out, because the import which breaks it does not look like it touches `search`
at all. `requirements` used to read `DATASET_FACET_COLUMNS` from `esmporium.db.schema`,
which looks harmless:

```text
requirements  ->  db  ->  search  ->  requirements
                                      ^ still half-way through its own __init__
```

`esmporium.db.__init__` imports `results_to_database`, which imports
`esmporium.search.result_normalisation`, which initialises the whole of
`esmporium.search`. So importing `esmporium.requirements` pulled in twenty search
modules, and `search` could not then import `Requirement` from a package which had not
finished loading. The fix was to move `DATASET_FACET_COLUMNS` out of `db` altogether,
into `esmporium.datasets`, which is the rule below applied to the letter.

`tests/unit/requirements/test_package.py` checks this two ways, and both are needed.
One walks each module's own AST, which says what *that module* imports and so cannot
see a transitive edge like the one above. The other imports the package in a subprocess
and looks at what landed in `sys.modules`, which can.

This is worth stating plainly because the pull to do it is real. `search` and
`requirements` ask overlapping questions, so they want the same vocabulary, and the
obvious move when you find something defined twice is to import it from wherever it
already lives. Do not.

**When both need the same thing, it goes somewhere neither of them owns**, and there
are two such places.

Something about *queries* goes in `esmporium.query`, which both already depend on, so
neither has to depend on the other. `ClashingFacetsError` is the worked example: a
query naming one facet twice is ambiguous whether you are about to send it to an API or
match it against stored datasets, so it was defined twice, once in each package. It now
lives in `esmporium.query` and both import it from there. It is still importable from
`esmporium.search` for anyone who was already doing that.

Something about *datasets* goes in `esmporium.datasets`, whose one rule is that it
imports nothing else from esmporium — so it can be read from anywhere and can never be
half of a cycle. `DATASET_FACET_COLUMNS` is the worked example: it describes a `db`
table, four packages need to agree on it, and `db` is the one place it cannot live.

What `requirements` may import from esmporium, then, is `esmporium.query`,
`esmporium.datasets`, and `esmporium.formatting` for the helpers which render error
messages — which is the whole surface every remaining piece of this design needs. There
used to be an `esmporium.db.schema` entry, for `DATASET_FACET_COLUMNS`. It did not
grow, it went away, for the reason above.

The database-backed catalogue sits on the other side of this line, in
`esmporium.db.database_catalogue`, rather than next to the protocol it implements.
Three reasons, and they all point the same way: a `select(Dataset)` inside
`requirements` would re-create the cycle; `esmporium.db` is meant to be the only layer which touches the
local databases directly; and `normalise_stored_document` lives in `esmporium.search`,
so filling `CatalogueEntry.extra` from stored raw documents is only reachable from the
`db` side. `db -> requirements -> query` has no cycle in it, so `db` may import
`requirements` freely.

`esmporium.formatting` is a safe third entry because it depends on nothing but the
standard library, so it cannot be half of a cycle. That is the test to apply to
anything else proposed for this list: not "is it useful here?" but "could importing it
ever point back this way?". If it is useful and importing it could point back this way, then maybe we have to move it.

"Requirement became satisfiable" is the difference between `solve` at t1 and at t2.
Storing requirements (their canonical JSON and hash) and solve snapshots only matters
for that comparison, and is the piece still missing: today the two solves have to be
run and compared in the same process, because nothing keeps the first one's answer.
`canonical_json` and `requirement_hash` are the primitives; the tables are ordinary
esmporium tables now that requirements live here.

## Queries and facets

`set_facets` flattens a query, including `other_terms`, because that is esmporium's
escape hatch for facets a query class does not name.
Naming the same facet twice raises `ClashingFacetsError`.

**A leaf's query may be written in any style** — `Query`, `QueryCMIP5`, `QueryCMIP6`,
`QueryCMIP7` — and is translated on the way in, then stored as a `QueryCanonical`.
Three things need that single stored form: a stored requirement has to reload into a
known class, one question has to hash the same whichever style it was written in, and
`to_search_plan` converts *from* canonical when it turns a requirement back into
searches. So what a leaf gives back is not the object that went in, which is worth
knowing before comparing the two with `==`.

Translation normalises the *style*; it does not move facets about. Each one keeps its
home, and there are three:

| Home | Holds | Example |
|---|---|---|
| a declared field | the facets esmporium models | `variable`, `experiment` |
| `query_specific_facets` | facets a query style names, with no canonical name | CMIP5's `product` |
| `other_terms` | facets esmporium does not model at all | `variable_long_name` |

This is why `other_terms` stays a genuine escape hatch: a facet written there stays
there, even one we do model. The consequence is that home is part of the question, so
moving a facet between homes changes the requirement's hash, whereas rewriting it in
another query style does not. In general, `other_terms` should be used only if absolutely needed because of quirks like this.

**Project-specific facets are supported, and esmporium decides how.**
Answering a query which names CMIP5's `product` is `Catalogue.find`'s business, and
nothing here needs to know how it is done. The requirement's side of it is only to
keep the facet where it was written, which `query_specific_facets` above is for. The one thing the solver needs is that
grouping, `prefer` and auxiliary matching compare *entries*, so a catalogue must put
any facet it wants used that way into each entry's `extra`. Requirements therefore
accept any facet name, and a facet no entry knows fails when solving, naming the
facet and the dataset.

## Findings worth remembering

These come from the CMIP6 CMOR tables and the CVs (read WCRP-universe, not CMIP7-CVs, for parents).

- **Fractions:** land carbon variables and nbp are `area: mean where land`, so they need sftlf. fgco2, hfds and siconc are `mean where sea`, with areacello, so they need sftof. fCLandToOcean uses areacellr.
- **Radiation:** there is no `rndt`, so radiation is rsdt, rlut and rsut. `rtmt` is top of *model*.
- **Parents:** (Important here to note that for CMIP5 and CMIP6 data we have to look at file headers for parent information - although CMIP7 parent information is part of global attributes. For much of CMIP5 and some of CMIP6 parent information cannot be trusted, making ths search plan/execution much more difficult.)
  - esm-bell-\* → esm-piControl.
  - esm-1pct-brch-\* → 1pctCO2 or esm-1pctCO2.
  - esm-flat10 → esm-piControl; esm-flat10-zec and -cdr → esm-flat10, at the end of year 100.
  - piClim-control and piClim-histall → piControl.
- **Case:** CMIP7 CV IDs are lower-case. Check whether ESGF facet values are too.
