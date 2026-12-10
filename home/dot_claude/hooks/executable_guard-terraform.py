#!/usr/bin/env python3
"""PreToolUse hook: Terraform の書き方で、レビューで何度も直してきたものを止める。

- cd してから terraform / tflint を実行する書き方（-chdir / --chdir を使う）
- main.tf などの決まった名前以外の .tf ファイルを新しく作ること（main.tf にまとめる）

ブロックするときは exit 2 で理由を stderr に出す（Claude Code が Claude に伝える）。
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

STANDARD_TF_FILES = {"main.tf", "variables.tf", "outputs.tf", "versions.tf", "providers.tf"}
# 決まった名前以外にも作ってよい .tf のパターン（正規表現）を、書き込み先のリポジトリの
# .claude/hooks.json に {"extra_tf_file_patterns": ["^repo_.*\\.tf$"]} のように書く。
# 例外にするリポジトリの名前をここに書くと、公開しているこのリポジトリから名前が漏れるので、リポジトリ側に置く
CONFIG_KEY_EXTRA_TF = "extra_tf_file_patterns"
# cd のあとに terraform / tflint を実行している箇所。行をまたぐのは、ワークフローの run: のように
# cd だけの行が後続の行に効く場合に限る（Makefile のように 1 行ずつ別のシェルで動くものを拾わない）
CD_THEN_TF_RE = re.compile(
    r"(?<![\w-])cd\s+[^\s;&|]+\s*(?:&&|;)[^\n]*?(?<![\w-])(?:terraform|tflint)(?![\w-])"
    r"|^[ \t]*cd\s+[^\s;&|]+[ \t]*\n(?:(?![ \t]*cd\s)[^\n]*\n){0,5}?"
    r"[^\n]*?(?<![\w-])(?:terraform|tflint)(?![\w-])",
    re.MULTILINE,
)


def main() -> int:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    cwd = Path(data.get("cwd") or ".")

    if tool in ("Write", "Edit", "MultiEdit"):
        path = _resolve(cwd, tool_input.get("file_path") or "")
        new, old = _new_and_old(tool, tool_input, path)
        problems = _check_cd(new, old)
        if tool == "Write":
            problems += _check_new_tf_files([path])
    elif tool == "Bash":
        problems = _check_new_tf_files(_bash_created_files(tool_input.get("command", ""), cwd))
    else:
        return 0

    if not problems:
        return 0
    print("\n".join(problems), file=sys.stderr)
    return 2


def _check_cd(new: str, old: str) -> list[str]:
    # 既にある書き方まで止めると、その近くを直すだけで書けなくなるので、増えた分だけ見る
    if len(CD_THEN_TF_RE.findall(new)) <= len(CD_THEN_TF_RE.findall(old)):
        return []
    message = (
        "cd してから terraform / tflint を実行する書き方を止めました。"
        "ディレクトリは terraform -chdir=<dir> や tflint --chdir=<dir> で指定してください。"
        "sh -c で包む必要もなくなります。"
        "出力したファイルを後続で使うなら、出力先のパスか後続の処理のほうを合わせてください。"
    )
    return [message]


def _check_new_tf_files(paths: list[Path]) -> list[str]:
    problems = []
    for path in paths:
        if path.suffix != ".tf" or path.exists() or path.name in STANDARD_TF_FILES:
            continue
        patterns = _repo_config(path.parent).get(CONFIG_KEY_EXTRA_TF) or []
        if any(re.search(pattern, path.name) for pattern in patterns):
            continue
        problems.append(
            f"{path.name} を新しく作るのを止めました。"
            "Terraform のリソースは用途ごとにファイルを分けず main.tf に書いてください"
            f"（新しく作ってよいのは {', '.join(sorted(STANDARD_TF_FILES))} だけです）。"
        )
    return problems


def _new_and_old(tool: str, tool_input: dict, path: Path) -> tuple[str, str]:
    if tool == "Write":
        return tool_input.get("content", ""), _read(path)
    if tool == "Edit":
        return tool_input.get("new_string", ""), tool_input.get("old_string", "")
    edits = tool_input.get("edits") or []
    return (
        "\n".join(e.get("new_string", "") for e in edits),
        "\n".join(e.get("old_string", "") for e in edits),
    )


def _bash_created_files(command: str, cwd: Path) -> list[Path]:
    """Bash で新しく作られうるファイル（リダイレクト先、touch、cp / mv の行き先）。"""
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        tokens = command.split()
    files = []
    for i, token in enumerate(tokens):
        prev = tokens[i - 1] if i > 0 else ""
        if prev in (">", ">>") or prev == "touch":
            files.append(token)
        elif token.startswith(">") and len(token) > 1:
            files.append(token.lstrip(">"))
        elif prev not in ("cp", "mv") and _is_last_arg_of(tokens, i, ("cp", "mv", "touch")):
            files.append(token)
    return [_resolve(cwd, f) for f in files if f.endswith(".tf")]


def _is_last_arg_of(tokens: list[str], i: int, commands: tuple[str, ...]) -> bool:
    separators = {"&&", "||", ";", "|"}
    if i + 1 < len(tokens) and tokens[i + 1] not in separators:
        return False
    j = i - 1
    while j >= 0 and tokens[j] not in separators:
        if tokens[j] in commands:
            return True
        j -= 1
    return False


def _resolve(cwd: Path, path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else cwd / p


def _repo_config(directory: Path) -> dict:
    """書き込み先のリポジトリの .claude/hooks.json を読む（なければ空）。"""
    while not directory.exists() and directory != directory.parent:
        directory = directory.parent
    try:
        top = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        config = json.loads((Path(top) / ".claude" / "hooks.json").read_text())
    except (subprocess.CalledProcessError, FileNotFoundError, OSError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


if __name__ == "__main__":
    sys.exit(main())
