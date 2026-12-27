"""Database-maintenance run verbs: backup-metadata, restore-database,
clone, fts-index, trash, maintain, refresh-sizes, recover, annotations, notes.

The #327 facade: the verb bodies live in the domain modules
(``db_lifecycle``, ``db_fts``, ``db_files``, ``db_maintain``,
``db_annotations_notes``, and the shared ``db_ops_common`` plumbing);
every historical name re-exports here (the explicit ``as`` aliases keep
the re-exports out of the linter's unused-import cut), so ``from
cquarry_cli.db_ops import X``, ``db_ops.X``, and the modules' own lazy
imports keep working unchanged.
"""

from __future__ import annotations

from cquarry_cli.db_annotations_notes import (
    _engine_scopes_reindex as _engine_scopes_reindex,
)
from cquarry_cli.db_annotations_notes import (
    run_annotations_verbs as run_annotations_verbs,
)
from cquarry_cli.db_annotations_notes import (
    run_notes_verbs as run_notes_verbs,
)
from cquarry_cli.db_files import (
    _check_trash_source as _check_trash_source,
)
from cquarry_cli.db_files import _copy_trash as _copy_trash
from cquarry_cli.db_files import _data_file_conflict as _data_file_conflict
from cquarry_cli.db_files import _parse_csv_formats as _parse_csv_formats
from cquarry_cli.db_files import _parse_csv_ids as _parse_csv_ids
from cquarry_cli.db_files import run_data_files as run_data_files
from cquarry_cli.db_files import run_trash as run_trash
from cquarry_cli.db_fts import run_fts_index as run_fts_index
from cquarry_cli.db_lifecycle import (
    _empty_library_target as _empty_library_target,
)
from cquarry_cli.db_lifecycle import _legacy_index_hint as _legacy_index_hint
from cquarry_cli.db_lifecycle import (
    _show_restore_conflicts as _show_restore_conflicts,
)
from cquarry_cli.db_lifecycle import (
    _show_restore_unrecognized_meta as _show_restore_unrecognized_meta,
)
from cquarry_cli.db_lifecycle import (
    plan_backup_metadata as plan_backup_metadata,
)
from cquarry_cli.db_lifecycle import plan_clone as plan_clone
from cquarry_cli.db_lifecycle import (
    run_backup_metadata as run_backup_metadata,
)
from cquarry_cli.db_lifecycle import run_clone as run_clone
from cquarry_cli.db_lifecycle import (
    run_create_library as run_create_library,
)
from cquarry_cli.db_lifecycle import (
    run_restore_database as run_restore_database,
)
from cquarry_cli.db_maintain import run_maintain as run_maintain
from cquarry_cli.db_maintain import run_recover as run_recover
from cquarry_cli.db_maintain import run_refresh_sizes as run_refresh_sizes
