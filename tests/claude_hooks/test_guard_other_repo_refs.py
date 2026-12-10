"""guard-other-repo-refs.py: 書き込み先とは別のリポジトリへの言及を止める。

公開リポジトリから非公開のリポジトリの名前が漏れないように、ファイルや
コミットメッセージ・PR の本文に、別のリポジトリの名前を書かせない。

- owner を付けた形（owner/リポジトリ名、GitHub の URL）はどのリポジトリの名前でも止める
- 名前だけの形は、自分のリポジトリでハイフンかアンダースコアを含む名前だけ止める
"""

from __future__ import annotations

import shutil
import unittest
from typing import ClassVar

from hook_test_case import OWNER, Case, HookTestCase

OTHER = f"{OWNER}/other-repo"

BLOCKED = [
    Case(
        "ファイルに owner 付きで別のリポジトリを書く",
        "Write",
        {"file_path": "README.md", "content": f"設定は {OTHER} にある"},
    ),
    Case(
        "別のリポジトリへのリンクを足す",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"https://github.com/{OTHER}"},
    ),
    Case(
        "ファイルに名前だけで別のリポジトリを書く",
        "Edit",
        {"file_path": "docs/deploy.md", "old_string": "x", "new_string": "other-repo で作った値"},
    ),
    Case(
        "アンダースコアで書いても同じリポジトリとみなす",
        "Edit",
        {"file_path": "src/a.py", "old_string": "x", "new_string": "# other_repo から呼ばれる"},
    ),
    Case(
        "アンダースコアを含む名前も、名前だけで止める",
        "Write",
        {"file_path": "docs/a.md", "content": "sample_app に通知する"},
    ),
    Case(
        "複数の箇所を直すうちの 1 つで書く",
        "MultiEdit",
        {
            "file_path": "docs/a.md",
            "edits": [
                {"old_string": "a", "new_string": "b"},
                {"old_string": "c", "new_string": "other-repo"},
            ],
        },
    ),
    Case(
        "コミットメッセージに名前だけで書く",
        "Bash",
        {"command": "git commit -m 'fix: other-repo に合わせる'"},
    ),
    Case(
        "ヒアドキュメントのコミットメッセージに書く",
        "Bash",
        {"command": "git commit -F - <<'EOF'\nfix: other-repo に合わせる\nEOF"},
    ),
    Case(
        "API で作る PR の本文に書く",
        "Bash",
        {"command": "gh api repos/o/r/pulls -f title=x -f body='other-repo を参照'"},
    ),
    Case(
        "PR の本文のファイルに書く",
        "Bash",
        {"command": "gh pr create --title x --body-file body.md"},
        files={"body.md": f"関連: {OTHER}"},
    ),
]

ALLOWED = [
    Case(
        "自分のリポジトリの名前を書く",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": f"{OWNER}/mine と mine"},
    ),
    Case(
        "ワークフローの uses: で別のリポジトリのアクションを呼ぶ",
        "Edit",
        {
            "file_path": ".github/workflows/ci.yml",
            "old_string": "x",
            "new_string": f"      - uses: {OTHER}/.github/workflows/a.yml@v1",
        },
    ),
    Case(
        "もともとある言及の近くを直す（言及は増えていない）",
        "Edit",
        {
            "file_path": "README.md",
            "old_string": "other-repo の値",
            "new_string": "other-repo の値を使う",
        },
    ),
    Case(
        "ハイフンもアンダースコアもない名前は、一般的な語と見分けられないので名前だけなら通す",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": "GitHub Actions と actions/"},
    ),
    Case(
        "自分のものでないリポジトリの名前だけの言及",
        "Edit",
        {"file_path": "README.md", "old_string": "x", "new_string": "pre-commit-hooks を使う"},
    ),
    Case(
        "git の管理外のファイル（そのままでは公開されない）",
        "Write",
        {"file_path": "memo.md", "content": f"{OTHER} と other-repo"},
        cwd="outside",
    ),
    Case(
        "コマンドの操作対象として別のリポジトリを指定する",
        "Bash",
        {"command": f"gh api repos/{OTHER}/pulls && git clone https://github.com/{OTHER}.git"},
    ),
    Case(
        "コマンドの引数のパスに名前が出てくる（公開される文章ではない）",
        "Bash",
        {"command": "git -C ../other-repo status && cd ../sample_app"},
    ),
    Case(
        "名前を書くのが仕事のリポジトリでは名前だけの言及を通す（.claude/hooks.json で設定）",
        "Edit",
        {"file_path": "main.tf", "old_string": "x", "new_string": 'name = "other-repo"'},
        cwd="manager",
    ),
    Case(
        "ファイルを書かないツール",
        "Read",
        {"file_path": "README.md"},
    ),
]


class GuardOtherRepoRefsTest(HookTestCase):
    hook = "executable_guard-other-repo-refs.py"
    repos: ClassVar[dict[str, dict | None]] = {
        "mine": None,
        "manager": {"allow_bare_repo_names": True},
    }
    owned_repo_names: ClassVar[list[str]] = [
        "mine",
        "manager",
        "other-repo",
        "sample_app",
        "actions",
    ]

    def test_blocks(self) -> None:
        self.assert_blocked(BLOCKED)

    def test_allows(self) -> None:
        self.assert_allowed(ALLOWED)

    def test_does_not_check_bare_names_when_repo_names_are_unavailable(self) -> None:
        # GitHub から一覧が取れず、キャッシュもないときは、作業を止めないよう名前だけの検知をしない
        self.write_repo_cache(None)
        case = Case(
            "名前だけの言及",
            "Edit",
            {"file_path": "README.md", "old_string": "x", "new_string": "other-repo"},
        )
        bin_without_gh = self.tmp / "bin"
        bin_without_gh.mkdir()
        (bin_without_gh / "git").symlink_to(shutil.which("git") or "git")
        result = self.run_hook(case, env={"PATH": str(bin_without_gh)})
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
