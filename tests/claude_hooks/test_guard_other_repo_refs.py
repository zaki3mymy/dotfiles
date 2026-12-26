"""guard-other-repo-refs.py: 書き込み先とは別の、非公開のリポジトリの名前を書かせない。

非公開のリポジトリの名前が漏れないように、別のリポジトリに書くファイル・push するコミット・
gh で投稿する文章に、自分の非公開のリポジトリの名前を入れさせない。

- 検出するのは、自分の非公開のリポジトリの名前だけ。公開されている名前は書いてよい
- owner を付けた形（owner/名前、GitHub の URL）は、どの非公開のリポジトリの名前でも検出する
- 名前だけの形は、ハイフンかアンダースコアを含む名前だけ検出する（一般的な語と見分けられないため）
- 書き込み先のリポジトリが公開か非公開かは問わない
- 別のディレクトリやリポジトリを見る・操作するだけのコマンドは止めない
"""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import ClassVar

from hook_test_case import OUTSIDE, OWNER, REPO, Case, HookTestCase

# 名前を書くのが仕事のリポジトリ（.claude/hooks.json で allow_bare_repo_names を設定する）
MANAGER_REPO = "manager"
# 自分の非公開のリポジトリ。ハイフンを含む名前、アンダースコアを含む名前、どちらも含まない名前
PRIVATE_REPO = "secret-app"
UNDERSCORE_REPO = "secret_tool"
GENERIC_REPO = "notes"
PRIVATE = f"{OWNER}/{PRIVATE_REPO}"
# 自分の公開リポジトリ
PUBLIC_REPO = "public-lib"
PUBLIC = f"{OWNER}/{PUBLIC_REPO}"

BLOCKED = [
    Case(
        "ファイルに owner 付きで非公開のリポジトリを書く",
        "Write",
        {"file_path": "README.md", "content": f"設定は {PRIVATE} にある"},
    ),
    Case(
        "非公開のリポジトリへのリンクを足す",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"https://github.com/{PRIVATE}"},
    ),
    Case(
        "ハイフンもアンダースコアもない名前も、owner を付ければ止める",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"{OWNER}/{GENERIC_REPO}"},
    ),
    Case(
        "ファイルに名前だけで非公開のリポジトリを書く",
        "Edit",
        {"file_path": "docs/a.md", "old_string": "x", "new_string": f"{PRIVATE_REPO} で作った値"},
    ),
    Case(
        "アンダースコアで書いても同じリポジトリとみなす",
        "Edit",
        {
            "file_path": "src/a.py",
            "old_string": "x",
            "new_string": f"# {PRIVATE_REPO.replace('-', '_')} から呼ばれる",
        },
    ),
    Case(
        "アンダースコアを含む名前も、名前だけで止める",
        "Write",
        {"file_path": "docs/a.md", "content": f"{UNDERSCORE_REPO} に通知する"},
    ),
    Case(
        "複数の箇所を直すうちの 1 つで書く",
        "MultiEdit",
        {
            "file_path": "docs/a.md",
            "edits": [
                {"old_string": "a", "new_string": "b"},
                {"old_string": "c", "new_string": PRIVATE_REPO},
            ],
        },
    ),
    Case(
        "ワークフローの uses: でも止める",
        "Edit",
        {
            "file_path": ".github/workflows/ci.yml",
            "old_string": "x",
            "new_string": f"      - uses: {PRIVATE}/.github/workflows/a.yml@v1",
        },
    ),
    Case(
        "API で作る PR の本文に書く",
        "Bash",
        {"command": f"gh api repos/o/r/pulls -f title=x -f body='{PRIVATE_REPO} を参照'"},
    ),
    Case(
        "PR の本文のファイルに書く",
        "Bash",
        {"command": "gh pr create --title x --body-file body.md"},
        files={"body.md": f"関連: {PRIVATE}"},
    ),
    Case(
        "ヒアドキュメントで渡す PR の本文に書く",
        "Bash",
        {"command": f"gh pr create --title x --body-file - <<'EOF'\n関連: {PRIVATE}\nEOF"},
    ),
    Case(
        "Issue のタイトルに書く",
        "Bash",
        {"command": f"gh issue create --title '{PRIVATE_REPO} に合わせる' --body x"},
    ),
    Case(
        "PR のコメントの本文が URL だけ",
        "Bash",
        {"command": f"gh pr comment 1 --body https://github.com/{PRIVATE}"},
    ),
    Case(
        "-R で別のリポジトリに投稿するとき、cwd のリポジトリの名前を書く",
        "Bash",
        {"command": f"gh issue create -R {PUBLIC} --title x --body '{OWNER}/{REPO} から'"},
    ),
    Case(
        "cd で移った先のリポジトリから投稿する",
        "Bash",
        {"command": f"cd ../{REPO} && gh pr create --title x --body '{PRIVATE} を参照'"},
        cwd=OUTSIDE,
    ),
]

