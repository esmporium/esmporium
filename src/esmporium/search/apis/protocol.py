"""
Search API protocol class
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from tenacity import Retrying

from esmporium.search.apis.request import Request


def _describe_where_we_looked(expected_at: tuple[str, ...]) -> str:
    """
    Describe where we looked for a value in a response

    Parameters
    ----------
    expected_at
        The paths in the response at which we looked,
        each one a dot-separated path

    Returns
    -------
    :
        The description of where we looked.

        This is written to follow on from "We expected to read ... from ".
    """
    if len(expected_at) == 1:
        return repr(expected_at[0])

    quoted = [repr(path) for path in expected_at]

    return f"one of {', '.join(quoted[:-1])} or {quoted[-1]}"


def _explain_why_we_could_not_read_path(raw: dict[str, Any], path: str) -> str:
    """
    Explain why we could not read a value at a single path in a response

    Parameters
    ----------
    raw
        The response we could not read the value out of

    path
        Where in `raw` we looked, as a dot-separated path

    Returns
    -------
    :
        The explanation of what we found at `path` instead.

    Raises
    ------
    AssertionError
        There is in fact a value at `path` in `raw`,
        so there is nothing to explain and we should not have been asked.
    """
    parts = path.split(".")
    current_level: Any = raw
    for level, part in enumerate(parts):
        if isinstance(current_level, Mapping) and part in current_level:
            # We have this part, keep looking
            current_level = current_level[part]
            continue

        path_that_exists = ".".join(parts[:level])
        where = repr(path_that_exists) if level else "the response's top level"
        if not isinstance(current_level, Mapping):
            found = f"we found {current_level!r} rather than keys at this path"
        elif current_level:
            keys = ", ".join(f"{key!r}" for key in sorted(current_level))
            found = f"there is only: {keys}"
        else:
            found = "there are no keys at this path"

        return f"{part!r} is not in {where}, {found}"

    if current_level:
        path_rep = "".join(f"[{part}]" for part in parts)
        msg = f"{path} is in {raw}, raw{path_rep}={current_level}"
        raise AssertionError(msg)

    return f"we found {current_level!r} at {path!r}"


def _explain_why_we_could_not_read(
    raw: dict[str, Any], expected_at: tuple[str, ...]
) -> str:
    """
    Explain why we could not read a value out of a response

    Every path we looked at is reported,
    because any of them could have been the one which answered us.

    Parameters
    ----------
    raw
        The response we could not read the value out of

    expected_at
        The paths in `raw` at which we looked,
        each one a dot-separated path

    Returns
    -------
    :
        The explanation of what we found instead.

        This is written to follow on from
        "We expected to read ... from <where we looked>, ".

    Raises
    ------
    AssertionError
        There is in fact a value at one of `expected_at` in `raw`,
        so there is nothing to explain and we should not have been asked.
    """
    if not raw:
        # No path can be explained any further than this.
        return "but the response is empty."

    explanations = [
        _explain_why_we_could_not_read_path(raw, path) for path in expected_at
    ]
    if len(explanations) == 1:
        return f"but {explanations[0]}."

    return f"but: {'; '.join(explanations)}."


class UnreadableResponseError(ValueError):
    """
    Raised when we cannot read a value we need out of a search API's response

    This is the general case of
    "we looked somewhere in a response and it was not there".
    Reading a response is guesswork about someone else's format,
    so the message says all four things a reader needs:
    what we wanted, where we looked, what was there instead, and where to report it.

    Prefer this to a bare `KeyError`.
    A `KeyError` names one key and nothing else,
    which tells whoever hits it neither which API answered nor what the API did send.

    Subclasses exist for the cases we hit often enough to name.
    """

    def __init__(
        self,
        raw: dict[str, Any],
        expected_at: str | tuple[str, ...],
        *,
        what: str,
        lead: str | None = None,
        context: str | None = None,
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        raw
            The response we could not read the value out of

        expected_at
            Where in `raw` we looked, each one a dot-separated path

            Some APIs write a value in more than one place,
            in which case pass every path we looked at
            and the error will report on all of them.

        what
            What we were trying to read, e.g. `"the project specific id"`

            This is written to follow on from "We expected to read ",
            so phrase it as a noun.

        lead
            The opening sentence, if the default does not fit

            The default says "This response does not carry `what`."
            Pass this to say it differently,
            e.g. for something that is not a live response.

        context
            Anything else which helps whoever reads this reproduce it,
            e.g. which API answered and the URL we asked

            Pass it wherever it is cheaply to hand;
            it is what turns a bug report into one we can act on.
            Written as its own sentence(s), so punctuate it as such.
        """
        self.raw = raw
        self.expected_at = (
            (expected_at,) if isinstance(expected_at, str) else expected_at
        )
        self.what = what
        self.context = context

        super().__init__(
            f"{lead if lead is not None else f'This response does not carry {what}.'} "
            f"We expected to read {what} from "
            f"{_describe_where_we_looked(self.expected_at)}, "
            f"{_explain_why_we_could_not_read(raw, self.expected_at)}"
            f"{f' {context}' if context else ''} "
            # Every one of these ends with how to report it.
            # A response we do not understand is either an API that has changed
            # or an assumption of ours that was never right,
            # so we need to go and check.
            "If the API really has changed shape, this is a bug in esmporium: "
            "please raise an issue at "
            "https://github.com/esmporium/esmporium/issues "
            "quoting the message above."
        )


