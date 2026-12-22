"""BibTeX catalog rendering from cquarry's public export rows."""

from cquarry.helpers import SENTINEL_DATE_PREFIXES, strip_html

from cquarry_cli.output import open_output

_LATEX_ESCAPES = str.maketrans(
    {
        "\\": r"\textbackslash{}",
        "{": r"\{",
        "}": r"\}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
        # strip_html keeps literal angle brackets since cquarry 2.17.2
        # (issue #195); OT1 fonts render a bare < or > as an inverted
        # exclamation/question mark, so both ride math mode.
        "<": r"$<$",
        ">": r"$>$",
    }
)


def _escape(value: str) -> str:
    return " ".join(value.split()).translate(_LATEX_ESCAPES)


def write_bibtex(db, ids: list[int], output: str) -> None:
    rows = db.export_rows(
        ids=set(ids), include_comments=True, include_composites=True, include_paths=True
    )
    by_id = {row["id"]: row for row in rows}
    with open_output(output, db.db_path) as (stream, _):
        for bid in ids:
            row = by_id[bid]
            values = {
                "title": row["title"],
                "publisher": row["publisher"],
                "series": row["series"],
                "isbn": (row.get("identifiers") or {}).get("isbn"),
                "keywords": ", ".join(row["tags"] or ()),
                "abstract": strip_html(row["comments"] or ""),
            }
            year = (row["pubdate"] or "")[:4]
            # #309: Calibre's unset-pubdate sentinels (0101/0100) are not
            # years; int("0101") > 1 used to let them through as
            # year = {0101}.
            if (
                year.isdigit()
                and int(year) > 1
                and not (row["pubdate"] or "").startswith(SENTINEL_DATE_PREFIXES)
            ):
                values["year"] = year
            print(f"@book{{calibre{bid},", file=stream)
            if row["authors"]:
                authors = " and ".join(
                    "{" + _escape(name) + "}" for name in row["authors"]
                )
                print(f"  author = {{{authors}}},", file=stream)
            for field, value in values.items():
                if value:
                    print(f"  {field} = {{{_escape(str(value))}}},", file=stream)
            print("}\n", file=stream)