ALLOWED = [
    Case(
        "書き込み先のリポジトリ自身の名前を書く",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"{OWNER}/{REPO} と {REPO}"},
    ),
    Case(
        "公開リポジトリの名前を書く",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"{PUBLIC} と {PUBLIC_REPO}"},
    ),
    Case(
        "もともとある言及の近くを直す（言及は増えていない）",
        "Edit",
        {
            "file_path": "README.md",
            "old_string": f"{PRIVATE_REPO} の値",
            "new_string": f"{PRIVATE_REPO} の値を使う",
        },
    ),
    Case(
        "ハイフンもアンダースコアもない名前は、一般的な語と見分けられないので名前だけなら通す",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"{GENERIC_REPO} に書く"},
    ),
    Case(
        "API のユーザーのパス（後ろはリソース名で、リポジトリ名ではない）",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"`GET /users/{OWNER}/{GENERIC_REPO}`"},
    ),
    Case(
        "git の管理外のファイル（そのままでは公開されない）",
        "Write",
        {"file_path": "memo.md", "content": f"{PRIVATE} と {PRIVATE_REPO}"},
        cwd=OUTSIDE,
    ),
    Case(
        "名前を書くのが仕事のリポジトリでは名前だけの言及を通す（.claude/hooks.json で設定）",
        "Edit",
        {"file_path": "main.tf", "old_string": "x", "new_string": f'name = "{PRIVATE_REPO}"'},
        cwd=MANAGER_REPO,
    ),
    Case("ファイルを書かないツール", "Read", {"file_path": "README.md"}),
    Case(
        "非公開のリポジトリを操作の対象にする",
        "Bash",
        {"command": f"gh api repos/{PRIVATE}/pulls && git clone https://github.com/{PRIVATE}.git"},
    ),
    Case(
        "操作の対象のリポジトリを変数に入れる",
        "Bash",
        {"command": f'R=repos/{PRIVATE}; gh api "$R/pulls"'},
    ),
    Case(
        "ホームディレクトリの下にある非公開のリポジトリに移る",
        "Bash",
        {"command": f"cd /home/{OWNER}/repo/github.com/{PRIVATE} && ls"},
    ),
    Case(
        "公開しないコマンドのヒアドキュメント",
        "Bash",
        {"command": f"python3 - <<'EOF'\nprint('{PRIVATE}')\nEOF"},
    ),
    Case(
        "コミットメッセージは、コミットされる内容が分かるコミットのあとに検査する",
        "Bash",
        {"command": f"git commit --allow-empty -m 'fix: {PRIVATE_REPO} に合わせる'"},
    ),
    Case(
        "投稿先のリポジトリ自身の名前を本文に書く",
        "Bash",
        {"command": f"gh pr create -R {PRIVATE} --title x --body '{PRIVATE_REPO} の変更'"},
    ),
]

