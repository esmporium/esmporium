# Ground truth for steps 15b to 18

Kept from the plan for steps 15b to 18 as the record behind its decisions; the measurements are dated and will drift.

What live ESGF looked like when this plan was written, and how it was measured, so
any number in the other docs can be re-checked.

Measured 2026-12-17 unless a row says otherwise. These are measurements, not rules:
archives change, and nothing in the code should depend on a number here.

## Method

- **CMIP5 and CMIP6**: ESGF1 Solr at `esg-dn1.nsc.liu.se` (the index with the most
  unique CMIP6 datasets when we ranked them), `type=Dataset`, `distrib=true`,
  `latest=true`, `format=application%2Fsolr%2Bjson` (the `+` must be percent-encoded,
  or every node answers 501). Paged at 10,000.
- **CMIP7**: ESGF-NG STAC at `search.east.esgf.io`, `POST /search` with
  `collections=["CMIP7"]` and a CQL2 filter on `cmip7:variable_id`.
- **Replicas**: `distrib=true` returns one document per data node, so every count is
  of unique `instance_id` (versioned) or `master_id` (unversioned), never of raw
  documents. Retracted documents are dropped unless a row says otherwise.
- **Times** for `Spans` come from the search record's `datetime_start` and
  `datetime_stop`, which is cheap and good enough for a histogram, and exactly what
  `Spans` itself will **not** trust (it cannot see a gap, and its stop is sometimes 1
  January of the year after).
- The scripts were one-off probes in a scratch directory, not part of the repo. Each
  table says which query it came from, so it can be re-run.

## Spans

CMIP6, `table_id=Amon`, latest, not retracted.

| Experiment, variable | Datasets | With times on the record | Length in years (count) |
|---|---|---|---|
| piClim-control, `rlut` | 39 | 35 | 30 (22), 31 (10), 41 (1), 45 (1), 50 (1) |
| piClim-histall, `rlut` | 29 | 19 | 165 (4), 250 (3), 251 (12) |
| piControl, `tas` | 107 | 85 | 26 to 2000; 32 under 500, 6 under 150 |

- No piClim-control is shorter than 30 years. A "31" is a record whose stop is 1
  January of the year after the last month (e.g. ACCESS-CM2 0960-01 to 0989-12 is 30).
- piClim-control labels its years in at least four ways: 0001 (CESM2, GFDL), 0121
  (ACCESS-ESM1-5), 0960 (ACCESS-CM2), 1850 (CNRM). So a fixed calendar window
  (`Spans(within=...)`) means nothing on a control; it is for experiments whose years
  are real dates.
- Shortest piControls: E3SM-1-1-ECA 26 years (2075 to 2100, alongside a separate
  125-year dataset), E3SM-1-1 65, AWI-ESM-1-1-LR 100, GISS-E2-1-G 100.

From step 15 (2026-12-16, CMIP6 Amon `rlut`): timeslice piClim pairs, 185 of 215
identical ranges, 21 overlapping, 0 disjoint; transient pairs, 0 of 76 identical.
GFDL-CM4's piClim-control is published as `frequency=monC`, a climatology.

## Versions

### How many versions a dataset has

CMIP6 `tas` `Amon`, experiments historical, piControl, abrupt-4xCO2, ssp585, all
versions (no `latest=` filter), retracted included:

| Versions per dataset | Datasets | Share |
|---|---|---|
| 1 | 1,482 | 89% |
| 2 | 154 | 9% |
| 3 | 25 | 1.5% |
| 4 | 6 | 0.4% |
| total | 1,667 | |

So asking a search for one version rather than all of them would shrink the response
by about 12%.

### Index nodes disagree about retraction

Of the same 1,667 datasets, **146** have a `(version, latest, retracted)` triple which
differs between nodes. Example, one dataset:

```text
  20190629  latest=False  retracted=True
  20190928  latest=False  retracted=False     ← the same version,
  20190928  latest=False  retracted=True      ← two answers
  20200203  latest=False  retracted=True
  20200310  latest=True   retracted=False
```

`results_to_database` overwrites `DatasetVersion.retracted` and `is_latest` with each
document saved, so the stored flag is whichever node was saved last. Which node is
right cannot be known; the plan is to make retraction sticky and report
disagreement, nothing more (see V7).

### CMIP5 version strings

