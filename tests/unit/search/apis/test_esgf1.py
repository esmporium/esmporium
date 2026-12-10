"""
Test the ESGF1/Solr search API format
"""

from __future__ import annotations

import re

import pytest

from esmporium.search.apis import (
    LimitOutOfRangeError,
    MultipleFacetValuesError,
    NoFacetValuesReturnedError,
    NoSearchResultDocumentsError,
    NoSearchResultNumberOfMatchesReturnedError,
    Request,
    SearchAPIESGF1Solr,
    UnreadableResponseError,
)
from esmporium.search.apis.esgf1 import solr_time_values
from esmporium.search.result_parsing import PublishedTimeValues
from esmporium.search.retry import build_transient_retrying


def api(**kwargs) -> SearchAPIESGF1Solr:
    """An ESGF1/Solr API whose retry policy never sleeps"""
    return SearchAPIESGF1Solr("node.example", build_transient_retrying(1), **kwargs)


def test_build_search_request_renders_facet_values():
    """A multi-value facet becomes a repeated parameter, which is how Solr ORs"""
    request = api().build_search_request(
        {"experiment_id": ("historical", "ssp126"), "variable_id": ("tas",)}, limit=25
    )

    assert request.method == "GET"
    assert request.path == "/esg-search/search"
    assert request.json_body is None
    assert request.params["format"] == "application/solr+json"
    assert request.params["limit"] == 25
    assert request.params["distrib"] == "true"
    assert request.params["experiment_id"] == ["historical", "ssp126"]
    assert request.params["variable_id"] == ["tas"]


@pytest.mark.parametrize(
    "distrib, exp",
    (pytest.param(True, "true", id="sweep"), pytest.param(False, "false", id="local")),
)
def test_distrib_is_configurable(distrib, exp):
    """Both requests carry the caller's choice of whether to sweep the federation"""
    built = api(distrib=distrib)
    assert built.build_search_request({}, limit=1).params["distrib"] == exp
    assert (
        built.build_get_facet_values_for_project_request({"variable"}, "CMIP6").params[
            "distrib"
        ]
        == exp
    )


@pytest.mark.parametrize(
    "limit", (pytest.param(-1, id="below-the-floor"), pytest.param(10_001, id="above"))
)
def test_build_search_request_refuses_an_impossible_limit(limit):
    """A page size no API will honour is refused, rather than quietly clamped"""
    with pytest.raises(LimitOutOfRangeError):
        api().build_search_request({}, limit=limit)


def test_build_search_request_accepts_the_ends_of_the_range():
    """The ends of the accepted range are themselves accepted"""
    for limit in (0, 10_000):
        assert api().build_search_request({}, limit=limit).params["limit"] == limit


def test_next_page_request_advances_the_offset_by_one_page():
    """The next page is the same request with its offset advanced by `limit`"""
    request = api().build_search_request({"variable_id": ("tas",)}, limit=25)
    raw = {"response": {"numFound": 100, "start": 0, "docs": []}}

    nxt = api().next_page_request(request, raw)

    assert nxt is not None
    assert nxt.params["offset"] == 25
    # Everything else is carried over unchanged.
    assert nxt.params["limit"] == 25
    assert nxt.params["variable_id"] == ["tas"]
    assert nxt.params["format"] == "application/solr+json"
    assert nxt.method == request.method
    assert nxt.path == request.path


def test_next_page_request_walks_through_the_pages_then_stops():
    """Each call advances a page; no page once the offset reaches the total"""
    a = api()
    raw = {"response": {"numFound": 25, "docs": []}}

    page2 = a.next_page_request(a.build_search_request({}, limit=10), raw)
    assert page2.params["offset"] == 10

    page3 = a.next_page_request(page2, raw)
    assert page3.params["offset"] == 20

    # 20 + 10 = 30, which is past the 25 that matched, so there is no fourth page.
    assert a.next_page_request(page3, raw) is None


def test_next_page_request_stops_when_the_first_page_holds_everything():
    """No paging when the whole result set fits in one page"""
    request = api().build_search_request({}, limit=100)
    raw = {"response": {"numFound": 40, "docs": []}}

    assert api().next_page_request(request, raw) is None


def test_next_page_request_without_a_total_raises():
    """We cannot know if there is more without the total, so we fail loudly"""
    request = api().build_search_request({}, limit=10)

    with pytest.raises(UnreadableResponseError, match=re.escape("response.numFound")):
        api().next_page_request(request, {"response": {"docs": []}})


