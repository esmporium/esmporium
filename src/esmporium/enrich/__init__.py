"""
Enrichment: recording the time information ESGF's search APIs may not publish

How long a dataset's data runs for, in what units and calendar, and where a run
branched from its parent. None of it is guaranteed to be published, so esmporium
fills the gap itself, between searching and solving:

```text
Requirement --> search --> database --> ENRICH --> solve --> outcome
```
"""

from esmporium.enrich.combine_files_to_datasets import (
    NoFilesToCombineError,
    combine_file_ranges,
)
from esmporium.enrich.consistency import (
    BranchTimeInChildDisagreement,
    NotComparable,
    NotLessTrustedError,
    TimeRangeDisagreement,
    compare_branch_time_in_child,
    compare_time_ranges,
)
from esmporium.enrich.filename import (
    CLIMATOLOGY_SUFFIX,
    FILENAME_TIME_PARSERS_BY_PROJECT,
    STEP_BY_STAMP_LENGTH,
    CalendarRequiredError,
    FilenameTimeParser,
    ParsedFilename,
    PublishedRange,
    StampPrecisionMismatchError,
    UnknownProjectFilenameTimeParserError,
    UnreadableTimestampError,
    parse_filename,
    parse_trailing_range,
    parser_for_project,
    step_of_stamp,
)
from esmporium.enrich.global_attributes import (
    GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
    NOT_SAID,
    GlobalAttributesParser,
    UnknownProjectGlobalAttributesParserError,
    global_attributes_parser_for_project,
    parse_cmip5_global_attributes,
    parse_cmip6_global_attributes,
    parse_global_attributes,
)
from esmporium.enrich.reporting_intervals import (
    CLIMATOLOGY_INTERVALS_BY_PROJECT,
    DELTA_BY_REPORTING_INTERVAL,
    UnknownProjectClimatologyIntervalsError,
    UnknownReportingIntervalError,
    delta_of_reporting_interval,
    is_climatology_interval,
)
from esmporium.enrich.search_record import (
    ParsedSearchRecordTime,
    parse_search_record_time,
)
from esmporium.enrich.variable_attributes import (
    ManyTimeVariablesError,
    NoCalendarError,
    NoTimeUnitsError,
    ParsedTimeVariable,
    ParsedVariableAttributes,
    find_time_variable,
    parse_variable_attributes,
)
from esmporium.enrich.variable_values import (
    ON_A_STEP_EDGE_WITHIN_SECONDS,
    ParsedTimeValues,
    TimeVariableMismatchError,
    natural_step_for,
    parse_variable_values,
)

__all__ = [
    "CLIMATOLOGY_INTERVALS_BY_PROJECT",
    "CLIMATOLOGY_SUFFIX",
    "DELTA_BY_REPORTING_INTERVAL",
    "FILENAME_TIME_PARSERS_BY_PROJECT",
    "GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT",
    "NOT_SAID",
    "ON_A_STEP_EDGE_WITHIN_SECONDS",
    "STEP_BY_STAMP_LENGTH",
    "BranchTimeInChildDisagreement",
    "CalendarRequiredError",
    "FilenameTimeParser",
    "GlobalAttributesParser",
    "ManyTimeVariablesError",
    "NoCalendarError",
    "NoFilesToCombineError",
    "NoTimeUnitsError",
    "NotComparable",
    "NotLessTrustedError",
    "ParsedFilename",
    "ParsedSearchRecordTime",
    "ParsedTimeValues",
    "ParsedTimeVariable",
    "ParsedVariableAttributes",
    "PublishedRange",
    "StampPrecisionMismatchError",
    "TimeRangeDisagreement",
    "TimeVariableMismatchError",
    "UnknownProjectClimatologyIntervalsError",
    "UnknownProjectFilenameTimeParserError",
    "UnknownProjectGlobalAttributesParserError",
    "UnknownReportingIntervalError",
    "UnreadableTimestampError",
    "combine_file_ranges",
    "compare_branch_time_in_child",
    "compare_time_ranges",
    "delta_of_reporting_interval",
    "find_time_variable",
    "global_attributes_parser_for_project",
    "is_climatology_interval",
    "natural_step_for",
    "parse_cmip5_global_attributes",
    "parse_cmip6_global_attributes",
    "parse_filename",
    "parse_global_attributes",
    "parse_search_record_time",
    "parse_trailing_range",
    "parse_variable_attributes",
    "parse_variable_values",
    "parser_for_project",
    "step_of_stamp",
]