# (説明, push の前に REPO で実行するコマンド, push するコマンド, Bash の cwd)
BLOCKED_PUSHES = [
    ("まだ push していないコミットのメッセージ", f"commit '{PRIVATE_REPO} に合わせる'", "git push", REPO),
    (
        "まだ push していないコミットで増えた行",
        f"echo '{OWNER}/{GENERIC_REPO}' > a.md && git add a.md && commit docs",
        "git push",
        REPO,
    ),
    ("2 つ前のまだ push していないコミット", f"commit '{PRIVATE_REPO}' && commit ok", "git push", REPO),
    ("リモートにまだ何もないリポジトリ", f"git update-ref -d refs/remotes/origin/main && commit '{PRIVATE_REPO}'", "git push -u origin main", REPO),
    ("cd で移ってから push する", f"commit '{PRIVATE_REPO}'", f"cd ../{REPO} && git push", OUTSIDE),
    ("git -C で push する", f"commit '{PRIVATE_REPO}'", f"git -C ../{REPO} push", OUTSIDE),
    (
        "今のブランチとは別のブランチを push する",
        f"git switch -q -c feature && commit '{PRIVATE_REPO}' && git switch -q main",
        "git push origin feature",
        REPO,
    ),
]

ALLOWED_PUSHES = [
    ("言及のないコミット", "echo hello > a.md && git add a.md && commit docs", "git push", REPO),
    (
        "push 済みのコミットの言及は検査しない",
        f"commit '{PRIVATE_REPO}' && git update-ref refs/remotes/origin/main HEAD && commit ok",
        "git push",
        REPO,
    ),
    (
        "もともとある言及の行を直す（言及は増えていない）",
        f"echo '{PRIVATE_REPO} の値' > a.md && git add a.md && commit init"
        " && git update-ref refs/remotes/origin/main HEAD"
        f" && echo '{PRIVATE_REPO} の値を使う' > a.md && git commit -q -am docs",
        "git push",
        REPO,
    ),
    ("公開リポジトリの名前", f"commit '{PUBLIC} と {PUBLIC_REPO}'", "git push", REPO),
    (
        "push するブランチには言及がない",
        f"git switch -q -c feature && commit '{PRIVATE_REPO}' && git switch -q main && commit ok",
        "git push origin main",
        REPO,
    ),
]


# コミットのあと（PostToolUse）の検査。
# (説明, コミットのコマンドを実行したあとの状態を REPO に作るコマンド, Bash で実行したコマンド, Bash の cwd)
REPORTED_COMMITS = [
    ("作ったコミットのメッセージ", f"commit '{PRIVATE_REPO} に合わせる'", "git commit -m x", REPO),
    (
        "作ったコミットで増えた行",
        f"echo '{PRIVATE}' > a.md && git add a.md && commit docs",
        "git add a.md && git commit -m docs",
        REPO,
    ),
    ("前に作って、まだ push していないコミット", f"commit '{PRIVATE_REPO}' && commit ok", "git commit -m ok", REPO),
    ("cd で移ってからコミットする", f"commit '{PRIVATE_REPO}'", f"cd ../{REPO} && git commit -m x", OUTSIDE),
    ("git -C でコミットする", f"commit '{PRIVATE_REPO}'", f"git -C ../{REPO} commit -m x", OUTSIDE),
    (
        "cd 先が見つからないときは cwd のリポジトリを検査する（cd を実行したあとの cwd が渡されたとき）",
        f"commit '{PRIVATE_REPO}'",
        "cd ../nowhere && git commit -m x",
        REPO,
    ),
]

NOT_REPORTED_COMMITS = [
    ("言及のないコミット", "commit ok", "git commit -m ok", REPO),
    (
        "push 済みのコミットの言及",
        f"commit '{PRIVATE_REPO}' && git update-ref refs/remotes/origin/main HEAD && commit ok",
        "git commit -m ok",
        REPO,
    ),
    ("コミットしないコマンド", f"commit '{PRIVATE_REPO}'", "git status", REPO),
]


