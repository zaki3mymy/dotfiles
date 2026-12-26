#!/usr/bin/env python3
"""PreToolUse / PostToolUse hook: 書き込み先とは別の、非公開のリポジトリの名前を書かせない。

非公開のリポジトリの名前は、別のリポジトリに書くと、そのリポジトリを読める人に漏れる。
そこで、次の場面で、自分の非公開のリポジトリの名前が増えていたら Claude に伝える。

- git 管理下のファイルを Write / Edit などで書くとき（止める）
- git commit したあと（まだ push していないコミットのメッセージと増えた行。push する前に直すよう伝える）
- git push するとき（commit のときと同じものを見て止める）
- gh で PR・Issue・コメントなどを投稿するとき（タイトルと本文を見て止める）

公開されている名前は漏れても困らないので検出しない。
別のディレクトリやリポジトリを見る・操作するだけのコマンドは、何も書かないので検査しない。

止めるときは exit 2 で理由を stderr に出す（Claude Code が Claude に伝える）。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

OWNERS = ("zaki3mymy",)
# users/<owner>/ や orgs/<owner>/ の後ろは API のリソース名（repos、events など）でリポジトリ名ではない
OWNER_QUALIFIED_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?<!users/)(?<!orgs/)(?:"
    + "|".join(map(re.escape, OWNERS))
    + r")/([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
SHELL_SEPARATORS = {"&&", "||", ";", "|", "&", "(", ")"}
# 値を取る git の全体オプション。サブコマンドの位置を見つけるときに値を読み飛ばす
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
# GitHub に文章を投稿する gh のサブコマンド
GH_POST_COMMANDS = {
    ("pr", "create"),
    ("pr", "edit"),
    ("pr", "comment"),
    ("pr", "review"),
    ("issue", "create"),
    ("issue", "edit"),
    ("issue", "comment"),
    ("release", "create"),
    ("release", "edit"),
}
PROSE_OPTIONS = {"--title", "-t", "--body", "-b", "--notes", "-n"}
PROSE_FILE_OPTIONS = {"--body-file", "--notes-file", "-F", "--input"}
GH_API_FIELD_OPTIONS = {"-f", "-F", "--field", "--raw-field"}
GH_API_PROSE_FIELDS = {"title", "body", "message", "description"}
# 書き込み先のリポジトリに置く設定。すべてのリポジトリを管理するリポジトリのように、
# 名前を書くのが仕事のリポジトリでは {"allow_bare_repo_names": true} にする。
# 例外にするリポジトリの名前をこのスクリプトに書くと、それ自体が名前の漏洩になるので、リポジトリ側に置く
CONFIG_KEY_ALLOW_BARE = "allow_bare_repo_names"
PRIVATE_REPO_CACHE = Path.home() / ".cache" / "claude-hooks" / "private-repo-names.json"
PRIVATE_REPO_CACHE_TTL_SECONDS = 24 * 60 * 60
GUIDE = (
    "非公開のリポジトリの名前が漏れないように、別の非公開のリポジトリの名前やリンクは書かないでください。"
    "必要なら「アカウント側で設定する」「SSM のパラメータから読む」のように、"
    "このリポジトリから見えるインターフェースだけを書いてください。\n"
    "特別な事情で、このリポジトリでは別のリポジトリの名前を書く必要があるなら、"
    "その理由をユーザーに説明して判断を仰いでください。"
)
FIX_COMMITS = (
    "直前のコミットだけなら git commit --amend、"
    "それより前のコミットも直すなら git reset --soft でまとめて戻してからコミットし直します。"
)


def main() -> int:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    cwd = Path(data.get("cwd") or ".")

    if tool in FILE_TOOLS:
        names = _check_file_write(tool, tool_input)
        if names:
            print(f"非公開のリポジトリの名前を書こうとしたので止めました: {_join(names)}\n{GUIDE}", file=sys.stderr)
            return 2
        return 0
    if tool != "Bash":
        return 0

    rest, heredocs = _split_heredocs(tool_input.get("command", ""))
    commands = _commands(rest, cwd)
    if data.get("hook_event_name") == "PostToolUse":
        return _report_unpushed_commits_after_commit(commands)

    messages = []
    for words, directory in commands:
        if _git_subcommand(words) == "push":
            commits = _check_unpushed_commits(directory, _pushed_refs(words, directory))
            if commits:
                messages.append(
                    "push するコミットに、非公開のリポジトリの名前があるので止めました。\n"
                    + _commit_lines(commits)
                    + "\nコミットを直してから push してください。"
                    + FIX_COMMITS
                )
        elif _is_gh_post(words):
            names = _check_gh_post(words, directory, heredocs)
            if names:
                messages.append(f"投稿する文章に、非公開のリポジトリの名前があるので止めました: {_join(names)}")
    if messages:
        print("\n".join(messages) + "\n" + GUIDE, file=sys.stderr)
        return 2
    return 0


def _check_file_write(tool: str, tool_input: dict) -> set[str]:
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
    return _new_mentions(new, old, repo, path.parent)


def _report_unpushed_commits_after_commit(commands: list[tuple[list[str], Path]]) -> int:
    """git commit のあとで、まだ push していないコミットを検査して Claude に知らせる。

    コミットする前には、同じコマンドの git add やファイルの作成がまだ済んでおらず、
    コミットされる内容が分からないので、コミットしたあとに検査する。
    コマンドが作ったコミットだけでなく、まだ push していないコミットをすべて見るので、
    前に知らせてまだ直していないコミットも、もう一度知らせる。
    """
    tops = set()
    for words, directory in commands:
        if _git_subcommand(words) == "commit":
            top = _git(directory, "rev-parse", "--show-toplevel")
            if top is not None:
                tops.add(Path(top.strip()))
    found = {}
    for top in sorted(tops):
        found.update(_check_unpushed_commits(top, ["HEAD"]))
    if not found:
        return 0
    print(
        "まだ push していないコミットに、非公開のリポジトリの名前があります。\n"
        + _commit_lines(found)
        + "\npush する前に直してください。"
        + FIX_COMMITS
        + "\n"
        + GUIDE,
        file=sys.stderr,
    )
    return 2


def _check_unpushed_commits(directory: Path, refs: list[str]) -> dict[str, set[str]]:
    """refs にあって、まだどのリモートブランチにもないコミットのうち、非公開のリポジトリの名前が増えたものを返す。

    push 先のリモートのブランチと比べるには refspec を解釈する必要があるので、
    すべてのリモートブランチにないコミットを push するものとみなす。
    """
    repo = _repo_name(directory)
    if repo is None:
        return {}
    revisions = _git(directory, "rev-list", *refs, "--not", "--remotes")
    found = {}
    for sha in (revisions or "").split():
        message = _git(directory, "log", "-1", "--format=%B", sha) or ""
        diff = _git(directory, "show", "--format=", "--unified=0", "--no-color", "--no-ext-diff", sha) or ""
        lines = diff.splitlines()
        added = [line[1:] for line in lines if line.startswith("+") and not line.startswith("+++")]
        removed = [line[1:] for line in lines if line.startswith("-") and not line.startswith("---")]
        names = _new_mentions("\n".join([message, *added]), "\n".join(removed), repo, directory)
        if names:
            found[sha] = names
    return found


def _pushed_refs(words: list[str], directory: Path) -> list[str]:
    """git push の引数から、push するローカルの参照を取り出す。指定がなければ HEAD。"""
    args = words[words.index("push") + 1 :]
    if "--all" in args or "--mirror" in args:
        return ["--branches"]
    positional = [a for a in args if not a.startswith("-")]
    remotes = set((_git(directory, "remote") or "").split())
    if positional and positional[0] in remotes:
        positional = positional[1:]
    refs = []
    for refspec in positional:
        source = refspec.lstrip("+").split(":", 1)[0]
        if source and _git(directory, "rev-parse", "--verify", "--quiet", f"{source}^{{commit}}"):
            refs.append(source)
    return refs or ["HEAD"]


def _check_gh_post(words: list[str], directory: Path, heredocs: list[str]) -> set[str]:
    repo = _gh_target_repo(words) or _repo_name(directory)
    if repo is None:
        return set()
    prose = []
    for i, word in enumerate(words[1:], start=1):
        option = words[i - 1]
        if option in PROSE_OPTIONS:
            prose.append(word)
        elif "=" in word and word.split("=", 1)[0] in PROSE_OPTIONS:
            prose.append(word.split("=", 1)[1])
        elif option in PROSE_FILE_OPTIONS and word != "-" and "=" not in word:
            prose.append(_read(directory / word))
        elif option in GH_API_FIELD_OPTIONS and "=" in word:
            key, value = word.split("=", 1)
            if key in GH_API_PROSE_FIELDS:
                prose.append(_read(directory / value[1:]) if value.startswith("@") else value)
    if any(w.startswith("<<") for w in words):
        prose += heredocs
    return _new_mentions("\n".join(prose), "", repo, directory)


def _gh_target_repo(words: list[str]) -> str | None:
    """-R で指定した、または gh api のパスにある投稿先のリポジトリの名前（なければ None）。"""
    for i, word in enumerate(words):
        if word in ("-R", "--repo") and i + 1 < len(words):
            return words[i + 1].rstrip("/").rsplit("/", 1)[-1].lower()
        if word.startswith("--repo="):
            return word.rstrip("/").rsplit("/", 1)[-1].lower()
    if words[1] == "api":
        endpoint = next((w for w in words[2:] if not w.startswith("-")), "")
        m = re.match(r"^/?repos/([^/]+)/([^/?]+)", endpoint)
        if m and m.group(2) != "{repo}":
            return m.group(2).lower()
    return None


def _is_gh_post(words: list[str]) -> bool:
    if len(words) < 2 or words[0] != "gh":
        return False
    if words[1] == "api":
        return any(w in GH_API_FIELD_OPTIONS or w.startswith("--input") for w in words[2:])
    return len(words) >= 3 and (words[1], words[2]) in GH_POST_COMMANDS


def _new_mentions(new: str, old: str, repo: str, directory: Path) -> set[str]:
    """new で old より増えた、repo 以外の非公開のリポジトリの名前を返す。

    既にある言及まで止めると、その近くを直すだけで書けなくなるので、増えた分だけ見る。
    """
    private = _private_repo_names()
    found = set()
    old_counts = _owner_qualified_counts(old)
    for name, count in _owner_qualified_counts(new).items():
        # 一覧が取れないときは、どれが非公開か分からないので、漏れないほうに倒してすべて止める
        is_private = private is None or name in private
        if name != repo and is_private and count > old_counts.get(name, 0):
            found.add(name)
    if private is None or _repo_config(directory).get(CONFIG_KEY_ALLOW_BARE) is True:
        return found
    # actions や notes のような一般的な語は文章に普通に出てくるので、
    # 名前だけの形は、ハイフンかアンダースコアを含む名前だけを対象にする
    for name in private:
        if name == repo or not re.search(r"[-_]", name):
            continue
        pattern = _bare_name_re(name)
        if len(pattern.findall(new)) > len(pattern.findall(old)):
            found.add(name)
    return found


def _owner_qualified_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for m in OWNER_QUALIFIED_RE.finditer(text):
        name = m.group(1).lower().rstrip(".").removesuffix(".git")
        counts[name] = counts.get(name, 0) + 1
    return counts


def _bare_name_re(name: str) -> re.Pattern[str]:
    # ハイフンの名前とアンダースコアの名前（Python のパッケージ名など）を同じものとして扱う
    body = "[-_]".join(map(re.escape, re.split(r"[-_]", name)))
    return re.compile(r"(?<![A-Za-z0-9_-])" + body + r"(?![A-Za-z0-9_-])", re.IGNORECASE)


def _private_repo_names() -> set[str] | None:
    """自分の非公開のリポジトリの名前を GitHub から取る（取れなければ None）。

    hook は呼ばれるたびに走るので、一覧は 1 日キャッシュする。
    取れなかったときは古いキャッシュを使う。
    """
    cached = _read_cache()
    if cached is not None and time.time() - cached[0] < PRIVATE_REPO_CACHE_TTL_SECONDS:
        return cached[1]
    try:
        out = subprocess.run(
            [
                "gh",
                "api",
                "--paginate",
                "user/repos?visibility=private&affiliation=owner&per_page=100",
                "--jq",
                ".[].full_name",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout
    except (subprocess.SubprocessError, FileNotFoundError):
        return cached[1] if cached is not None else None
    names = {
        full.split("/", 1)[1].lower()
        for full in out.split()
        if full.split("/", 1)[0].lower() in OWNERS
    }
    try:
        PRIVATE_REPO_CACHE.parent.mkdir(parents=True, exist_ok=True)
        PRIVATE_REPO_CACHE.write_text(json.dumps({"fetched_at": time.time(), "names": sorted(names)}))
    except OSError:
        pass
    return names


def _read_cache() -> tuple[float, set[str]] | None:
    try:
        data = json.loads(PRIVATE_REPO_CACHE.read_text())
        return float(data["fetched_at"]), {str(n).lower() for n in data["names"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _commands(command: str, cwd: Path) -> list[tuple[list[str], Path]]:
    """コマンドを && や ; などで区切り、それぞれの単語と、実行するディレクトリを組にして返す。

    cd とその後のコマンドを 1 回の Bash で実行することが多いので、cd で移った先と git -C の先を追う。
    変数やコマンド置換を含むパスは解決できないので、移らなかったものとして扱う。
    """
    commands = []
    directory = cwd
    for line in command.replace("\\\n", " ").split("\n"):
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        try:
            tokens = list(lexer)
        except ValueError:
            tokens = line.split()
        words: list[str] = []
        for token in [*tokens, ";"]:
            if token not in SHELL_SEPARATORS:
                words.append(token)
                continue
            # コマンドの前の環境変数の代入（FOO=1 git push）を読み飛ばす
            while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
                words = words[1:]
            if words and words[0] == "cd" and len(words) > 1:
                directory = _resolve(directory, words[1]) or directory
            elif words:
                commands.append((words, _git_directory(words, directory)))
            words = []
    return commands


def _git_subcommand(words: list[str]) -> str | None:
    if not words or words[0] != "git":
        return None
    i = 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in GIT_OPTIONS_WITH_VALUE else 1
    return words[i] if i < len(words) else None


def _git_directory(words: list[str], directory: Path) -> Path:
    """git -C <dir> なら <dir>、それ以外は directory を返す。"""
    if not words or words[0] != "git":
        return directory
    for i, word in enumerate(words[:-1]):
        if word == "-C":
            directory = _resolve(directory, words[i + 1]) or directory
        elif not word.startswith("-") and i > 0 and words[i - 1] not in GIT_OPTIONS_WITH_VALUE:
            break
    return directory


def _resolve(directory: Path, path: str) -> Path | None:
    """移動先のディレクトリを返す。解決できないときや、ないときは None。

    PostToolUse では、cd を実行したあとの cwd が渡されることがあり、相対パスの移動先が見つからない。
    そのときは渡された cwd が移動先なので、移らなかったものとして扱えばよい。
    """
    expanded = os.path.expandvars(os.path.expanduser(path))
    if "$" in expanded or "`" in expanded:
        return None
    resolved = directory / expanded
    return resolved if resolved.is_dir() else None


def _split_heredocs(command: str) -> tuple[str, list[str]]:
    """ヒアドキュメントの本文を取り出す。

    shlex に通すと本文が単語ごとに分かれて、オプションの値と見分けられなくなるので、本文は丸ごと取り出す。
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


