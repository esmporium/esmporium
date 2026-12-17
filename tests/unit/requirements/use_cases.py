"""
The real analyses the requirement tree can express, as requirements

One place rather than one per test, because `test_use_cases.py` is parametrised over
`USE_CASES` and so checks every entry here without anyone writing a test for it.

They are kept together, and keyed by their number in the requirements plan, because
what makes a use case worth having is that somebody wants the answer: each is an
analysis we mean to run, written out in full, which is a much harder test of the tree
than any example invented to exercise one feature.
"""

from __future__ import annotations

from esmporium.datasets import TimeDelta, TimeStep
from esmporium.query import Query
from esmporium.requirements import (
    Ancestors,
    Aux,
    Covers,
    Leaf,
    Node,
    Requirement,
    SameTimeRange,
    Scope,
    Sibling,
    Spans,
    SpansFromBranchPoint,
    all_of,
    any_of,
    leaf,
    optional,
    requirement,
    scope,
)

NO_PAD = (TimeDelta(0, TimeStep.YEARS), TimeDelta(0, TimeStep.YEARS))
"""No padding either side, i.e. the covered span and not one step more"""

TWENTY_YEARS_EITHER_SIDE = (
    TimeDelta(20, TimeStep.YEARS),
    TimeDelta(20, TimeStep.YEARS),
)
"""
Twenty years before the branch point and after the end of the covered run

What an anomaly wants either side of the window it uses, so that the baseline is not
being read off the very edge of the control.
"""

# -------------------------------------------------------------- shared vocabulary

CONTROL = ("piControl", "esm-piControl")
"""
The pre-industrial controls, as an alias: both spellings mean "the unforced run"

Which of the two a model published depends on whether the run is concentration- or
emissions-driven, and an analysis which wants the control wants whichever there is.
"""

SCENARIOS = ("ssp126", "ssp245", "ssp370", "ssp585")
"""The core scenarios, which an analysis repeats over rather than needs together"""

ZEC_1PCT_BRANCH = (
    "esm-1pct-brch-750PgC",
    "esm-1pct-brch-1000PgC",
    "esm-1pct-brch-2000PgC",
)
"""The zero-emissions branches from 1pctCO2, one per cumulative emission"""

ZEC_BELL = ("esm-bell-750PgC", "esm-bell-1000PgC", "esm-bell-2000PgC")
"""The bell-shaped emissions pathways, one per cumulative emission"""

ONE_PCT_FAMILY = (
    "1pctCO2-bgc",
    "1pctCO2-rad",
    "1pctCO2Ndep",
    "1pctCO2Ndep-bgc",
    "1pctCO2-cdr",
    "esm-1pctCO2",
)
"""The variants of 1pctCO2: carbon-cycle feedbacks switched off, nitrogen, removal"""

FLAT10 = ("esm-flat10", "esm-flat10-zec", "esm-flat10-cdr")
"""The flat10 experiments: constant emissions, then zero, then removal"""

ABRUPT = ("abrupt-4xCO2", "abrupt4xCO2", "abrupt-2xCO2", "abrupt-0p5xCO2")
"""The abrupt CO2 experiments, both spellings of abrupt-4xCO2 included"""

PICLIM_TRANSIENT = ("piClim-histall", "piClim-histaer")
"""
The transient fixed-SST experiments, run over the historical period and beyond

Compared with the mean of piClim-control, which is about 30 years against their 165 or
more, so their ranges never match and nothing checks that they do.
"""

PICLIM_TIMESLICE = (
    "piClim-4xCO2",
    "piClim-aer",
    "piClim-anthro",
    "piClim-CH4",
    "piClim-N2O",
    "piClim-NOx",
    "piClim-ODS",
    "piClim-SO2",
)
"""
The timeslice fixed-SST experiments, each about 30 years with one forcing changed

Compared with piClim-control over the same years. Measured on live CMIP6 data on
2026-12-16, 185 of 215 such pairs span exactly the same years, the rest overlap, and
none are disjoint.
"""