def test_next_page_request_without_a_limit_raises():
    """`limit` must be on the request we built; a request missing it is our own bug"""
    # A request with no `limit` in its params is one we should never build. We fail
    # loudly with a clear message, rather than letting `None` flow into arithmetic and
    # surface as a bare, contextless TypeError somewhere downstream.
    request = Request("GET", "/esg-search/search", params={"distrib": "true"})
    raw = {"response": {"numFound": 100, "docs": []}}

    with pytest.raises(TypeError, match="limit"):
        api().next_page_request(request, raw)


def test_next_page_request_with_a_non_int_offset_raises():
    """`offset`, when present, is one we added ourselves, so a non-int is our bug"""
    request = Request(
        "GET", "/esg-search/search", params={"limit": 10, "offset": "nope"}
    )
    raw = {"response": {"numFound": 100, "docs": []}}

    with pytest.raises(TypeError, match="offset"):
        api().next_page_request(request, raw)


def test_extract_result_documents_reads_the_records():
    """A search answer keeps its records under `response.docs`"""
    docs = [{"master_id": ["a"]}, {"master_id": ["b"]}]

    assert api().extract_result_documents({"response": {"docs": docs}}) == docs


def test_extract_result_documents_of_an_empty_search_is_empty():
    """A search which matched nothing still answers with a `docs` list"""
    raw = {"response": {"numFound": 0, "docs": []}}

    assert api().extract_result_documents(raw) == []


@pytest.mark.parametrize(
    "raw",
    (
        pytest.param({}, id="nothing-we-recognise"),
        pytest.param({"response": {"numFound": 0}}, id="a-response-without-docs"),
        pytest.param({"docs": []}, id="docs-in-the-wrong-place"),
    ),
)
def test_extract_result_documents_without_docs_raises(raw):
    """No `docs` at all is a response we do not understand, not an empty search"""
    with pytest.raises(
        NoSearchResultDocumentsError,
        match=re.escape(
            "This response does not carry the documents a search answers with. "
            "We expected to read them from 'response.docs'"
        ),
    ):
        api().extract_result_documents(raw)


@pytest.mark.parametrize(
    "value, exp",
    (
        pytest.param(["tas", "pr"], ("tas", "pr"), id="a-list"),
        pytest.param(["tas"], ("tas",), id="solrs-usual-one-element-list"),
        pytest.param("tas", ("tas",), id="a-bare-string"),
        pytest.param(3, ("3",), id="an-int"),
        pytest.param(1.5, ("1.5",), id="a-float"),
        pytest.param(None, (), id="a-null"),
        pytest.param(..., (), id="not-there-at-all"),
    ),
)
def test_read_facet_list_reads_the_shapes_solr_writes(value, exp):
    doc = {} if value is ... else {"variable_id": value}

    assert api().read_facet_list(doc, "variable_id") == exp


@pytest.mark.parametrize(
    "value",
    (
        pytest.param({"nested": "value"}, id="a-bare-dict"),
        pytest.param([{"nested": "value"}], id="a-dict-inside-a-list"),
        pytest.param(["tas", {"nested": "value"}], id="one-bad-value-among-good-ones"),
        pytest.param([["tas"]], id="a-nested-list"),
    ),
)
def test_read_facet_list_of_something_we_do_not_recognise_raises(value):
    """Anything else is not stringified into a value that looks real

    A `dict` used to come back as its `str()`, which is a value nobody published.
    Each value is checked, not just the shape around it, so one bad value inside an
    otherwise readable list is caught too.
    """
    with pytest.raises(
        NotImplementedError,
        match=re.escape("We do not know how to read 'variable_id'"),
    ):
        api().read_facet_list({"variable_id": value}, "variable_id")


def test_build_get_facet_values_request_names_the_facets_sorted():
    """The facets are listed under their API names, sorted, so the request is stable"""
    request = api().build_get_facet_values_for_project_request(
        {"variable_id", "experiment_id"}, "CMIP6"
    )

    assert request.params["facets"] == "experiment_id,variable_id"
    assert request.params["project"] == "CMIP6"
    assert request.params["limit"] == api().min_limit


