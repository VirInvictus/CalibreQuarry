"""Argument parsers and exit contracts for the installed intake tools."""

from cquarry_cli.intake import (
    audit_drm,
    check_pdf,
    compare_pdf,
    drive_stamps,
    extract_stamp_evidence,
    reconcile_file_metadata,
    screen_duplicate,
    stage,
    stamp_epub,
    stamp_intake,
    stamp_pdf,
    validate_metadata,
)

COMMANDS = (
    ("audit drm", audit_drm, "0 clear, 1 DRM or scan errors, 2 setup error"),
    ("check pdf", check_pdf, "0 clean, 1 structural findings, 2 unreadable input"),
    (
        "check pdf-pair",
        compare_pdf,
        "0 the candidate keeps every page, 1 changed or unproven, 2 unusable input",
    ),
    (
        "screen",
        screen_duplicate,
        "0 clear, 1 duplicates or advisories, 2 setup error or incomplete scan",
    ),
    (
        "reconcile",
        reconcile_file_metadata,
        "0 clean, 1 drift or apply failure, 2 setup error",
    ),
    (
        "validate",
        validate_metadata,
        "0 clean or warnings, 1 integrity errors, 2 setup error",
    ),
    (
        "stage plan",
        stage.PLAN,
        "0 every book file is ready, 1 some are held, 2 setup error",
    ),
    ("stage apply", stage.APPLY, "0 complete, 1 a file failed, 2 setup error"),
    ("stage check", stage.CHECK, "0 matches, 1 differences, 2 setup error"),
    ("stage archive", stage.ARCHIVE, "0 complete, 1 a file failed, 2 setup error"),
    (
        "stamp evidence",
        extract_stamp_evidence,
        "0 report written, 1 thin evidence, 2 setup error",
    ),
    ("stamp epub", stamp_epub, "0 complete, 1 stamp failure, 2 setup error"),
    ("stamp pdf", stamp_pdf, "0 complete, 1 stamp failure, 2 setup error"),
    ("stamp drive", drive_stamps, "0 complete, 1 stamp failure, 2 setup error"),
    (
        "stamp intake",
        stamp_intake,
        "0 complete, 1 read or stamp failure, 2 setup error",
    ),
)


def attach(subparsers) -> None:
    groups = {}
    for route, module, exits in COMMANDS:
        command, _, verb = route.partition(" ")
        parent = subparsers
        name = command
        if verb:
            if command not in groups:
                groups[command] = subparsers.add_parser(
                    command, allow_abbrev=False
                ).add_subparsers(dest=f"{command}_verb", required=True)
            parent = groups[command]
            name = verb
        tool_parser = module.build_parser(add_help=False)
        parser = parent.add_parser(
            name,
            parents=[tool_parser],
            description=tool_parser.description,
            epilog=f"Exit codes: {exits}",
            allow_abbrev=False,
        )
        parser.set_defaults(intake_handler=module.execute)
