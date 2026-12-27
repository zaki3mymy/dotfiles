"""setup-claude-cloud.sh: クラウド環境の ~/.claude を、home/dot_claude と同じ内容にする。"""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path

from hook_test_case import HOOKS_DIR, OUTSIDE, OWNER, Case, HookTestCase

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "setup-claude-cloud.sh"
SRC = HOOKS_DIR.parent


class SetupClaudeCloudTest(HookTestCase):
    hook = "executable_guard-other-repo-refs.py"

    def setUp(self) -> None:
        super().setUp()
        self.write_repo_cache(None)
        self.claude = self.home / ".claude"
        self.claude.mkdir(parents=True)

    def run_setup(self, *names: str, gh: str = "exit 1") -> None:
        """gh には、GitHub に問い合わせる代わりに実行するシェルのコマンドを渡す。"""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "gh").write_text(f"#!/bin/sh\n{gh}\n")
        (bin_dir / "gh").chmod(0o755)
        path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        result = subprocess.run(
            ["bash", str(SCRIPT), *names],
            cwd=self.tmp,
            env={**os.environ, "HOME": str(self.home), "PATH": path},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def repo_names(self) -> list[str]:
        cache = self.home / ".cache" / "claude-hooks" / "private-repo-names.json"
        return json.loads(cache.read_text())["names"]

    def test_すべてのファイルが同じ内容で入る(self) -> None:
        self.run_setup()
        for src in SRC.rglob("*"):
            if not src.is_file() or "__pycache__" in src.parts or src == SRC / "settings.json":
                continue
            with self.subTest(str(src.relative_to(SRC))):
                name = src.name.removeprefix("executable_")
                dest = self.claude / src.relative_to(SRC).with_name(name)
                self.assertEqual(dest.read_bytes(), src.read_bytes())
                self.assertEqual(os.access(dest, os.X_OK), name != src.name)

    def test_settings_json_が同じ内容になる(self) -> None:
        self.run_setup()
        self.assertEqual(
            json.loads((self.claude / "settings.json").read_text()),
            json.loads((SRC / "settings.json").read_text()),
        )

    def test_クラウド側が置いた設定とスキルを残す(self) -> None:
        (self.claude / "settings.json").write_text('{"model": "x"}')
        skill = self.claude / "skills" / "existing" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("existing")
        self.run_setup()
        settings = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(settings["model"], "x")
        self.assertIn("hooks", settings)
        self.assertEqual(skill.read_text(), "existing")

    def test_2回実行しても_hook_が重複しない(self) -> None:
        self.run_setup()
        first = (self.claude / "settings.json").read_text()
        self.run_setup()
        self.assertEqual((self.claude / "settings.json").read_text(), first)

    def test_引数で渡した名前を_hook_が止める(self) -> None:
        self.run_setup("Secret-Repo", gh="echo false")
        self.assert_blocked(
            [Case("名前だけの言及", "Write", {"file_path": "a.md", "content": "see secret-repo"})]
        )
        self.assert_allowed(
            [Case("公開の名前", "Write", {"file_path": "a.md", "content": f"{OWNER}/public"})]
        )

    def test_公開と分かった_clone_だけを一覧から除く(self) -> None:
        for description, gh, expected in [
            ("公開", "echo false", []),
            ("非公開", "echo true", ["mine"]),
            ("確かめられない", "exit 1", ["mine"]),
        ]:
            with self.subTest(description):
                self.run_setup(gh=gh)
                self.assertEqual(self.repo_names(), expected)

    def test_ほかの_owner_の_clone_は一覧に入れない(self) -> None:
        repo = self.tmp / OUTSIDE
        url = "https://github.com/someone/theirs.git"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", url], check=True)
        self.run_setup()
        self.assertEqual(self.repo_names(), ["mine"])


if __name__ == "__main__":
    unittest.main()