def read_response_path(
    raw: Mapping[str, Any],
    path: str,
    *,
    what: str,
    lead: str | None = None,
    context: str | None = None,
) -> Any:
    """
    Read a value out of a response, failing with a useful message if it is not there

    Use this instead of subscripting a response directly.
    `doc["collection"]` tells whoever hits it only `KeyError: 'collection'`;
    this says which API answered, what we wanted `collection` for,
    and which keys the response did carry.

    Parameters
    ----------
    raw
        The response (or one document out of one) to read

    path
        Where to look, as a dot-separated path, e.g. `"properties.title"`

        Dot-separated because that is the notation the error message speaks:
        a path which runs out half way is reported at the level it ran out.
        A key which itself contains a dot therefore cannot be spelled here
        (STAC asset names are filenames, for one):
        read from the enclosing object instead of pathing down to it.

    what
        What we are trying to read, e.g. `"the project specific id"`

        See [UnreadableResponseError][(m).].

    lead
        The error's opening sentence, if the default does not fit

        See [UnreadableResponseError][(m).].

    context
        Anything else which helps reproduce the failure

        See [UnreadableResponseError][(m).].

    Returns
    -------
    :
        The value at `path`

        No promise is made about its type:
        an API which writes the wrong sort of thing at the right key
        is a different problem from this one.
        Types are the caller's to check.

    Raises
    ------
    UnreadableResponseError
        `path` cannot be walked all the way down in `raw`
    """
    current: Any = raw
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            raise UnreadableResponseError(
                # `raw` is typed as a Mapping so that any document can be passed,
                # but the error reports on a plain dict, so make it one.
                dict(raw),
                path,
                what=what,
                lead=lead,
                context=context,
            )

        current = current[part]

    return current


def describe_search_api(api: SearchAPI) -> str:
    """
    Say which API a response came from, for an error message

    Parameters
    ----------
    api
        The API which answered

    Returns
    -------
    :
        A sentence naming the API,
        suitable for the `context` of an [UnreadableResponseError][(m).]
    """
    return f"This response came from {type(api).__name__} at {api.scheme}://{api.host}."


class LimitOutOfRangeError(ValueError):
    """
    Raised when a page size is one a search API will not accept
    """

    def __init__(self, limit: int, min_limit: int, max_limit: int) -> None:
        """
        Initialise the error

        Parameters
        ----------
        limit
            The page size which was asked for

        min_limit
            Minimum value of `limit` supported by the API

        max_limit
            Maximum value of `limit` supported by the API
        """
        self.limit = limit
        self.min_limit = min_limit
        self.max_limit = max_limit
        super().__init__(
            f"limit must be between {min_limit} and {max_limit}, received {limit}. "
            "If you want more records than that, paginate."
        )