class GuardOtherRepoRefsTest(HookTestCase):
    hook = "executable_guard-other-repo-refs.py"
    repos: ClassVar[dict[str, dict | None]] = {
        REPO: None,
        MANAGER_REPO: {"allow_bare_repo_names": True},
    }
    private_repo_names: ClassVar[list[str]] = [
        REPO,
        MANAGER_REPO,
        PRIVATE_REPO,
        UNDERSCORE_REPO,
        GENERIC_REPO,
    ]

    def run_git(
        self, setup: str, command: str, cwd: str, event: str = "PreToolUse"
    ) -> subprocess.CompletedProcess:
        """REPO に main ブランチと push 済みのコミットを作り、setup を実行してから hook を実行する。

        setup の中では、commit <メッセージ> で空のコミットを作れる。
        """
        env = {
            **os.environ,
            "HOME": str(self.home),
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        script = (
            'commit() { git commit -q --allow-empty -m "$1"; }\n'
            "git switch -q -c main && commit initial"
            " && git update-ref refs/remotes/origin/main HEAD\n"
            f"{setup}\n"
        )
        subprocess.run(["bash", "-ec", script], cwd=self.tmp / REPO, env=env, check=True)
        return self.run_hook(Case(command, "Bash", {"command": command}, cwd=cwd), event=event)

    def bin_without_gh(self) -> Path:
        """gh がなく、非公開のリポジトリの一覧を GitHub から取れない PATH。"""
        path = self.tmp / "bin"
        if not path.exists():
            path.mkdir()
            (path / "git").symlink_to(shutil.which("git") or "git")
        return path

    def test_blocks(self) -> None:
        self.assert_blocked(BLOCKED)

    def test_allows(self) -> None:
        self.assert_allowed(ALLOWED)

    def test_blocks_pushes_with_new_mentions(self) -> None:
        for description, setup, command, cwd in BLOCKED_PUSHES:
            with self.subTest(description):
                self.setUp()
                result = self.run_git(setup, command, cwd)
                self.assertEqual(result.returncode, 2, "止めるはずが通った")
                self.assertIn("git reset --soft", result.stderr, "コミットの直し方を伝えていない")

    def test_allows_pushes_without_new_mentions(self) -> None:
        for description, setup, command, cwd in ALLOWED_PUSHES:
            with self.subTest(description):
                self.setUp()
                result = self.run_git(setup, command, cwd)
                self.assertEqual(result.returncode, 0, f"通るはずが止まった: {result.stderr}")

    def test_reports_unpushed_commits_with_new_mentions_after_commit(self) -> None:
        for description, setup, command, cwd in REPORTED_COMMITS:
            with self.subTest(description):
                self.setUp()
                result = self.run_git(setup, command, cwd, event="PostToolUse")
                self.assertEqual(result.returncode, 2, "知らせるはずが通った")
                self.assertIn("git commit --amend", result.stderr, "コミットの直し方を伝えていない")

    def test_does_not_report_commits_without_new_mentions_after_commit(self) -> None:
        for description, setup, command, cwd in NOT_REPORTED_COMMITS:
            with self.subTest(description):
                self.setUp()
                result = self.run_git(setup, command, cwd, event="PostToolUse")
                self.assertEqual(result.returncode, 0, f"通るはずが知らせた: {result.stderr}")

    def test_message_does_not_tell_how_to_add_an_exception(self) -> None:
        # 例外の設定のしかたを伝えると、Claude が自分で例外を足す抜け道を探す手がかりになる
        self.assert_message_hides(BLOCKED, "hooks.json")

    def test_blocks_any_owner_qualified_name_when_private_names_are_unavailable(self) -> None:
        # どれが非公開か分からないときは、漏れないほうに倒して owner を付けた形をすべて止める
        self.write_repo_cache(None)
        case = Case(
            "owner を付けた公開リポジトリの名前",
            "Edit",
            {"file_path": "README.md", "old_string": "x", "new_string": PUBLIC},
        )
        result = self.run_hook(case, env={"PATH": str(self.bin_without_gh())})
        self.assertEqual(result.returncode, 2, "止めるはずが通った")

    def test_does_not_check_bare_names_when_private_names_are_unavailable(self) -> None:
        # 名前だけの形は一般的な語と見分けにくいので、一覧がないときは作業を止めないよう検知しない
        self.write_repo_cache(None)
        case = Case(
            "名前だけの言及",
            "Edit",
            {"file_path": "README.md", "old_string": "x", "new_string": PRIVATE_REPO},
        )
        result = self.run_hook(case, env={"PATH": str(self.bin_without_gh())})
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
