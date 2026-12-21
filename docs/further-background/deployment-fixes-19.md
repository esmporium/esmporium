# Steps 19a to 19e: fixes found while deploying the daily search

Five small fixes to traps found while building the daily search, email and download
deployment (`esmporium-scm-calibration-data`). Each step is one PR, stacked on the one
before:

| Step | What it fixes | In one line |
|---|---|---|
| [19a](#19a-no-request-while-a-transaction-is-open) | a SQLite deadlock | No search request is made while the session holds a transaction |
| [19b](#19b-find_parents_by_id-carries-on-past-an-unreadable-header) | an all-or-nothing walk | `find_parents_by_id` returns the versions no facts could be obtained for |
| [19c](#19c-the-aux-search-saves-files) | aux that never downloads | `find_aux_by_id`'s default search saves the aux datasets' files |
| [19d](#19d-samemodelgrid-ranks-by-default) | aux that never links | `SameModelGrid()` ranks closest run, then fx, then newest version |
| [19e](#19e-the-health-selector-skips-dead-indexes) | minutes lost per search | The health selector skips an index which failed every call in the last day |

What was looked at and left out is at the [bottom](#left-out).

## 19a: no request while a transaction is open

**The problem.** `configure_sqlite_for_concurrency` makes every transaction start
with `BEGIN IMMEDIATE`, which takes SQLite's one write lock at the start of the
transaction, *even for a read*. `record_search_api_calls` writes each call through a
session of its own. So when a request is made while the caller's session has a
transaction open, the observer waits for a lock its own caller holds, and the caller
waits for the observer. Five minutes later (the busy timeout) it fails with
`database is locked`.

```text
   caller's session                      observer's own session
   ────────────────                      ──────────────────────
   BEGIN IMMEDIATE  (holds the lock)
   read / write ...
   fire request ──── call ─────────────► BEGIN IMMEDIATE
        │                                  waits for the lock ...
        │  waits for the observer          ... which the caller holds
        ▼                                  (5 minutes, then "database is locked")
```

There were three places it happened:

| Where | When the transaction was opened |
|---|---|
| `build_result_processor_with_file_access` | the page's datasets are written, then its `type=File` requests are made, before the commit |
| `find_aux_by_id` | the data versions are read, then the aux search is made |
| `find_parents_by_id` | the frontier is read, then `check_until_exists` or a parent search is made |

**The fix.** No request is made while the session holds a transaction:

- The file-access processor holds the file requests' calls in a list, commits the
  page, *then* hands them to the observer. A page whose file requests fail is rolled
  back, datasets and all, so a page is still saved with its files or not at all.
- `find_aux_by_id` commits before each group's search. It used to say "does not
  commit". The real searcher committed every page anyway, so callers lose nothing.
- `find_parents_by_id` commits before `check_until_exists` and before each parent
  search. It already committed after every hop.

**Tests.** `tests/unit/db/test_sqlite_locking.py` uses a real database file (an
in-memory one shares one connection, so it never waits), the real observer and a
200 ms busy timeout. All three tests fail with `database is locked` without the fix.

**Not covered:** `record_header_read_calls` (the *header-read* observer) also writes
through its own session. If it were passed to `build_header_facts_provider`, header
reads made inside the walk's transaction would wait in the same way. Nothing passes it
there today.

## 19b: `find_parents_by_id` carries on past an unreadable header

**The problem.** For CMIP5 and CMIP6, a dataset's parent comes from a file header,
read by the facts provider. If no data node served a header for even one version, the
whole walk raised `NoParentFactsProviderError`, and nothing else in the call was
linked.

**The fix.** There are two cases, and they are now handled differently:

```text
  no facts provider given, facts missing   → NoParentFactsProviderError (unchanged)
                                              a setup mistake: say so loudly
  provider given, but it could not read    → carry on; the version is listed in
                                              ParentWalkResult.without_facts
```

A version without facts is not climbed from. Everything else is walked and linked. A
solve already reports such a version as `NEEDS_FIND_PARENTS` (in `couldnt_answer`),
so nothing in the solve changes.

`NoParentFactsProviderError` lost its `provider_was_given` attribute, because it is
now raised only when no provider was given.

## 19c: the aux search saves files

**The problem.** `find_aux_by_id`'s default search used `build_result_processor`,
which saves datasets but not their files. A linked `areacella` or `sftlf` version
then planned zero files in `plan_downloads_by_id`, without saying so.

**The fix.** The default search uses `build_result_processor_with_file_access`. The
parent walk's header path already does the same
(`build_parent_searcher_with_file_access`). The live test
(`test_find_aux_live.py`) now checks that the linked aux version has files.

## 19d: `SameModelGrid()` ranks by default

**The problem.** `SameModelGrid()` accepts any aux of the data's model and grid. Aux is
often published per experiment (ACCESS-CM2 publishes `areacella` for 84), so many
candidates are accepted, and with no ranking every one of those is `AMBIGUOUS`. A
required aux then makes the group unsatisfied, and an optional one is just missing.

**The fix.** The default `rank` is `(*CLOSEST_FIRST, *FIXED_FIRST, *NEWEST_VERSION)`,
the ranking the live test and the demo script already passed:

```text
  accepted candidates
        │  CLOSEST_FIRST   same experiment+variant > same experiment > same variant > same physics
        ▼
        │  FIXED_FIRST     fx before time-varying aux
        ▼
        │  NEWEST_VERSION  each aux dataset's newest version
        ▼
  one left → linked          still tied → AMBIGUOUS, with the ties listed
```

Pass `SameModelGrid(rank=())` to rank nothing. `SameRun()` still ranks nothing by
default: within one run, two candidates are rare enough to be worth seeing.

## 19e: the health selector skips dead indexes

**The problem.** `build_health_selector` orders indexes by median response time but
still tries every one. An index that never answers (on 2026-12-21
`esgf.ceda.ac.uk/esg-search` answered 404 and `esgf-data.dkrz.de` timed out) costs
its timeouts on every search, minutes each.

**The fix.** A host that has failed at least 3 calls and succeeded on none **in the
last day** is skipped:

```python
build_health_selector(engine)                                  # skips, 3 failures in 1 day
build_health_selector(engine, skip_after_failures=5,
                      skip_within=datetime.timedelta(hours=6))
build_health_selector(engine, skip_after_failures=None)        # skips nothing
```

- **Only recent calls count.** Records are never deleted, so without a window an
  index that was down last month would be skipped for good.
- **One success keeps a host in.** The rule is for hosts that never answer, not for
  slow or flaky ones, which ranking already puts last.
- **If every host in a project's pool would be skipped, all are offered.** Searching
  something is better than searching nothing.
- A skipped host is not offered again through the fallback selector either.

`aggregate_host_health` takes `since=`, and `get_failing_hosts` is the rule on its
own.

## Left out

| Item | Why |
|---|---|
| A larger `HEADER_READ_BUDGET` | Not reproduced. On 2026-12-21 the files named as evidence (CMIP6 ACCESS-CM2 `tas` `Amon` r1i1p1f1, `1pctCO2` 134 MB and `piControl` 449 MB, from NCI and CEDA) took **1 request** for a header and **7 and 11** for a header plus time bounds, within the budgets of 8 and 32. Left until the read that ran out is identified. |
| Download retry policy (GIVEN_UP re-queued, no backoff, no escalation) | Being worked out in the deployment first, then moved here. |
| `search_and_track` recording file access | Not needed by the daily search. |
| Solve snapshots and the solve → look up → solve loop | Built in the deployment first, then moved here once their shape has settled. |
