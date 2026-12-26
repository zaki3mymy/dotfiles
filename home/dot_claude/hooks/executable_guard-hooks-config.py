#!/usr/bin/env python3
"""PreToolUse hook: Claude が hook の例外の設定（.claude/hooks.json）を書くのを止める。

ほかの hook は、リポジトリの .claude/hooks.json に書いた例外を許す。
Claude がこのファイルを自分で書けると、止められるたびに例外を足して通れてしまうので、
例外にするかはユーザーが決め、ユーザーが書く。

Bash では、hooks.json が書き込み先になっているときだけ止める。名前が出てくるだけで止めると、
読むだけのコマンドや、PR の本文・コミットメッセージに名前を書くコマンドまで止まるため。
ただし、インタープリターはどんなファイルでも書けるので、引数やヒアドキュメントに名前が出てきたら止める。

ブロックするときは exit 2 で理由を stderr に出す（Claude Code が Claude に伝える）。
"""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
import sys
from pathlib import Path

CONFIG_NAME = "hooks.json"
CONFIG_DIR_NAME = ".claude"
CONFIG_MENTION_RE = re.compile(r"(?<![\w.-])hooks\.json(?![\w.-])")
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
SHELL_SEPARATORS = {"&&", "||", ";", "|", "(", ")", "&"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>"}
# 引数のファイルをすべて書き換える（消す）コマンド
MODIFYING_COMMANDS = {"tee", "mv", "rm", "touch", "truncate", "shred", "unlink"}
# 最後の引数（コピー先）だけを書き換えるコマンド
COPYING_COMMANDS = {"cp", "install", "ln", "rsync"}
# -i を付けると引数のファイルを書き換えるコマンド
IN_PLACE_COMMANDS = {"sed", "perl"}
# 作業ツリーのファイルを書き換える git のサブコマンド
MODIFYING_GIT_SUBCOMMANDS = {"checkout", "restore", "mv", "rm", "apply"}
# スクリプトでどんなファイルでも書けるコマンド。jq はファイルに書けない（書くにはリダイレクトが要る）ので入れない
INTERPRETERS = {"python", "python3", "node", "ruby", "perl", "bash", "sh", "zsh", "awk"}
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
    return path.name == CONFIG_NAME and path.parent.name == CONFIG_DIR_NAME


def _writes_config(command: str) -> bool:
    rest, heredocs = _split_heredocs(command)
    for segment in _segments(_tokens(rest)):
        if _redirects_to_config(segment) or _command_writes_config(segment, heredocs):
            return True
    return False


def _redirects_to_config(segment: list[str]) -> bool:
    return any(
        token in REDIRECTS and i + 1 < len(segment) and _may_be_config(segment[i + 1])
        for i, token in enumerate(segment)
    )


def _command_writes_config(segment: list[str], heredocs: list[str]) -> bool:
    words = _without_redirects(segment)
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
        # コマンドの前の環境変数の代入（FOO=1 cmd）
        words = words[1:]
    if not words:
        return False
    name = Path(words[0]).name
    args = words[1:]
    files = [a for a in args if not a.startswith("-")]

    if name in INTERPRETERS:
        # スクリプトの中身（-c の文字列やヒアドキュメント）にファイル名が出てくる
        code = [*args, *(heredocs if "<<" in segment else [])]
        if any(CONFIG_MENTION_RE.search(c) for c in code):
            return True
    if name in MODIFYING_COMMANDS:
        return any(_may_be_config(f) for f in files)
    if name in COPYING_COMMANDS and files:
        destination, sources = files[-1], files[:-1]
        if _may_be_config(destination):
            return True
        # .claude/ に、hooks.json になりうる名前のファイルをコピーする
        return Path(destination).name == CONFIG_DIR_NAME and any(
            fnmatch.fnmatch(CONFIG_NAME, Path(s).name) for s in sources
        )
    if name in IN_PLACE_COMMANDS and any(re.match(r"^-[A-Za-z]*i|^--in-place", a) for a in args):
        return any(_may_be_config(f) for f in files)
    if name == "dd":
        return any(a.startswith("of=") and _may_be_config(a[3:]) for a in args)
    if name == "git":
        subcommand = _git_subcommand(args)
        return subcommand in MODIFYING_GIT_SUBCOMMANDS and any(_may_be_config(f) for f in files)
    return False


def _may_be_config(path: str) -> bool:
    """path が hooks.json を指しうるか。ワイルドカードは hooks.json に一致するかで見る。"""
    return fnmatch.fnmatch(CONFIG_NAME, Path(path).name)


def _git_subcommand(args: list[str]) -> str | None:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-C", "-c") else 1
    return args[i] if i < len(args) else None


def _without_redirects(segment: list[str]) -> list[str]:
    words = []
    skip = False
    for i, token in enumerate(segment):
        if skip:
            skip = False
            continue
        if token in REDIRECTS or token in ("<", "<<", "<<-", "<<<"):
            skip = True
            continue
        # 2>/dev/null の 2 のような、リダイレクトの前のファイル記述子
        if token.isdigit() and i + 1 < len(segment) and segment[i + 1] in REDIRECTS:
            continue
        words.append(token)
    return words


def _split_heredocs(command: str) -> tuple[str, list[str]]:
    """ヒアドキュメントの本文を取り出す。本文は書き込み先ではないので、コマンドの解析から外す。"""
    lines = command.split("\n")
    rest: list[str] = []
    bodies: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        rest.append(line)
        i += 1
        for m in HEREDOC_RE.finditer(line):
            body: list[str] = []
            while i < len(lines) and lines[i].strip() != m.group(2):
                body.append(lines[i])
                i += 1
            i += 1
            bodies.append("\n".join(body))
    return "\n".join(rest), bodies


def _tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command.replace("\\\n", " "), posix=True, punctuation_chars=True)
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


if __name__ == "__main__":
    sys.exit(main())