CMIP5 `tas` `Amon`, historical and rcp85: 347 datasets, of which **35** carry a
date version on one node and a short one on another, e.g.
`cmip5.output1.CSIRO-BOM.ACCESS1-0.historical.mon.atmos.Amon.r1i1p1`: `1` on CEDA,
`20120115` and `20120727` on NCI, `20120329` on LLNL. Short strings seen: `1` (64),
`2` (5), `4` (2). Sorted as text, `"4"` comes after `"20120727"`.

Every CMIP6 and CMIP7 version string seen was 8 digits.

### From the PLAN (2026-12-15)

ACCESS-ESM1-5 piControl r1i1p1f1 Amon tas gn, versions v20191112, v20191214,
v20210316: Solr returns all three, filters with `version=20191112` (and finds
nothing for `version=v20191112`), and serves the old versions' files. The ORNL bridge
holds two of the three. STAC CMIP6 has one non-latest record in all of CMIP6 (and it
is retracted); STAC CMIP7 has 1,310 non-latest records, only one not retracted.

## Aux

### Who publishes what

CMIP6, latest, not retracted, unique datasets per fixed-field variable and table:

| Variable | Table | Datasets | Models |
|---|---|---|---|
| `areacella` | fx | 18,485 | 72 |
| `sftlf` | fx | 16,526 | 75 |
| `areacello` | Ofx | 16,799 | 78 |
| `sftof` | Ofx | 11,550 | 48 |
| `areacellr` | fx | 1,772 | |
| `volcello` | Ofx / Omon | 8,303 / 935 | |

Models whose `areacella` exists in only **one** experiment (20 of 72) include
UKESM1-0-LL (piControl), GISS-E2-1-G and GISS-E2-1-H (piControl), FGOALS-g3
(historical), BCC-ESM1 and CAMS-CSM1-0 (1pctCO2). For `sftlf` the list adds NESM3
(lig127k only) and FGOALS-f3-L (historical).

### The ladder, measured

For every CMIP6 dataset of the variable and table on the left, in the experiments
historical, piControl, 1pctCO2, abrupt-4xCO2, ssp585, ssp245, piClim-control,
piClim-4xCO2, piClim-histall, esm-piControl, esm-hist, 1pctCO2-bgc and
esm-1pct-brch-1000PgC, the first level at which an aux dataset of the same model
exists:

- **L1** same grid, experiment and variant
- **L2** same grid and experiment, any variant
- **L3** same grid and variant, any experiment
- **L4** same grid and physics index, any experiment and variant
- **L5** same grid, any physics index
- **L6** another grid (unusable)

| Data | Aux | n | L1 | L2 | L3 | L4 | L5 | L6 | none |
|---|---|---|---|---|---|---|---|---|---|
| tas Amon | areacella | 2,768 | 50.9 | 15.5 | 5.5 | 16.5 | 0.2 | 0.0 | 11.4 |
| tas Amon | sftlf | 2,768 | 49.4 | 16.3 | 5.9 | 16.6 | 0.2 | 0.0 | 11.7 |
| nbp Lmon | sftlf | 1,531 | 59.1 | 8.3 | 4.8 | 14.4 | 0.1 | 0.0 | 13.3 |
| nbp Lmon | areacella | 1,531 | 61.3 | 8.3 | 4.4 | 14.3 | 0.1 | 0.0 | 11.6 |
| fgco2 Omon | areacello | 1,402 | 66.5 | 7.1 | 4.1 | 5.7 | 0.0 | 7.2 | 9.3 |
| fgco2 Omon | sftof | 1,402 | 52.3 | 8.3 | 3.4 | 5.3 | 0.0 | 10.6 | 20.3 |
| hfds Omon | areacello | 2,230 | 57.6 | 7.0 | 4.1 | 16.9 | 0.0 | 4.6 | 9.7 |
| hfds Omon | sftof | 2,230 | 41.5 | 7.1 | 2.7 | 15.7 | 0.0 | 6.6 | 26.4 |
| siconc SImon | areacello | 2,353 | 60.7 | 13.0 | 4.4 | 10.6 | 0.3 | 3.4 | 7.6 |
| rlut Amon | areacella | 2,696 | 50.5 | 15.4 | 5.6 | 16.6 | 0.2 | 0.0 | 11.7 |

(Percent of n. L2 here does not require the same physics index; the proposed ladder
does, which moves a few datasets from L2 to L4.)

### Ties at the winning level

For `tas` → `sftlf`, where the winning level had more than one candidate:

| Level | Datasets with a tie | What the candidates differ in |
|---|---|---|
| L1 | 58 | only version: one dataset with two versions both flagged latest (NorCPM1) |
| L2 | 344 | variant |
| L3 | 87 | experiment |
| L4 | 154 | experiment (147), experiment and variant (7) |
| L5 | 6 | variant |

### Institution

Data and every aux candidate at the winning level under different institutions:
E3SM-1-0 (data `UCSB`, aux `E3SM-Project`), 20 datasets per variable;
UKESM1-0-LL (data `NIMS-KMA`, aux `MOHC`), 1 to 4 per variable.

### Paleo

`sftlf` is published in midHolocene (17 datasets), lig127k (10), lgm (5),
midPliocene-eoi400 (4) and past1000 (2). For 12 of the measured `tas` datasets
(all NESM3), the only `sftlf` at the winning level is lig127k.

### CMIP5

1,990 fixed-field datasets (`areacella`, `sftlf`, `areacello`, `sftof`), all
`time_frequency=fx`. Ensemble `r0i0p0` for 1,954; `r0i0p1` to `r0i0p6` for 24
(physics indices kept); `r1i1p1` for 4. One per experiment: historical (106),
piControl (99), rcp45 (85), rcp85 (81), 1pctCO2 (65), ... A dataset bundles several
fixed fields, e.g. `areacella`, `orog`, `sftlf` together (`atmos`), and `areacello`,
`basin`, `deptho`, `sftof`, `volcello` together (`ocean`). Version `1` on 119 of them.

### CMIP7

3,064 STAC items for `areacella` (790), `sftlf` (787), `sftof` (732) and `areacello`
(732 at `fx`, **23 at `mon`**). Aux is published per experiment and variant, as in
CMIP6. Models carry several grid labels (IPSL-CM7A `g243` and `g245` for the
atmosphere, `g112` for the ocean; ICON-XPP-1-1 `g142` and `g150`), so grid must
always match. Fixed fields carry `cmip7:frequency=fx`, a branding like
`ti-u-hxy-u`, and `cmip7:area_label`, which for data variables says `lnd` or `sea`
where the variable is a mean over land or sea.

### File headers

| File | `cell_measures` | `external_variables` |
|---|---|---|
| CMIP5 CCSM4 rcp45 tas | `area: areacella` | (none) |
| CMIP6 MIROC6 ssp245 tas | `area: areacella` | `areacella` |
| CMIP7 CanESM5-1 piControl tas | `area: areacella` | `areacella` |

The variable is named; the dataset never is. Read from local copies with
`ncdump -h`.

## Branch point vs first time bound

For [C2](spans-from-branch-point.md#decisions). Measured 2026-12-17.

**Method.** ESGF Solr (`esg-dn1.nsc.liu.se`, distributed), `type=File`, CMIP6, Amon
`tas`, `experiment_id` abrupt-4xCO2 and 1pctCO2, `latest=true`, `retracted=false`.
Per model and experiment: the lowest member (r1i1p1f1 where published), its earliest
file by name, every replica tried over HTTPS. Read with
`esmporium.headers.read_file_header(..., time_bounds=True)` through `RangeSource`:
global `branch_time_in_child`, `branch_time_in_parent`, `parent_time_units`, the time
variable's `units` and `calendar`, and the first time bound. Compared
`first_bound - branch_time_in_child` in days (all 122 files were `days since ...`).

**Result.** 135 model/experiment pairs; 122 read; 13 failed on data nodes (LLNL
timing out, DIAS 404s, `esg.lasg.ac.cn` not resolving).

| Difference (first bound - `branch_time_in_child`) | Runs | Models |
|---|---|---|
| 0, exactly | 111 | |
| +1 day | 2 | KIOST-ESM (bounds `[1, 32]` days since 1850-01-01) |
| +182,500 days | 1 | CESM2 abrupt-4xCO2 (`btic` = -182500; CESM2 1pctCO2 is exact) |
| +22,995 days | 2 | CMCC-CM2-HR4 (`btic` = 0 and `btip` = 0; files 191301-206312) |
| +672,580.5 days | 2 | FGOALS-f3-L (`btic` = 2310; files from 185001) |
| -1,532,999.5 days | 2 | MCM-UA-1-0 (`btic` = 1533000, `btip` = 0) |
| -91,251 days | 2 | NorCPM1 (`btic` = 91251, `btip` = 0) |

No run had data genuinely starting after its branch: every large difference is a run
whose files cover its full standard length from the first file.