def test_parse_facet_values_keeps_only_the_asked_for_facets():
    raw = {
        "facet_counts": {
            "facet_fields": {
                # Values are interleaved with their counts; the counts are dropped.
                "experiment_id": ["historical", 5, "ssp126", 2],
                "variable_id": ["tas", 9],
                # Not asked for, so not reported.
                "table_id": ["Amon", 3],
            }
        }
    }

    res = api().parse_facet_values(raw, {"experiment_id", "variable_id"})

    assert res == {"experiment_id": {"historical", "ssp126"}, "variable_id": {"tas"}}


@pytest.mark.parametrize(
    "raw, exp",
    (
        pytest.param(
            {},
            pytest.raises(
                NoFacetValuesReturnedError,
                match=re.escape(
                    "This response does not report facet values. "
                    "We expected to read the facet values from "
                    "'facet_counts.facet_fields', "
                    "but the response is empty."
                ),
            ),
            id="nothing-we-recognise",
        ),
        pytest.param(
            {"facet_counts": {}},
            pytest.raises(
                NoFacetValuesReturnedError,
                match=re.escape(
                    "This response does not report facet values. "
                    "We expected to read the facet values from "
                    "'facet_counts.facet_fields', "
                    "but 'facet_fields' is not in 'facet_counts', "
                    "there are no keys at this path."
                ),
            ),
            id="no-facet-fields",
        ),
        pytest.param(
            {"facet_counts": {"facet_fields": {}}},
            pytest.raises(
                NoFacetValuesReturnedError,
                match=re.escape(
                    "This response does not report facet values. "
                    "We expected to read the facet values from "
                    "'facet_counts.facet_fields', "
                    "but we found {} at 'facet_counts.facet_fields'."
                ),
            ),
            id="no-facets",
        ),
    ),
)
def test_parse_facet_values_with_nothing_to_read_raises(raw, exp):
    with exp:
        api().parse_facet_values(raw, {"variable_id"})


def test_no_facet_value_returned_error_when_there_is_a_match_raises():
    with pytest.raises(
        AssertionError,
        match=re.escape("hi.bye is in {'hi': {'bye': 1}}, raw[hi][bye]=1"),
    ):
        NoFacetValuesReturnedError({"hi": {"bye": 1}}, expected_at="hi.bye")


def test_parse_facet_patterns_is_always_empty():
    """Solr enumerates its facet values; it never describes their form"""
    assert api().parse_facet_patterns({"summaries": {}}, {"variant_label"}) == {}


@pytest.mark.parametrize(
    "raw, exp",
    (
        pytest.param({"response": {"numFound": 3, "docs": []}}, 3, id="a-count"),
        pytest.param({"response": {"numFound": 0, "docs": []}}, 0, id="no-matches"),
    ),
)
def test_n_matches(raw, exp):
    """Solr writes the total one way, and that is where we read it"""
    assert api().get_n_matches(raw) == exp


WHERE_WE_LOOKED = (
    "This response does not report how many records matched the search. "
    "We expected to read the count from 'response.numFound', "
)
"""The opening of every message about a count we could not read"""


@pytest.mark.parametrize(
    "raw, exp",
    (
        pytest.param(
            {"response": {"docs": []}},
            pytest.raises(
                NoSearchResultNumberOfMatchesReturnedError,
                match=re.escape(
                    f"{WHERE_WE_LOOKED}but 'numFound' is not in 'response', "
                    "there is only: 'docs'"
                ),
            ),
            id="no-count",
        ),
        pytest.param(
            {},
            pytest.raises(
                NoSearchResultNumberOfMatchesReturnedError,
                match=re.escape(f"{WHERE_WE_LOOKED}but the response is empty."),
            ),
            id="nothing-we-recognise",
        ),
        pytest.param(
            {"response": {"numFound": None, "docs": []}},
            # The key being there but empty is not a count we can use, and the message
            # says as much rather than reporting the key as missing.
            pytest.raises(
                NoSearchResultNumberOfMatchesReturnedError,
                match=re.escape(
                    f"{WHERE_WE_LOOKED}but we found None at 'response.numFound'."
                ),
            ),
            id="a-count-which-is-empty",
        ),
        pytest.param(
            {"response": {"numFound": "3"}},
            # A count in the right place but the wrong shape is our assumption being
            # wrong about the type, not about the response, so it is a plain TypeError.
            pytest.raises(
                TypeError,
                match=re.escape(
                    "We expected to get an integer at 'response.numFound', "
                    "but instead got '3'"
                ),
            ),
            id="a-count-we-cannot-read",
        ),
    ),
)
def test_n_matches_with_no_count_raises(raw, exp):
    """A response we cannot read a count out of is one we have not understood"""
    with exp:
        api().get_n_matches(raw)