class NoSearchResultNumberOfMatchesReturnedError(UnreadableResponseError):
    """
    Raised when a search response does not say how many records matched a search
    """

    def __init__(
        self,
        raw: dict[str, Any],
        expected_at: str | tuple[str, ...],
        context: str | None = None,
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        raw
            The response we could not read a count out of

        expected_at
            Where in `raw` we looked for the number of records that matched the search

            Some APIs report the count in more than one place,
            in which case pass every path we looked at
            and the error will report on all of them.

        context
            Anything else which helps reproduce the failure

            See [UnreadableResponseError][(m).].
        """
        super().__init__(
            raw,
            expected_at,
            what="the count",
            lead=("This response does not report how many records matched the search."),
            context=context,
        )


class NoSearchResultDocumentsError(UnreadableResponseError):
    """
    Raised when a search response does not carry the documents it should

    We expect to know where documents appear in search results.
    A response missing the expected key(s) is not a search with no results
    (an empty search still carries an empty list in the expected place)
    it is a response we do not understand.
    Hence, if we look and can't find the search results we expect, we raise loudly.
    """

    def __init__(
        self,
        raw: dict[str, Any],
        expected_at: str | tuple[str, ...],
        context: str | None = None,
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        raw
            The response we could not read the documents out of

        expected_at
            Where in `raw` we looked for the documents

        context
            Anything else which helps reproduce the failure

            See [UnreadableResponseError][(m).].
        """
        super().__init__(
            raw,
            expected_at,
            what="them",
            lead="This response does not carry the documents a search answers with.",
            context=context,
        )


class NoFacetValuesReturnedError(UnreadableResponseError):
    """
    Raised when a response does not enumerate facet values at all

    We don't expect this to happen,
    but if we expect to get facet values and don't, we want to be loud about it.
    """

    def __init__(
        self,
        raw: dict[str, Any],
        expected_at: str | tuple[str, ...],
        context: str | None = None,
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        raw
            The response we could not read facet values out of

        expected_at
            Where in `raw` we looked for the facet values

            Some APIs enumerate their facet values in more than one place,
            in which case pass every path we looked at
            and the error will report on all of them.

        context
            Anything else which helps reproduce the failure

            See [UnreadableResponseError][(m).].
        """
        super().__init__(
            raw,
            expected_at,
            what="the facet values",
            lead="This response does not report facet values.",
            context=context,
        )


class UncompilableFacetPatternError(ValueError):
    """
    Raised when an API describes a facet with a pattern we cannot compile
    """

    def __init__(self, facet: str, pattern: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facet
            The facet the pattern was given for

        pattern
            The pattern we could not compile
        """
        self.facet = facet
        self.pattern = pattern
        super().__init__(
            f"The pattern given for {facet!r} is not a valid regular expression, "
            f"so we cannot check values against it: {pattern!r}"
        )


class MultipleFacetValuesError(ValueError):
    """
    Raised when a facet we expected to be single-valued carries more than one value

    [SearchAPI.read_facet][esmporium.search.apis.SearchAPI.read_facet]
    promises one scalar value (or `None`).
    A document that lists several values for such a field
    is not something we can quietly collapse into one.
    Either the field really is multi-valued and should be read with
    [SearchAPI.read_facet_list][esmporium.search.apis.SearchAPI.read_facet_list],
    or the document is not shaped the way we thought.
    """

    def __init__(self, api_field: str, values: tuple[str, ...]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        api_field
            The field name we read, in the API's own vocabulary

        values
            The multiple values the document carried for `api_field`
        """
        self.api_field = api_field
        self.values = values
        joined = ", ".join(repr(value) for value in values)
        super().__init__(
            f"Expected at most one value for {api_field!r}, "
            f"but the document carries {len(values)}: {joined}. "
            "If this facet is meant to be multi-valued, read it with read_facet_list."
        )


def single_facet_value_or_none(values: tuple[str, ...], api_field: str) -> str | None:
    """
    Collapse the values read for a facet into the single scalar it should be

    Parameters
    ----------
    values
        The values read for the facet, e.g. from a format's `read_facet_list`

    api_field
        The field name the values were read from, used only for error messages

    Returns
    -------
    :
        The single value, or `None` if there were no values

    Raises
    ------
    MultipleFacetValuesError
        `values` holds more than one value
    """
    if len(values) > 1:
        raise MultipleFacetValuesError(api_field, values)

    return values[0] if values else None


class SearchAPI(Protocol):
    """
    A search API endpoint we can query

    These interfaces are low-level.
    They mirror the ESGF search APIs directly.
    It is extremely easy to make invalid queries using interfaces of this type.
    If you want to make queries, we recommend using instances of
    [esmporium.search.search_api_facade.SearchAPIFacade][] instead
    because of their more robust query creation, result parsing and error handling.
    """

    # These are declared read-only (as properties rather than as plain attributes)
    # because that is what a search API really promises:
    # what it is, not somewhere to write to.
    # Implementations are free to keep these properties as ordinary attributes:
    # a frozen dataclass field, a plain instance attribute
    # or a property all satisfy this.

    @property
    def host(self) -> str:
        """The host that provides this API, e.g. `esgf.nci.org.au`"""
        ...

    @property
    def raw_docs_format_tag(self) -> str:
        """
        Names the format of the raw documents this API returns

        Stamped onto every stored document
        (see [DatasetRawDoc.raw_docs_format_tag][esmporium.db.schema.DatasetRawDoc])
        so that, the right flattener can be picked to normalise
        it without a live API in scope
        (see [esmporium.search.normalise_stored_document][]).
        APIs that return the same format (for the purposes of normalisation)
        share a tag, e.g. our two Solr APIs both use
        [SOLR_FORMAT_TAG][esmporium.search.result_normalisation.SOLR_FORMAT_TAG].
        """
        ...

    @property
    def retrying(self) -> Retrying:
        """The retry policy to use when hitting this API"""
        ...

    @property
    def timeout(self) -> float:
        """
        How long to wait on a single request to this host, in seconds

        Most hosts reply quickly e.g. 5 seconds.
        The slowest hosts take around 30 seconds.
        In general, you want to make this as short as possible
        because waiting for a reply that will never come
        can make your retries take forever.
        """
        ...

    @property
    def scheme(self) -> str:
        """
        The URL scheme to reach this host over
        """
        ...

    def build_search_request(
        self,
        facet_values: Mapping[str, tuple[str, ...]],
        limit: int,
    ) -> Request:
        """
        Build a search request to this API

        Parameters
        ----------
        facet_values
            Facet values to use in the search

        limit
            The PAGE size to ask for,
            i.e. the maximum number of records in one response.

            This is not the total number of matches;
            that comes back in the response itself and is what
            [get_n_matches][(c).get_n_matches] reads.

        Returns
        -------
        :
            The request to send

        Raises
        ------
        LimitOutOfRangeError
            `limit` is outside the range this search API accepts
        """
        ...

    def next_page_request(
        self, request: Request, raw: dict[str, Any]
    ) -> Request | None:
        """
        Build the request for the page after the one that answered with `raw`

        This is how a search is paged through: send `request`, read `raw`, then keep
        calling this with the request just sent and the answer it gave until it
        returns `None`, sending each request you get back along the way.

        How the next page is found is the implementer's API's own concern.

        Parameters
        ----------
        request
            The request that was just sent, i.e. the one `raw` answers

        raw
            The answer to `request`, i.e. a response from
            [build_search_request][(c).build_search_request]

        Returns
        -------
        :
            The request to use to get the next page,
            or `None` if `raw` was the last page.

        Raises
        ------
        UnreadableResponseError
            `raw` says there is a next page but not in a shape we can read.
        """
        ...

    def get_n_matches(self, raw: dict[str, Any]) -> int:
        """
        Get the number of records that matched a search from a raw response

        This is the total for the whole search,
        not a count of what the response carries:
        a response carries at most one page of records
        (see [build_search_request][(c).build_search_request]'s `limit`),
        so the total can be far larger than the number of records in the response.

        Parameters
        ----------
        raw
            The response to read, i.e. the answer to a request built with
            [build_search_request][(c).build_search_request]

        Returns
        -------
        :
            The number of records that matched the search

        Raises
        ------
        NoSearchResultNumberOfMatchesReturnedError
            `raw` does not report the number of records that matched the search

        TypeError
            `raw` reports the count in the place we expect
            but as something which is not an integer
        """
        ...

    def build_get_facet_values_for_project_request(
        self, facets: set[str], project: str
    ) -> Request:
        """
        Build a request which lists the facet values that appear in a project

        This gets the facet values (e.g. historical, piControl),
        not the facet names (e.g. experiment_id).

        Parameters
        ----------
        facets
            The (names of the) facets to list the values of.

        project
            The project to get facet values for.

        Returns
        -------
        :
            The request to send
        """
        ...

    def parse_facet_values(
        self, raw: dict[str, Any], facets: set[str]
    ) -> dict[str, set[str]]:
        """
        Read the available facet values out of a raw response

        Parameters
        ----------
        raw
            The response to read, i.e. the answer to a request built with
            [build_get_facet_values_for_project_request][(c).build_get_facet_values_for_project_request].

        facets
            The facets we asked about.

        Returns
        -------
        :
            The values which are available, keyed by the facet name.

            A facet whose values the API does not enumerate is left out
            (higher level functions are left to decide what to do
            about facets which are requested but not returned by this parsing).

        Raises
        ------
        NoFacetValuesReturnedError
            The response does not describe facets at all.
        """
        ...

    def parse_facet_patterns(
        self, raw: dict[str, Any], facets: set[str]
    ) -> dict[str, re.Pattern[str]]:
        """
        Read the supported facet patterns out of a raw response

        The counterpart to [parse_facet_values][(c).parse_facet_values],
        for the facets an API describes by their form rather than by listing them.
        A facet should be described one way or the other, never both,
        so the two should never report the same facet.

        Parameters
        ----------
        raw
            The response to read, i.e. the answer to a request built with
            [build_get_facet_values_for_project_request][(c).build_get_facet_values_for_project_request].

        facets
            The facets we asked about.

        Returns
        -------
        :
            The pattern which is supported, keyed by the facet name.

            A facet this response does not describe with a pattern is left out
            (higher level functions are left to decide what to do
            about facets which are requested but not returned by this parsing).

        Raises
        ------
        NoFacetValuesReturnedError
            The response does not describe facets at all.

        UncompilableFacetPatternError
            A pattern specified for a given facet name
            is not able to be compiled as a regular expression.
        """
        ...

    def extract_result_documents(self, raw: dict[str, Any]) -> list[dict[str, Any]]:
        """
        Split a raw search response into its documents

        This is the format-level split -- Solr nests its records under `response.docs`,
        STAC lists its features under `features` -- and knows nothing about which
        project's facet names those documents carry.

        Parameters
        ----------
        raw
            The response to read, i.e. the answer to a
            [build_search_request][(c).build_search_request]

        Returns
        -------
        :
            The per-dataset documents, each still in this API's own format
        """
        ...

    def read_facet(self, doc: dict[str, Any], api_field: str) -> str | None:
        """
        Read one scalar facet out of a document by its API field name

        The caller supplies the field name in this API's own vocabulary (e.g.
        `source_id` for Solr CMIP6, `cmip6:source_id` for STAC); this method knows only
        where in the document such a field lives (a top-level Solr key, a STAC
        `properties` entry) and how this format stores a scalar.

        Parameters
        ----------
        doc
            One document from [extract_result_documents][(c).extract_result_documents]

        api_field
            The field name to read, in this API's vocabulary

        Returns
        -------
        :
            The value, or `None` if the document does not carry that field
        """
        ...

    def read_facet_list(self, doc: dict[str, Any], api_field: str) -> tuple[str, ...]:
        """
        Read a possibly multi-valued facet out of a document as a tuple

        This is how the varying axis of a bundle is read: a CMIP5 Solr record carries
        its whole `variable` list here, whereas a CMIP6/CMIP7 document carries a single
        value (returned as a one-element tuple), regardless of search API.

        Parameters
        ----------
        doc
            One document from [extract_result_documents][(c).extract_result_documents]

        api_field
            The field name to read, in this API's vocabulary

        Returns
        -------
        :
            Every value the document carries for that field
        """
        ...


class SolrSearchAPI(SearchAPI, Protocol):
    """
    A Solr-shaped search API, i.e. one with a `type=File` request to make

    [SearchAPI][(m).SearchAPI] deliberately does not carry
    `build_file_search_request`: asking for File documents is Solr-only, and putting
    it on the protocol would force
    [SearchAPIESGFNGSTAC][esmporium.search.apis.SearchAPIESGFNGSTAC] to implement
    something meaningless. This is the narrower shape that does carry it, so that
    what
    [SearchAPIFacade.file_search_api][esmporium.search.SearchAPIFacade.file_search_api]
    checks at runtime is also what the types say.

    Both [SearchAPIESGF1Solr][esmporium.search.apis.SearchAPIESGF1Solr] (classic
    ESGF-1) and
    [SearchAPIESGF15BridgeSolr][esmporium.search.apis.SearchAPIESGF15BridgeSolr] (the
    1.5 bridge) satisfy this. They differ in the path they send to and in how they OR
    several values of one facet, which is why each builds its own request rather than
    sharing one.
    """

    def build_file_search_request(
        self,
        esgf_dataset_ids: Sequence[str],
        limit: int,
        facet_values: Mapping[str, Sequence[str]] | None = None,
    ) -> Request:
        """
        Build the `type=File` request for some datasets

        See
        [SearchAPIESGF1Solr.build_file_search_request][esmporium.search.apis.SearchAPIESGF1Solr.build_file_search_request].
        """
        ...