RADIATION = ("rsdt", "rlut", "rsut")
"""The top-of-atmosphere radiation terms an ERF is the change in"""

PATTERN_SCALING_FIELDS = (
    "tas",
    "tasmax",
    "tasmin",
    "huss",
    "pr",
    "sfcWind",
    "ps",
    "rsds",
    "rlds",
)
"""The fields pattern scaling can be done on, any one of which will do"""

TO_CONTROL = Ancestors(until=Query(experiment=CONTROL), role="control")
"""
Trace a dataset back to the control its simulation branched from

Shared because it is the same relation in every analysis which needs an unforced
baseline, and because the role it files the control under -- `control` -- is the name
checks will refer to.
"""

CONTROL_COVERS = Covers(
    role="control",
    target="self",
    mode="containment",
    pad=NO_PAD,
    ideal_pad=TWENTY_YEARS_EITHER_SIDE,
)
"""
The control has to cover the dataset, and ideally 20 years either side of it

What an anomaly from the control needs. `mode="containment"` because the window the
anomaly uses is the whole of the forced run rather than a fixed number of years of it,
which is the thing a number cannot say.
"""

CONTROL_IDEALLY_COVERS = Covers(
    role="control",
    target="self",
    mode="containment",
    pad=None,
    ideal_pad=NO_PAD,
)
"""
The control should cover the dataset, but there are workarounds if it does not

`pad=None` is how "nothing is required" is said: only `ideal_pad` is judged, so a
control which falls short is
[Degraded][esmporium.requirements.Degraded] rather than a failure.
"""

SIBLING_CONTROL = Sibling(query=Query(experiment="piClim-control"), role="control")
"""
The fixed-SST control a piClim experiment is compared with

A sibling rather than an ancestor: a piClim experiment and piClim-control are both
children of piControl, so walking back from one never reaches the other.
"""

MONTHLY = Query(reporting_interval="mon")
"""Monthly data, which is what most of the analyses below use"""

FAN_OUT_OVER_EXPERIMENT = ("model", "variant_label", "experiment")
"""Grouping for an analysis which is repeated for each experiment"""


def one_variable(variable: str) -> Leaf:
    """
    Get a leaf for one variable, in the role named after it

    For the analyses which need many variables together, where the variable's own name
    is the clearest name for its role.
    """
    return leaf(Query(variable=variable), variable)


def atmos(variable: str) -> Leaf:
    """
    Get an atmosphere variable, its cell areas wanted but not required

    A global mean falls back to cos(latitude) weights without `areacella`.
    """
    return one_variable(variable).with_aux(Aux(variable="areacella", required=False))


def land(variable: str) -> Leaf:
    """
    Get a land variable (`area: mean where land`): its land fraction is required

    The flux is per square metre of land, so a total needs `sftlf`.
    """
    return one_variable(variable).with_aux(
        Aux(variable="sftlf", required=True),
        Aux(variable="areacella", required=False),
    )


def ocean(variable: str) -> Leaf:
    """
    Get an ocean variable (`area: mean where sea`), with its cell areas and sea fraction

    Neither required, until the OMIP papers are checked: `sftof` is published by far
    fewer models than `areacello` (48 against 78).
    """
    return one_variable(variable).with_aux(
        Aux(variable="sftof", required=False),
        Aux(variable="areacello", required=False),
    )


# -------------------------------------------------------------------- the use cases

TCR = requirement(
    name="tcr",
    tree=(
        leaf(Query(variable="tas"), "tas")
        .where(Query(experiment="1pctCO2"))
        .with_lineage(TO_CONTROL)
        .with_constraints(
            CONTROL_COVERS,
            SpansFromBranchPoint(role="self", at_least=TimeDelta(80, TimeStep.YEARS)),
        )
    ),
    where=MONTHLY,
    group_by=("model", "variant_label"),
)
"""
Transient climate response: warming in 1pctCO2, relative to the control

The first use case with a constraint:
the warming is an anomaly from the control,
so the control has to cover the years of 1pctCO2 which are used.
TCR is the mean of years 61 to 80, so the run has to hold its first 80 years from
where it branched.
"""