def test_build_search_request_asks_for_dataset_documents():
    """
    The dataset search says `type=Dataset` rather than leaving it to the default
    """
    request = api().build_search_request({"variable_id": ("tas",)}, limit=25)

    assert request.params["type"] == "Dataset"


def test_build_file_search_request_asks_for_file_documents():
    """Only File documents carry per-file URLs: hence the second request"""
    request = api().build_file_search_request(["a|node"], limit=25)

    assert request.params["type"] == "File"
    assert request.path == "/esg-search/search"
    assert request.params["limit"] == 25


def test_build_file_search_request_ors_the_dataset_ids_as_repeated_parameters():
    """
    Classic Solr ORs on a repeated parameter, as every other query here does

    The ids are the node-specific `<instance_id>|<data_node>` the dataset documents
    published, which is exactly what a File document names as its `dataset_id`.
    """
    request = api().build_file_search_request(
        ["CMIP6.a.v1|esgf.ceda.ac.uk", "CMIP6.b.v1|esgf.nci.org.au"], limit=25
    )

    assert request.params["dataset_id"] == [
        "CMIP6.a.v1|esgf.ceda.ac.uk",
        "CMIP6.b.v1|esgf.nci.org.au",
    ]


def test_build_file_search_request_narrows_by_the_facets_it_is_given():
    """
    Narrowing by variable is load-bearing for CMIP5, whose dataset ids are table-grained

    Without it, asking about one CMIP5 dataset returns every variable in its table.
    The facet is passed in rather than hard-coded because CMIP5 spells it `variable`
    and CMIP6/CMIP7 spell it `variable_id`.
    """
    request = api().build_file_search_request(
        ["cmip5.a.v1|esgf.ceda.ac.uk"], limit=25, facet_values={"variable": ("tas",)}
    )

    assert request.params["variable"] == ["tas"]


def test_build_file_search_request_passes_on_distrib():
    """The file search searches the federation exactly as the dataset search does"""
    assert (
        SearchAPIESGF1Solr(
            "h.example", build_transient_retrying(1), distrib=False
        ).build_file_search_request(["a|node"], limit=1)
    ).params["distrib"] == "false"


# ------------------------------------------------------------- first and last time


def test_esgf1_solr_spells_the_last_time_value_datetime_stop():
    values = solr_time_values(
        {
            "datetime_start": "1850-01-16T12:00:00Z",
            "datetime_stop": "2014-12-16T12:00:00Z",
        }
    )

    assert values == PublishedTimeValues("1850-01-16T12:00:00Z", "2014-12-16T12:00:00Z")


def test_the_bridge_spells_the_last_time_value_datetime_end():
    """
    The bridge shares the Solr format, so its documents go through the same reader
    """
    values = solr_time_values(
        {
            "datetime_start": "1850-01-16T00:00:00Z",
            "datetime_end": "2014-12-16T00:00:00Z",
        }
    )

    assert values.last == "2014-12-16T00:00:00Z"


def test_datetime_stop_is_read_before_datetime_end():
    values = solr_time_values(
        {
            "datetime_start": "1850-01-16T12:00:00Z",
            "datetime_stop": "2014-12-16T12:00:00Z",
            "datetime_end": "1999-12-16T12:00:00Z",
        }
    )

    assert values.last == "2014-12-16T12:00:00Z"


def test_a_value_in_a_one_element_list_is_read():
    """
    How Solr returns many of its fields
    """
    values = solr_time_values({"datetime_start": ["1850-01-16T12:00:00Z"]})

    assert values.first == "1850-01-16T12:00:00Z"


def test_a_document_without_time_values_has_none():
    """
    A fixed field has no time to publish
    """
    assert solr_time_values({}) == PublishedTimeValues(None, None)


def test_a_time_value_with_two_values_is_refused():
    with pytest.raises(MultipleFacetValuesError):
        solr_time_values(
            {"datetime_start": ["1850-01-16T12:00:00Z", "1851-01-16T12:00:00Z"]}
        )
