"""``run completion``: shell completions made from the parser (#525).

Every script is the same three parts: a table of the commands and flags, one
awk program that answers "what fits here", and a few lines that hand the answer
to the shell. Pressing Tab runs awk and never cquarry, so it opens no library."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator

from cquarry_cli import helpcli
from cquarry_cli.modes.audit import CHECK_CATALOG

SHELLS = ("bash", "zsh", "fish")
_WIDTH = 90

#: Reads the table on stdin and the typed words as arguments, the unfinished one
#: last. Prints "word TAB description" lines, or one "FILES" line.
_AWK = r"""
function has(want,   i) {
  for (i = 1; i <= n; i++) if (at[i] == path && name[i] == want) return i
  return 0
}
BEGIN {
  FS = "\t"
  while ((getline line < "-") > 0) {
    n++; split(line, f, "\t")
    at[n] = f[1]; name[n] = f[2]; takes[n] = f[3]; values[n] = f[4]; text[n] = f[5]
  }
  path = "-"; cur = ARGV[ARGC - 1]
  for (a = 1; a < ARGC - 1; a++) {
    word = ARGV[a]
    if (word == "=" && left) continue
    if (left) { left--; continue }
    maybe = 0
    if (i = has(word)) {
      if (takes[i] == "sub") path = (path == "-" ? word : path " " word)
      else if (takes[i] == "some") maybe = i
      else { left = takes[i] + 0; opt = i }
    }
  }
  if (left || maybe) {
    i = left ? opt : maybe
    if (cur == "=") cur = ""
    count = split(values[i], one, " ")
    for (v = 1; v <= count; v++) if (index(one[v], cur) == 1) print one[v] "\t"
    if (left) { if (!count) print "FILES"; exit }
  }
  if (match(cur, /^--[^=]+=/)) {
    stem = substr(cur, 1, RLENGTH); rest = substr(cur, RLENGTH + 1)
    if (i = has(substr(stem, 1, RLENGTH - 1))) {
      count = split(values[i], one, " ")
      for (v = 1; v <= count; v++) if (index(one[v], rest) == 1) print stem one[v] "\t"
    }
    exit
  }
  for (i = 1; i <= n; i++) {
    if (at[i] != path) continue
    fixed = (takes[i] == "sub" || takes[i] == "word")
    if (fixed) closed = 1
    if (index(name[i], cur) == 1 && (fixed || cur ~ /^-/)) print name[i] "\t" text[i]
  }
  if (!closed && cur !~ /^-/) print "FILES"
}
"""

_BASH = r"""# bash completion for cquarry, made by `cquarry run completion bash`.
_cquarry() {
  local line cur="${COMP_WORDS[COMP_CWORD]}"
  COMPREPLY=()
  while IFS= read -r line; do
    # No reply at all makes bash offer file names.
    [ "$line" = FILES ] || COMPREPLY+=("${line%%$'\t'*}")
  done < <(_cquarry_table | awk "$_cquarry_awk" "${COMP_WORDS[@]:1:COMP_CWORD-1}" "$cur")
}
complete -o default -F _cquarry cquarry
"""

_ZSH = r"""#compdef cquarry
# zsh completion for cquarry, made by `cquarry run completion zsh`.
_cquarry() {
  local line files
  local -a found
  while IFS= read -r line; do
    if [[ $line == FILES ]]; then files=1; continue; fi
    found+=("${${line%%$'\t'*}//:/\\:}:${line#*$'\t'}")
  done < <(_cquarry_table | awk "$_cquarry_awk" "${(@)words[2,CURRENT-1]}" "${words[CURRENT]}")
  (( $#found )) && _describe -V cquarry found
  (( files )) && _files
}
if [[ $funcstack[1] == _cquarry ]]; then
  _cquarry "$@"
else
  compdef _cquarry cquarry
fi
"""

_FISH = r"""# fish completion for cquarry, made by `cquarry run completion fish`.
function _cquarry_complete
  set -l words (commandline -opc)
  set -l cur (commandline -ct)
  for line in (_cquarry_table | awk $_cquarry_awk $words[2..-1] "$cur")
    if test "$line" = FILES
      __fish_complete_path "$cur"
    else
      printf '%s\n' $line
    end
  end
end
complete -c cquarry -f -a '(_cquarry_complete)'
"""


def _takes(action: argparse.Action) -> str:
    """How many words follow the flag: a number, or ``some`` when it varies."""
    if action.nargs is None:
        return "1"
    if isinstance(action.nargs, int):
        return str(action.nargs)
    return "1" if action.nargs == "+" else "some"


def _describe(parser: argparse.ArgumentParser, action: argparse.Action) -> str:
    if not action.help:
        return ""
    text = " ".join(parser._get_formatter()._expand_help(action).split())
    if len(text) > _WIDTH:
        text = text[:_WIDTH].rsplit(" ", 1)[0] + "..."
    return text


def _values(action: argparse.Action) -> list[str]:
    known = {"check": CHECK_CATALOG, "help": helpcli.TOPICS}
    return [str(v) for v in action.choices or known.get(action.dest, ())]


def _rows(parser: argparse.ArgumentParser, path: str = "") -> Iterator[tuple]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            about = {a.dest: a.help or "" for a in action._choices_actions}
            for name, child in action.choices.items():
                text = " ".join(about.get(name, "").split())
                yield path or "-", name, "sub", "", text
                yield from _rows(child, f"{path} {name}".strip())
        elif action.help == argparse.SUPPRESS:
            continue
        elif action.option_strings:
            values = _values(action) if action.dest != "help" or not path else []
            takes = "some" if action.dest == "help" and values else _takes(action)
            for flag in action.option_strings:
                yield (
                    *(path or "-", flag, takes, " ".join(values)),
                    _describe(parser, action),
                )
        else:
            for value in _values(action):
                yield path or "-", value, "word", "", ""


def table(parser: argparse.ArgumentParser) -> str:
    """One line per command and flag: where it fits, its name, what follows it,
    the values it takes and what it does."""
    return "\n".join("\t".join(row) for row in _rows(parser))


def _quoted(text: str, shell: str) -> str:
    if shell == "fish":
        return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"
    return "'" + text.replace("'", "'\\''") + "'"


def script(shell: str, parser: argparse.ArgumentParser) -> str:
    data, awk = _quoted(table(parser), shell), _quoted(_AWK.strip(), shell)
    if shell == "fish":
        parts = f"function _cquarry_table\n  printf '%s\\n' {data}\nend\n"
        return f"{_FISH}\nset -g _cquarry_awk {awk}\n\n{parts}"
    parts = f"_cquarry_awk={awk}\n\n_cquarry_table() {{\n  printf '%s\\n' {data}\n}}\n"
    head, body = (_ZSH if shell == "zsh" else _BASH).split("_cquarry() {", 1)
    return f"{head}{parts}\n_cquarry() {{{body}"


def run_completion(args) -> int:
    if getattr(args, "format", None) == "json":
        print("ERROR: run completion prints a script, not JSON.", file=sys.stderr)
        return 2
    print(script(args.shell, helpcli._parser()), end="")
    return 0
