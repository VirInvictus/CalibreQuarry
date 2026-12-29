"""The write-verb dest lists, in one place.

Three modules used to keep three parallel lists in step by comment and
test alone (writeops' SINGLE_BOOK_DESTS, restrict's _WRITE_FLAG_DESTS,
setwrite's _SOURCES and _has_verbs tuples); a new write dest had to be
typed in every one of them. This module is the single source: each
consumer imports its slice, and tests/test_dests.py pins every member
against build_parser() so a dest that exists only here cannot rot.

Partition (disjoint by construction, tested):
- SINGLE_BOOK_DESTS   the single-book write verbs, in dispatch priority order
- SET_MODE_SOURCES    set mode's exactly-one target sources
- BATCH_VALUE_DESTS   --batch-* verbs carrying a value (counted by presence)
- BATCH_BOOL_DESTS    store_true --batch-clear-* verbs (counted by truthiness)
- SCHEMA_WRITE_DESTS  the library-schema writes (schemawrite.py: saved
                      searches, custom-column CRUD; no book targets)
- WRITE_FLAG_DESTS    the restrict-refusal aggregate over all five
"""

from __future__ import annotations

# The single-book verb dests, in dispatch priority order. add_tag and
# remove_tag are append-list dests: dispatch_write counts their extra
# occurrences separately (three tag adds are three mutations).
SINGLE_BOOK_DESTS: list[str] = [
    "set_from_opf",
    "set_title",
    "set_authors",
    "set_rating",
    "set_pubdate",
    "clear_pubdate",
    "set_comments",
    "clear_comments",
    "add_tag",
    "remove_tag",
    "set_column",
    "clear_column",
    "set_identifier",
    "clear_identifier",
    "set_series",
    "set_series_index",
    "set_custom_series_index",
    "set_tags",
    "set_timestamp",
    "clear_series",
    "set_publisher",
    "clear_publisher",
    "set_languages",
    "clear_languages",
    "add_format",
    "add_format_file",
    "remove_format",
    "set_cover",
    "remove_book",
    "rename_entity",
    "remove_entity",
    "set_author_sort",
    "set_title_sort",
    "set_author_sort_name",
    "set_link_map",
]

# Set mode's target sources: exactly one per invocation.
SET_MODE_SOURCES: tuple[str, ...] = (
    "set_ids",
    "from_search",
    "from_untagged",
    "from_manifest",
    "from_pick",
)

# Value-bearing --batch-* verbs: an empty string is a real argument whose
# refusal must reach the user, so _has_verbs counts these by PRESENCE,
# never truthiness.
BATCH_VALUE_DESTS: tuple[str, ...] = (
    "batch_add_tag",
    "batch_remove_tag",
    "batch_rename_tag",
    "batch_set_column",
    "batch_set_template",
    "batch_set_column_template",
    "batch_clear_column",
    "batch_add_column_value",
    "batch_set_title",
    "batch_set_authors",
    "batch_set_pubdate",
    "batch_set_publisher",
    "batch_set_languages",
    "batch_set_series",
    "batch_set_series_index",
    "batch_set_custom_series_index",
    "batch_set_tags",
    "batch_set_timestamp",
    "batch_set_identifier",
    "batch_clear_identifier",
    "batch_set_cover",
    "batch_remove_format",
)

# The store_true --batch-clear-* flags: their False default would read as
# present, so _has_verbs counts these by truthiness.
BATCH_BOOL_DESTS: tuple[str, ...] = (
    "batch_clear_tags",
    "batch_clear_rating",
    "batch_clear_pubdate",
    "batch_clear_publisher",
    "batch_clear_languages",
    "batch_clear_series",
)

# Library-schema write dests (schemawrite.py): one preferences row, no
# book targets, so they refuse the company of any book verb. vl_replace,
# vl_mode, vl_conflict and vl_expect are modifiers, not dests.
SCHEMA_WRITE_DESTS: tuple[str, ...] = (
    "saved_search_add",
    "saved_search_delete",
    "saved_search_rename",
    "vl_add",
    "vl_edit",
    "vl_delete",
    "vl_rename",
    "vl_hide",
    "vl_unhide",
    "vl_order",
    "vl_startup",
    "vl_startup_clear",
    "vl_layout_reset",
    "vl_import",
    "hierarchy_add",
    "hierarchy_remove",
    "hierarchy_separator",
    "add_custom_column",
    "remove_custom_column",
    "set_column_meta",
    "user_category_add",
    "user_category_remove",
    "grouped_term_add",
    "grouped_term_remove",
)

# --restrict is a read-surface scoping modifier: write targets are chosen
# by --ids/--from-search, not by scoping, so the combination is refused
# rather than silently ignored. Every dest a write could ride.
WRITE_FLAG_DESTS: tuple[str, ...] = (
    tuple(SINGLE_BOOK_DESTS)
    + SET_MODE_SOURCES
    + BATCH_VALUE_DESTS
    + BATCH_BOOL_DESTS
    + SCHEMA_WRITE_DESTS
)
