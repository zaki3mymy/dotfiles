#!/usr/bin/env python3
"""PreToolUse hook: 書き込み先とは別のリポジトリへの言及を止める。

owner を付けた形に加えて、ハイフンかアンダースコアを含む自分のリポジトリの名前は
名前だけで書いても止める。

ブロックするときは exit 2 で理由を stderr に出す（Claude Code が Claude に伝える）。
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

OWNERS = ("zaki3mymy",)
# users/<owner>/ や orgs/<owner>/ の後ろは API のリソース名（repos、events など）でリポジトリ名ではない
REF_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?<!users/)(?<!orgs/)(?:"
    + "|".join(map(re.escape, OWNERS))
    + r")/([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
# 再利用ワークフローやアクションの呼び出しは、名前を書かないと動かないので許す
USES_LINE_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*\S+/", re.IGNORECASE)
# コマンドの引数としてリポジトリを指す（API のパス、clone の URL など）だけのトークン
ADDRESS_RE = re.compile(
    r"(?:https://github\.com/|git@github\.com:|(?:https://api\.github\.com/)?repos/)?"
    r"(?:" + "|".join(map(re.escape, OWNERS)) + r")/[A-Za-z0-9._-]+(?:[/#?]\S*)?",
    re.IGNORECASE,
)
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
# 中身をファイルから読むオプション（PR の本文、コミットメッセージなど）
FILE_OPTIONS = ("--input", "--body-file", "--file", "-F")
# 値がそのまま公開される文章になるオプション（コミットメッセージ、PR のタイトルや本文など）
PROSE_OPTIONS = ("-m", "--message", "--body", "-b", "--title", "-t")
PROSE_FIELD_RE = re.compile(r"^(?:body|title|message|description)=", re.IGNORECASE)
FIELD_OPTIONS = ("-f", "-F", "--field", "--raw-field")
# 書き込み先のリポジトリに置く設定。すべてのリポジトリを管理するリポジトリのように、
# 名前を書くのが仕事のリポジトリでは {"allow_bare_repo_names": true} にする。
# 例外にするリポジトリの名前をこのスクリプトに書くと、それ自体が名前の漏洩になるので、リポジトリ側に置く
CONFIG_KEY_ALLOW_BARE = "allow_bare_repo_names"
# ファイルの編集では使えない書き方なので、Bash を止めたときだけ伝える
BASH_HINT = (
    "\n別のリポジトリを読み取りや操作の対象として指定するだけなら、"
    "変数に入れたり文字列に埋め込んだりせず、"
    "`gh api repos/<owner>/<リポジトリ名>/pulls` のようにコマンドの引数に直接書けば通ります。"
)
REPO_CACHE = Path.home() / ".cache" / "claude-hooks" / "repo-names.json"
REPO_CACHE_TTL_SECONDS = 24 * 60 * 60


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
        "必要なら「アカウント側で設定する」「SSM のパラメータから読む」のように、"
        "このリポジトリから見えるインターフェースだけを書いてください。"
        "（ワークフローの uses: の行は許可しています）\n"
        "特別な事情で、このリポジトリでは別のリポジトリの名前を書く必要があるなら、"
        "その理由をユーザーに説明して判断を仰いでください。" + (BASH_HINT if tool == "Bash" else ""),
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
    return _added_refs(new, old, {repo}) | _added_bare_refs(new, old, repo, path.parent)


def _check_bash(command: str, cwd: str) -> set[str]:
    repo = _repo_name(Path(cwd))
    allowed = {name for name in [repo] if name}
    rest, bodies = _split_heredocs(command)
    texts = list(bodies)
    # 名前だけの言及は、パスやコマンドの引数にも普通に出てくるので、公開される文章だけを見る
    prose = list(bodies)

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
            content = _read(Path(cwd) / path)
            texts.append(content)
            prose.append(content)
        elif _is_prose_value(tokens, i):
            prose.append(token)

    found = _added_refs("\n".join(texts), "", allowed)
    if repo is not None:
        found |= _added_bare_refs("\n".join(prose), "", repo, Path(cwd))
    return found


def _added_refs(new: str, old: str, allowed: set[str]) -> set[str]:
    old_counts = _ref_counts(old)
    return {
        name
        for name, count in _ref_counts(new).items()
        if name not in allowed and count > old_counts.get(name, 0)
    }


def _added_bare_refs(new: str, old: str, repo: str, directory: Path) -> set[str]:
    """owner を付けずに名前だけで書いた、別のリポジトリへの言及を見つける。

    actions や dotfiles のような一般的な語は文章に普通に出てくるので、
    ハイフンかアンダースコアを含む名前だけを対象にする。
    """
    if _repo_config(directory).get(CONFIG_KEY_ALLOW_BARE) is True:
        return set()
    names = [n for n in _owned_repo_names() if n != repo and re.search(r"[-_]", n)]
    found = set()
    for name in names:
        pattern = _bare_name_re(name)
        if _count_outside_uses(pattern, new) > _count_outside_uses(pattern, old):
            found.add(name)
    return found


def _bare_name_re(name: str) -> re.Pattern[str]:
    # ハイフンの名前とアンダースコアの名前（Python のパッケージ名など）を同じものとして扱う
    body = "[-_]".join(map(re.escape, re.split(r"[-_]", name)))
    return re.compile(r"(?<![A-Za-z0-9_-])" + body + r"(?![A-Za-z0-9_-])", re.IGNORECASE)


def _count_outside_uses(pattern: re.Pattern[str], text: str) -> int:
    return sum(
        len(pattern.findall(line)) for line in text.splitlines() if not USES_LINE_RE.match(line)
    )


def _owned_repo_names() -> list[str]:
    """自分のリポジトリの名前を GitHub から取る。

    フックは呼ばれるたびに走るので、一覧は 1 日キャッシュする。
    取れなかったときは古いキャッシュを使い、それもなければ名前だけの検知をしない。
    """
    cached = _read_cache()
    if cached is not None and time.time() - cached[0] < REPO_CACHE_TTL_SECONDS:
        return cached[1]
    names = _fetch_repo_names()
    if names is None:
        return cached[1] if cached is not None else []
    try:
        REPO_CACHE.parent.mkdir(parents=True, exist_ok=True)
        REPO_CACHE.write_text(json.dumps({"fetched_at": time.time(), "names": names}))
    except OSError:
        pass
    return names


def _read_cache() -> tuple[float, list[str]] | None:
    try:
        data = json.loads(REPO_CACHE.read_text())
        return float(data["fetched_at"]), [str(n).lower() for n in data["names"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _fetch_repo_names() -> list[str] | None:
    names: list[str] = []
    # user/repos でないと非公開のリポジトリが取れない。非公開の名前こそ漏らしたくない
    for page in range(1, 11):
        try:
            out = subprocess.run(
                [
                    "gh",
                    "api",
                    f"user/repos?affiliation=owner&per_page=100&page={page}",
                    "--jq",
                    ".[].full_name",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            ).stdout
        except (subprocess.SubprocessError, FileNotFoundError):
            return None
        page_names = [line for line in out.splitlines() if line]
        names += [
            full.split("/", 1)[1].lower()
            for full in page_names
            if full.split("/", 1)[0].lower() in OWNERS
        ]
        if len(page_names) < 100:
            return names
    return names


def _is_prose_value(tokens: list[str], i: int) -> bool:
    token = tokens[i]
    prev = tokens[i - 1] if i > 0 else ""
    if prev in PROSE_OPTIONS:
        return True
    if any(token.startswith(opt + "=") for opt in PROSE_OPTIONS if opt.startswith("--")):
        return True
    return prev in FIELD_OPTIONS and bool(PROSE_FIELD_RE.match(token))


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
