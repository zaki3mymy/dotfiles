#!/usr/bin/env python3
"""PreToolUse hook: Claude が hook の例外の設定（.claude/hooks.json）を書くのを止める。

ほかの hook は、リポジトリの .claude/hooks.json に書いた例外を許す。
Claude がこのファイルを自分で書けると、止められるたびに例外を足して通れてしまうので、
例外にするかはユーザーが決め、ユーザーが書く。

ブロックするときは exit 2 で理由を stderr に出す（Claude Code が Claude に伝える）。
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

CONFIG_NAME = "hooks.json"
CONFIG_MENTION_RE = re.compile(r"(?<![\w.-])hooks\.json(?![\w.-])")
# 読むだけのコマンド。これ以外のコマンドと同じ行に hooks.json が出てきたら、書き換えるものとみなす
READ_ONLY_COMMANDS = {"cat", "head", "tail", "less", "grep", "rg", "jq", "ls", "wc", "diff"}
READ_ONLY_GIT_SUBCOMMANDS = {"diff", "log", "show", "status", "blame"}
SHELL_SEPARATORS = {"&&", "||", ";", "|", "(", ")", "&"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>"}
MESSAGE = (
    "hook の例外の設定（.claude/hooks.json）を書くのを止めました。"
    "例外にするかはユーザーが決めます。"
    "特別な事情で例外が必要なら、何をなぜ例外にしたいのかをユーザーに説明して、"
    "ユーザーに .claude/hooks.json を書いてもらってください。"
)


def main() -> int:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}

    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = Path(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        blocked = _is_config(path)
    elif tool == "Bash":
        blocked = _writes_config(tool_input.get("command", ""))
    else:
        return 0

    if not blocked:
        return 0
    print(MESSAGE, file=sys.stderr)
    return 2


def _is_config(path: Path) -> bool:
    return path.name == CONFIG_NAME and path.parent.name == ".claude"


def _writes_config(command: str) -> bool:
    if not CONFIG_MENTION_RE.search(command):
        return False
    tokens = _tokens(command)
    if any(token in REDIRECTS or token.startswith(">") for token in tokens):
        return True
    return not all(_is_read_only(segment) for segment in _segments(tokens))


def _tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def _segments(tokens: list[str]) -> list[list[str]]:
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token in SHELL_SEPARATORS:
            segments.append([])
        else:
            segments[-1].append(token)
    return [segment for segment in segments if segment]


def _is_read_only(segment: list[str]) -> bool:
    name = segment[0]
    if name == "git":
        args = iter(segment[1:])
        for arg in args:
            if arg in ("-C", "-c"):
                next(args, None)
            elif not arg.startswith("-"):
                return arg in READ_ONLY_GIT_SUBCOMMANDS
        return False
    return name in READ_ONLY_COMMANDS


if __name__ == "__main__":
    sys.exit(main())
