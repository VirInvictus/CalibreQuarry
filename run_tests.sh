#!/bin/bash
set -euo pipefail

if (( $# > 1 )); then
    printf 'Usage: %s [LIBRARY_OR_METADATA_DB]\n' "$0" >&2
    exit 2
fi

db_path=${1:-${CQUARRY_SMOKE_DB:-}}
if [[ -n "$db_path" && "$db_path" != /* && "$db_path" != '~'* ]]; then
    db_path="$PWD/$db_path"
fi
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
python -m unittest discover -s tests

if [[ -z "$db_path" ]]; then
    printf 'Unit tests passed. Set CQUARRY_SMOKE_DB or pass a library path to run the optional smoke checks.\n'
    exit 0
fi

smoke_dir=$(mktemp -d)
trap 'rm -rf -- "$smoke_dir"' EXIT
cquarry=(python -m cquarry_cli --db "$db_path")

"${cquarry[@]}" --stats --format json --output "$smoke_dir/stats.json"
"${cquarry[@]}" --info --format json --output "$smoke_dir/info.json"
# Redirect stdout so the empty-library case can succeed without an output file.
"${cquarry[@]}" --search "" --limit 1 --format json --quiet > "$smoke_dir/search.json"
book_id=$(python - "$smoke_dir/search.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    data = stream.read().strip()
books = json.loads(data) if data else []
if books:
    print(books[0]["id"])
PY
)
if [[ -n "$book_id" ]]; then
    "${cquarry[@]}" --book "$book_id" --format json --output "$smoke_dir/book.json"
fi
printf 'Unit tests and read-only smoke checks passed.\n'