TCRE_FLAT10 = requirement(
    name="tcre-flat10",
    tree=(
        leaf(Query(variable="tas"), "tas")
        .where(Query(experiment="esm-flat10"))
        .with_lineage(TO_CONTROL)
        .with_constraints(CONTROL_COVERS)
    ),
    where=MONTHLY,
    group_by=("model", "variant_label"),
)
"""
Transient climate response to cumulative emissions, from esm-flat10

The emissions are prescribed, so warming is all that is needed.
"""

TCRE_1PCT = requirement(
    name="tcre-1pct",
    tree=(
        all_of(atmos("tas"), ocean("fgco2"), land("nbp"))
        .where(Query(experiment="1pctCO2"))
        .with_lineage(TO_CONTROL)
        .with_constraints(CONTROL_COVERS)
    ),
    where=MONTHLY,
    group_by=("model", "variant_label"),
)
"""
Transient climate response to cumulative emissions, from 1pctCO2

Concentrations are prescribed, so the emissions are inferred from the carbon fluxes,
which are needed together with warming.
One `.with_constraints()` above the `all_of` reaches every leaf,
so each of the three is checked against its own control.
"""

ZEC_FLAT10 = requirement(
    name="zec-flat10",
    tree=(
        leaf(Query(variable="tas"), "tas")
        .where(Query(experiment="esm-flat10-zec"))
        .with_lineage(TO_CONTROL)
        .with_constraints(CONTROL_COVERS)
    ),
    where=MONTHLY,
    group_by=("model", "variant_label"),
)
"""
Zero emissions commitment, from esm-flat10-zec

esm-flat10-zec branches from esm-flat10, not from the control,
so the lineage passes through esm-flat10 on its way back,
and the control has to cover both.
"""

