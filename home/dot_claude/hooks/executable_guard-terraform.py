#!/usr/bin/env python3
"""PreToolUse hook: Terraform の書き方で、レビューで何度も直してきたものを止める。

- -chdir を付けない terraform のサブコマンド（リポジトリ直下でも -chdir=. と書く）
- cd してから tflint を実行する書き方（--chdir を使う）
- main.tf などの決まった名前以外の .tf ファイルを新しく作ること（main.tf にまとめる）

コマンドの書き方は、ドキュメント（Markdown など）以外のファイルと、Claude が実行するコマンドで見る。

ブロックするときは exit 2 で理由を stderr に出す（Claude Code が Claude に伝える）。
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

STANDARD_TF_FILES = {
    "main.tf",
    "variables.tf",
    "outputs.tf",
    "versions.tf",
    "providers.tf",
    "backend.tf",
    # リソースのアドレスの変更・取り込み・state から外すための一時的なブロック。
    # 作業が終わったらファイルごと消せるように、ほかのファイルと分ける
    "moved.tf",
    "imports.tf",
    "removed.tf",
}
# 決まった名前以外にも作ってよい .tf のパターン（正規表現）を、書き込み先のリポジトリの
# .claude/hooks.json に {"extra_tf_file_patterns": ["^repo_.*\\.tf$"]} のように書く。
# 例外にするリポジトリの名前をここに書くと、公開しているこのリポジトリから名前が漏れるので、リポジトリ側に置く
CONFIG_KEY_EXTRA_TF = "extra_tf_file_patterns"
# 作業ディレクトリによって結果が変わるサブコマンド（version や -help は対象外）
TF_SUBCOMMANDS = (
    "init|plan|apply|destroy|validate|fmt|output|import|state|show|console|refresh|"
    "workspace|providers|graph|taint|untaint|force-unlock|get|test|login|logout|metadata|modules"
)
# -chdir を付けずにサブコマンドまで書いた terraform の呼び出し。同じ行の前の部分と、
# 直前にある cd だけの行も含めて取り、cd 先を書き換えただけの変更も「新しい書き方」として扱う
TF_WITHOUT_CHDIR_RE = re.compile(
    r"^(?:[ \t]*cd\s+[^\s;&|]+[ \t]*\n(?:(?![ \t]*cd\s)[^\n]*\n){0,5}?)?"
    r"[^\n]*?(?<![\w./-])terraform(?:[ \t]+(?!-chdir)-\S+)*[ \t]+(?:"
    + TF_SUBCOMMANDS
    + r")(?![\w-])",
    re.MULTILINE,
)
# cd のあとに tflint を実行している箇所。行をまたぐのは、ワークフローの run: のように
# cd だけの行が後続の行に効く場合に限る（Makefile のように 1 行ずつ別のシェルで動くものを拾わない）
CD_THEN_TFLINT_RE = re.compile(
    r"(?<![\w-])cd\s+[^\s;&|]+\s*(?:&&|;)[^\n]*?(?<![\w-])tflint(?![\w-])"
    r"|^[ \t]*cd\s+[^\s;&|]+[ \t]*\n(?:(?![ \t]*cd\s)[^\n]*\n){0,5}?"
    r"[^\n]*?(?<![\w-])tflint(?![\w-])",
    re.MULTILINE,
)
# ドキュメントは、説明の文章に「terraform plan の結果」のように書くことがあり、
# コマンドとの見分けがつかないので、コマンドの書き方を見ない
DOC_SUFFIXES = {".md", ".markdown", ".mdx", ".rst", ".adoc", ".txt"}
SHELL_SEPARATORS = {"&&", "||", ";", "|", "(", ")", "&"}
TF_WITHOUT_CHDIR_MESSAGE = (
    "-chdir を付けない terraform のサブコマンドを止めました。"
    "cd せずに terraform -chdir=<dir> <subcommand> と書いてください"
    "（リポジトリ直下なら -chdir=.）。sh -c で包む必要もなくなります。"
    "出力したファイルを後続で使うなら、出力先のパスか後続の処理のほうを合わせてください。"
)
CD_THEN_TFLINT_MESSAGE = (
    "cd してから tflint を実行する書き方を止めました。"
    "ディレクトリは tflint --chdir=<dir> で指定してください。"
)


def main() -> int:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    cwd = Path(data.get("cwd") or ".")

    if tool in ("Write", "Edit", "MultiEdit"):
        path = _resolve(cwd, tool_input.get("file_path") or "")
        new, old = _new_and_old(tool, tool_input, path)
        problems = [] if path.suffix.lower() in DOC_SUFFIXES else _check_commands(new, old)
        if tool == "Write":
            problems += _check_new_tf_files([path])
    elif tool == "Bash":
        command = tool_input.get("command", "")
        problems = _check_bash_commands(command)
        problems += _check_new_tf_files(_bash_created_files(command, cwd))
    else:
        return 0

    if not problems:
        return 0
    print("\n".join(problems), file=sys.stderr)
    return 2


def _check_commands(new: str, old: str) -> list[str]:
    problems = []
    if _added_matches(TF_WITHOUT_CHDIR_RE, new, old):
        problems.append(TF_WITHOUT_CHDIR_MESSAGE)
    if _added_matches(CD_THEN_TFLINT_RE, new, old):
        problems.append(CD_THEN_TFLINT_MESSAGE)
    return problems


def _check_bash_commands(command: str) -> list[str]:
    """Claude が自分で実行するコマンドも、ファイルに書くのと同じ書き方にさせる。

    コミットメッセージやヒアドキュメントの本文に terraform plan と書くのは止めたくないので、
    正規表現ではなく、コマンドとして実行される位置の terraform だけを見る。
    """
    problems = []
    if any(_runs_terraform_without_chdir(tokens, i) for tokens, i in _terraform_positions(command)):
        problems.append(TF_WITHOUT_CHDIR_MESSAGE)
    if CD_THEN_TFLINT_RE.search(command):
        problems.append(CD_THEN_TFLINT_MESSAGE)
    return problems


def _added_matches(pattern: re.Pattern[str], new: str, old: str) -> list[str]:
    """new にあって old にない書き方。

    既にある書き方まで止めると、その近くを直すだけで書けなくなるので、増えた分だけ見る。
    件数ではなく書き方そのものを比べるので、cd 先を書き換えただけの変更も止める。
    """
    remaining = _matches(pattern, old)
    added = []
    for match in _matches(pattern, new):
        if match in remaining:
            remaining.remove(match)
        else:
            added.append(match)
    return added


def _matches(pattern: re.Pattern[str], text: str) -> list[str]:
    # 行末の \ で続けた行も 1 つのコマンドとして見る
    return [m.group(0) for m in pattern.finditer(re.sub(r"\\\n", " ", text))]


def _terraform_positions(command: str) -> list[tuple[list[str], int]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    return [(tokens, i) for i, token in enumerate(tokens) if token == "terraform"]


def _runs_terraform_without_chdir(tokens: list[str], i: int) -> bool:
    if i > 0 and tokens[i - 1] not in SHELL_SEPARATORS:
        return False
    j = i + 1
    while j < len(tokens) and tokens[j].startswith("-"):
        if tokens[j].startswith("-chdir"):
            return False
        j += 1
    return j < len(tokens) and re.fullmatch(TF_SUBCOMMANDS, tokens[j]) is not None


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
            f"（新しく作ってよいのは {', '.join(sorted(STANDARD_TF_FILES))} だけです）。\n"
            "特別な事情でファイルを分ける必要があるなら、その理由をユーザーに説明して判断を"
            "仰いでください。"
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
