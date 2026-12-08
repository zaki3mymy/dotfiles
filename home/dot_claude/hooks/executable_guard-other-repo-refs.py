#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# ///
"""PreToolUse hook: 書き込み先とは別のリポジトリへの言及を止める。

ブロックするときは exit 2 で理由を stderr に出す（Claude Code が Claude に伝える）。
"""

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

OWNERS = ("zaki3mymy",)
REF_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:" + "|".join(map(re.escape, OWNERS)) + r")/([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
# 再利用ワークフローやアクションの呼び出しは、名前を書かないと動かないので許す
USES_LINE_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*\S+/", re.IGNORECASE)
# コマンドの引数としてリポジトリを指す（API のパス、clone の URL など）だけのトークン
ADDRESS_RE = re.compile(
    r"(?:https://github\.com/|git@github\.com:|repos/)?"
    r"(?:" + "|".join(map(re.escape, OWNERS)) + r")/[A-Za-z0-9._-]+(?:[/#?]\S*)?",
    re.IGNORECASE,
)
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
# 中身をファイルから読むオプション（PR の本文、コミットメッセージなど）
FILE_OPTIONS = ("--input", "--body-file", "--file", "-F")


def main() -> int:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    cwd = data.get("cwd") or "."

    if tool == "Bash":
        found = _check_bash(tool_input.get("command", ""), cwd)
    elif tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        found = _check_file_tool(tool, tool_input)
    else:
        return 0

    if not found:
        return 0
    names = ", ".join(sorted(found))
    print(
        f"書き込み先とは別のリポジトリへの言及があるので止めました: {names}\n"
        "公開リポジトリから非公開のリポジトリの情報が漏れないように、"
        "別のリポジトリの名前やリンクは書かないでください。"
        "必要なら「アカウント側で設定する」のように、名前を出さずに書いてください。"
        "（ワークフローの uses: の行は許可しています）",
        file=sys.stderr,
    )
    return 2


def _check_file_tool(tool: str, tool_input: dict) -> set[str]:
    path = Path(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
    repo = _repo_name(path.parent)
    if repo is None:
        # git 管理外（一時ファイルなど）はそのままでは公開されない
        return set()

    if tool == "Write":
        new, old = tool_input.get("content", ""), _read(path)
    elif tool == "Edit":
        new, old = tool_input.get("new_string", ""), tool_input.get("old_string", "")
    elif tool == "MultiEdit":
        edits = tool_input.get("edits") or []
        new = "\n".join(e.get("new_string", "") for e in edits)
        old = "\n".join(e.get("old_string", "") for e in edits)
    else:
        new, old = tool_input.get("new_source", ""), ""

    # 既にある言及まで止めると、その近くを直すだけで書けなくなるので、増えた分だけ見る
    return _added_refs(new, old, {repo})


def _check_bash(command: str, cwd: str) -> set[str]:
    allowed = {name for name in [_repo_name(Path(cwd))] if name}
    rest, bodies = _split_heredocs(command)
    texts = list(bodies)

    try:
        tokens = shlex.split(rest)
    except ValueError:
        tokens = rest.split()

    for i, token in enumerate(tokens):
        if ADDRESS_RE.fullmatch(token):
            # 操作の対象として指定したリポジトリについて書くのは問題ない
            allowed.update(m.group(1).lower() for m in REF_RE.finditer(token))
            continue
        texts.append(token)
        path = _option_file(tokens, i)
        if path is not None:
            texts.append(_read(Path(cwd) / path))

    return _added_refs("\n".join(texts), "", allowed)


def _added_refs(new: str, old: str, allowed: set[str]) -> set[str]:
    old_counts = _ref_counts(old)
    return {
        name
        for name, count in _ref_counts(new).items()
        if name not in allowed and count > old_counts.get(name, 0)
    }


def _ref_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in text.splitlines():
        if USES_LINE_RE.match(line):
            continue
        for m in REF_RE.finditer(line):
            name = m.group(1).lower().rstrip(".")
            name = name.removesuffix(".git")
            counts[name] = counts.get(name, 0) + 1
    return counts


def _split_heredocs(command: str) -> tuple[str, list[str]]:
    """ヒアドキュメントの本文を取り出す。

    shlex に通すと本文が単語ごとのトークンになり、リポジトリを指すだけのトークンと
    見分けられなくなるので、本文は丸ごと文章として扱う。
    """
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


def _option_file(tokens: list[str], i: int) -> str | None:
    token = tokens[i]
    if token.startswith("@") and i > 0 and tokens[i - 1] in ("-F", "--field"):
        return token[1:]
    if "=@" in token and i > 0 and tokens[i - 1] in ("-F", "--field"):
        return token.split("=@", 1)[1]
    if i > 0 and tokens[i - 1] in FILE_OPTIONS and "=" not in token:
        return token
    return None


def _repo_name(directory: Path) -> str | None:
    while not directory.exists() and directory != directory.parent:
        directory = directory.parent
    try:
        url = subprocess.run(
            ["git", "-C", str(directory), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        try:
            subprocess.run(
                ["git", "-C", str(directory), "rev-parse", "--git-dir"],
                capture_output=True,
                check=True,
            )
        except (subprocess.CalledProcessError, FileNotFoundError):
            return None
        return ""
    return url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].rsplit(":", 1)[-1].lower()


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


if __name__ == "__main__":
    sys.exit(main())