TAS_SCENARIO_ANOMALIES = requirement(
    name="tas-scenario-anomalies",
    tree=(
        leaf(Query(variable="tas"), "tas")
        .where(Query(experiment=SCENARIOS))
        .with_lineage(TO_CONTROL)
        .with_constraints(CONTROL_IDEALLY_COVERS)
    ),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
Warming in each scenario, relative to the control

The scenarios branch from historical,
so the control would ideally cover both,
but an analysis can work around it if it does not,
hence only ideally.
"""


PATTERN_EFFECT = requirement(
    name="pattern-effect",
    tree=leaf(
        Query(variable="tas", experiment="historical", reporting_interval="mon"),
        "tas",
    ),
    group_by=("model", "variant_label"),
)
"""
The simplest use case there is: one dataset, in one role

Historical near-surface air temperature, one model and variant at a time. There
is nothing optional about it, nothing to choose between, and no second dataset
for it to relate to.
"""

PATTERN_SCALING = requirement(
    name="pattern-scaling",
    tree=(
        leaf(Query(variable=PATTERN_SCALING_FIELDS), "field")
        .where(Query(experiment=SCENARIOS))
        .with_lineage(TO_CONTROL)
    ),
    where=Query(reporting_interval="mon"),
    group_by=("model", "variant_label", "experiment", "variable"),
)
"""
Scale a field against global mean temperature, relative to the control

The use case which shows that a role is not a variable. Nine fields, and the analysis
wants one at a time rather than all nine together, so they are **one leaf** whose query
is an "or" and whose role says what the dataset is *for*. `variable` is in `group_by`,
which is what turns the nine into nine groups.

The lineage is the other half of it: each field is an anomaly *from* something, so every
chosen dataset is traced back to its own control, filling `control.field` beside
`field`.
"""

ETCCDI = requirement(
    name="etccdi",
    tree=(
        all_of(
            leaf(Query(variable="tasmax"), "tasmax"),
            leaf(Query(variable="tasmin"), "tasmin"),
            leaf(Query(variable="pr"), "pr"),
        )
        .where(Query(experiment=SCENARIOS))
        .with_lineage(TO_CONTROL)
    ),
    where=Query(reporting_interval="day"),
    group_by=("model", "variant_label", "experiment"),
)
"""
The ETCCDI climate extremes indices, each against its own control

Three variables the analysis needs *together*, so three leaves, and the counterpart to
`PATTERN_SCALING` on exactly that point.

What it adds is that one `.with_lineage()` above an `all_of` reaches every leaf below
it: each of the three is traced back to its own control, giving `control.tasmax`,
`control.tasmin` and `control.pr`, rather than the three sharing one.
"""


def zec_with_optional_carbon(experiments: str | tuple[str, ...]) -> Node:
    """
    Get warming, and the carbon fluxes if they are there, each back to its control

    The fluxes are optional *together*: an emissions budget needs both the ocean and
    the land flux, so one without the other is no use. Each dataset's control has to
    cover it, and fluxes whose control does not are left out rather than failing the
    group.
    """
    return (
        all_of(atmos("tas"), optional(all_of(ocean("fgco2"), land("nbp"))))
        .where(Query(experiment=experiments))
        .with_lineage(TO_CONTROL)
        .with_constraints(CONTROL_COVERS)
    )


ZEC_1PCT = requirement(
    name="zec-1pct",
    tree=zec_with_optional_carbon(ZEC_1PCT_BRANCH),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
Zero emissions commitment, from each zero-emissions branch of 1pctCO2

The branches come off 1pctCO2, so the lineage passes through it on its way back to
the control.
"""

ZEC_BELL_REQ = requirement(
    name="zec-bell",
    tree=zec_with_optional_carbon(ZEC_BELL),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""Zero emissions commitment, from each of the bell-shaped emissions pathways"""

FLAT10_CDR = requirement(
    name="flat10-cdr",
    tree=zec_with_optional_carbon("esm-flat10-cdr"),
    where=MONTHLY,
    group_by=("model", "variant_label"),
)
"""The response to carbon dioxide removal, from esm-flat10-cdr"""


def erf(experiments: tuple[str, ...]) -> Node:
    """
    Get what an ERF needs: the radiation terms in each experiment and in its control
    """
    return (
        all_of(*(one_variable(variable) for variable in RADIATION))
        .where(Query(experiment=experiments))
        .with_lineage(SIBLING_CONTROL)
    )


ERF_TRANSIENT = requirement(
    name="erf-transient",
    tree=erf(PICLIM_TRANSIENT).with_constraints(
        Spans(role="control", at_least=TimeDelta(30, TimeStep.YEARS))
    ),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
Effective radiative forcing over time, from the transient fixed-SST experiments

Each year of the run against the mean of piClim-control. The two never span the same
years (the run is the whole historical period), so the only check on time is that the
control is long enough to average: at least 30 years.
"""

ERF_TIMESLICE = requirement(
    name="erf-timeslice",
    tree=erf(PICLIM_TIMESLICE).with_constraints(
        SameTimeRange(roles=("self", "control"))
    ),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
Effective radiative forcing of one forcing agent, from the timeslice experiments

The run and its control are compared year for year, so each variable has to span the
same years as its own control. On the leaves rather than the requirement, so the
failure is local to the variable it is about.
"""

GCMAGICC_VARIABLES = all_of(
    one_variable("hurs"),
    one_variable("huss"),
    one_variable("pr"),
    one_variable("psl"),
    one_variable("rsds"),
    any_of(
        all_of(one_variable("rlut"), one_variable("rsdt"), one_variable("rsut")),
        one_variable("rtmt"),
    ),
    any_of(
        one_variable("sfcWind"),
        all_of(one_variable("uas"), one_variable("vas")),
    ),
    one_variable("tas"),
    one_variable("tasmax"),
    one_variable("tasmin"),
    one_variable("ts"),
    optional(one_variable("clt")),
    optional(one_variable("evspsbl")),
    optional(one_variable("mrso")),
)
"""
What GCMAGICC is calibrated on

Two of the needs have alternatives: top-of-atmosphere radiation from its three
components or from the net, and wind speed directly or from its two components.
"""

GCMAGICC_EXPERIMENTS = (
    "historical",
    "esm-hist",
    *SCENARIOS,
    *ABRUPT,
    "1pctCO2",
    "piControl",
)
"""The experiments GCMAGICC is calibrated against, each one on its own"""

GCMAGICC = requirement(
    name="gcmagicc",
    tree=any_of(
        GCMAGICC_VARIABLES.where(Query(reporting_interval="day")),
        GCMAGICC_VARIABLES.where(Query(reporting_interval="mon")),
    ).where(Query(experiment=GCMAGICC_EXPERIMENTS)),
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
Calibrating the GCMAGICC emulator, on daily data if there is any and monthly otherwise

The `any_of` is at the top rather than around each variable, so that every variable
comes at the same frequency: a group gets all of them daily, or all of them monthly.
Which one is decided group by group, so one model can be calibrated on daily data and
the next on monthly.
"""

AMOC = requirement(
    name="amoc",
    tree=(
        any_of(
            leaf(Query(variable="msftmz"), "amoc"),
            leaf(Query(variable="msftyz"), "amoc"),
        )
        .where(Query(experiment=SCENARIOS))
        .with_lineage(TO_CONTROL)
    ),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
The Atlantic meridional overturning circulation in each scenario, against the control

Models publish the overturning stream function as `msftmz` or `msftyz`. Either will
do, so both alternatives fill the one role `amoc`, with `msftmz` preferred. An `any_of`
rather than both variables in one leaf, so that a dataset whose control cannot be
found is passed over for the other.
"""

GREGORY_VARIABLES = ("tas", "rsdt", "rlut", "rsut")
"""Warming and the three top-of-atmosphere radiation terms a Gregory regression uses"""


def abrupt(name: str, experiments: str | tuple[str, ...]) -> Scope:
    """
    Get what a Gregory regression needs from one abrupt CO2 experiment, in a scope

    The scope keeps one experiment's roles apart from another's, `abrupt4x.tas` and
    `abrupt2x.tas`, and holds the one check comparing the leaves rather than judging
    each: the regression uses warming and radiation together, year by year, so they
    have to cover the same years. A regression needs the first 150 years after the
    branch.
    """
    return scope(
        name,
        all_of(*(one_variable(variable) for variable in GREGORY_VARIABLES))
        .where(Query(experiment=experiments))
        .with_lineage(TO_CONTROL)
        .with_constraints(
            CONTROL_COVERS,
            SpansFromBranchPoint(role="self", at_least=TimeDelta(150, TimeStep.YEARS)),
        ),
        constraints=[SameTimeRange(roles=GREGORY_VARIABLES)],
    )


ECS = requirement(
    name="ecs",
    tree=all_of(
        abrupt("abrupt4x", ("abrupt-4xCO2", "abrupt4xCO2")),
        optional(abrupt("abrupt2x", "abrupt-2xCO2")),
        optional(abrupt("abrupt0p5x", "abrupt-0p5xCO2")),
    ),
    where=MONTHLY,
    group_by=("model", "variant_label"),
)
"""
Equilibrium climate sensitivity, by Gregory regression

abrupt-4xCO2 is what the method is built on, so it is required; abrupt-2xCO2 and
abrupt-0p5xCO2 sharpen the estimate where a model ran them. All three sit in one
group, which is why each needs a scope: without one, `tas` would be filled three
times.
"""

CARBON_CLOSURE_EXPERIMENTS = (
    *ONE_PCT_FAMILY,
    *ZEC_1PCT_BRANCH,
    *ZEC_BELL,
    *FLAT10,
    "piControl",
    "historical",
    *SCENARIOS,
)
"""The experiments carbon-cycle closure is checked in where a model ran them"""

CARBON_CLOSURE_NEEDS = all_of(
    any_of(
        land("cLand"),
        all_of(land("cVeg"), land("cLitter"), land("cSoil"), land("cProduct")),
    ),
    any_of(land("npp"), all_of(land("gpp"), land("ra"))),
    land("rh"),
    optional(land("fAnthDisturb")),
    optional(land("fProductDecomp")),
    optional(land("fFireNat")),
    # A flux into river grid cells, so its own aux is the river grid's cell area.
    optional(
        one_variable("fCLandToOcean").with_aux(Aux(variable="areacellr", required=True))
    ),
    optional(land("fFire")),
    # CMIP6 spells it fLuc, so both spellings are accepted (an alias), and the role
    # says which name the results use.
    optional(
        leaf(Query(variable=("fLuc", "fLUC")), "fLuc").with_aux(
            Aux(variable="sftlf", required=True)
        )
    ),
)
"""
The land carbon pools and fluxes whose budget has to close

The pools as a total, or else as their four parts; the productivity as net, or else
as gross minus autotrophic respiration. Each is a mean over land, so each needs the
land fraction.
"""

CARBON_CLOSURE = requirement(
    name="carbon-closure",
    tree=all_of(
        scope("onepct", CARBON_CLOSURE_NEEDS.where(Query(experiment="1pctCO2"))),
        *(
            optional(
                scope(
                    experiment, CARBON_CLOSURE_NEEDS.where(Query(experiment=experiment))
                )
            )
            for experiment in CARBON_CLOSURE_EXPERIMENTS
        ),
    ),
    where=MONTHLY,
    group_by=("model", "variant_label"),
)
"""
Carbon-cycle closure: 1pctCO2 required, every other experiment where it was run

One optional scope per experiment, so that a model which ran several has each filed
under its own name rather than the leaves finding several candidates and being
ambiguous.
"""

ENERGY_BALANCE = requirement(
    name="energy-balance",
    tree=all_of(atmos("rsdt"), atmos("rlut"), atmos("rsut"), ocean("hfds")).where(
        Query(
            experiment=(
                "piControl",
                "historical",
                *SCENARIOS,
                *ABRUPT,
                "1pctCO2",
                *FLAT10,
            )
        )
    ),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
The top-of-atmosphere imbalance against the heat going into the ocean

The radiation terms need the atmosphere's cell areas, and the ocean heat flux the
ocean's, to be totalled over the globe.
"""

SEA_ICE = requirement(
    name="sea-ice",
    tree=one_variable("siconc")
    .with_aux(
        Aux(variable="sftof", required=False),
        Aux(variable="areacello", required=True),
    )
    .where(Query(experiment=SCENARIOS))
    .with_lineage(TO_CONTROL),
    where=MONTHLY,
    group_by=FAN_OUT_OVER_EXPERIMENT,
)
"""
Sea-ice area in each scenario, against its control

Ice area is concentration times cell area, so `areacello` is required, for the
scenario and its control alike.
"""

USE_CASES: dict[str, Requirement] = {
    "01-tcr": TCR,
    "02-ecs": ECS,
    "03-tcre-flat10": TCRE_FLAT10,
    "04-tcre-1pct": TCRE_1PCT,
    "05-zec-flat10": ZEC_FLAT10,
    "06-zec-1pct": ZEC_1PCT,
    "07-zec-bell": ZEC_BELL_REQ,
    "08-flat10-cdr": FLAT10_CDR,
    "09-erf-transient": ERF_TRANSIENT,
    "10-erf-timeslice": ERF_TIMESLICE,
    "11-tas-scenario-anomalies": TAS_SCENARIO_ANOMALIES,
    "12-gcmagicc": GCMAGICC,
    "13-energy-balance": ENERGY_BALANCE,
    "14-pattern-effect": PATTERN_EFFECT,
    "15-pattern-scaling": PATTERN_SCALING,
    "16-carbon-closure": CARBON_CLOSURE,
    "17-etccdi": ETCCDI,
    "18-amoc": AMOC,
    "19-sea-ice": SEA_ICE,
}
"""
The use cases the tree can express, by their number in the requirements plan

Gaps in the numbering are the analyses whose requirements need something the tree
cannot say yet, so the keys are deliberately not consecutive.
"""