def _repo_name(directory: Path) -> str | None:
    """directory がある git リポジトリの、origin の名前を返す。

    git 管理外なら None、origin がなければ空文字。
    """
    url = _git(directory, "remote", "get-url", "origin")
    if url is None:
        return None if _git(directory, "rev-parse", "--git-dir") is None else ""
    return url.strip().rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].rsplit(":", 1)[-1].lower()


def _repo_config(directory: Path) -> dict:
    """書き込み先のリポジトリの .claude/hooks.json を読む（なければ空）。"""
    top = _git(directory, "rev-parse", "--show-toplevel")
    if top is None:
        return {}
    try:
        config = json.loads((Path(top.strip()) / ".claude" / "hooks.json").read_text())
    except (OSError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}


def _git(directory: Path, *args: str) -> str | None:
    # 新しく作るファイルは、親のディレクトリもまだないことがある
    while not directory.exists() and directory != directory.parent:
        directory = directory.parent
    try:
        return subprocess.run(
            ["git", "-C", str(directory), *args], capture_output=True, text=True, check=True
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def _commit_lines(commits: dict[str, set[str]]) -> str:
    return "\n".join(f"- {sha[:7]}: {_join(names)}" for sha, names in commits.items())


def _join(names: set[str]) -> str:
    return ", ".join(sorted(names))


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


if __name__ == "__main__":
    sys.exit(main())
