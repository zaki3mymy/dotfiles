"""Claude Code の hook を、Claude Code と同じように標準入力に JSON を渡して実行する。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

HOOKS_DIR = Path(__file__).resolve().parents[2] / "home" / "dot_claude" / "hooks"
# hook が、このテストファイル自体の書き込みを止めないように、owner と名前をつなげて書く
OWNER = "zaki3mymy"
# Case の cwd を省略したときの、書き込み先のリポジトリ
REPO = "mine"
# git の管理外のディレクトリ
OUTSIDE = "outside"


@dataclass
class Case:
    """hook に渡す 1 回のツール呼び出し。

    file_path は cwd のリポジトリからの相対パスで書く。
    files には、呼び出しの前からあるファイルを {相対パス: 中身} で書く。
    """

    description: str
    tool: str
    tool_input: dict
    cwd: str = REPO
    files: dict[str, str] = field(default_factory=dict)


class HookTestCase(unittest.TestCase):
    """repos のリポジトリを一時ディレクトリに作り、hook を実行する。"""

    hook: str
    # リポジトリ名 → .claude/hooks.json の中身（None なら置かない）
    repos: ClassVar[dict[str, dict | None]] = {REPO: None}
    # GitHub から取ったことにする、自分の非公開のリポジトリの名前
    private_repo_names: ClassVar[list[str]] = []

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.write_repo_cache(self.private_repo_names)
        for name, config in self.repos.items():
            self._make_repo(name, config)
        (self.tmp / OUTSIDE).mkdir()

    def write_repo_cache(self, names: list[str] | None) -> None:
        cache = self.home / ".cache" / "claude-hooks" / "private-repo-names.json"
        if names is None:
            cache.unlink(missing_ok=True)
            return
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"fetched_at": time.time(), "names": names}))

    def run_hook(
        self, case: Case, env: dict[str, str] | None = None, event: str = "PreToolUse"
    ) -> subprocess.CompletedProcess:
        cwd = self.tmp / case.cwd
        for path, content in case.files.items():
            (cwd / path).parent.mkdir(parents=True, exist_ok=True)
            (cwd / path).write_text(content)
        tool_input = dict(case.tool_input)
        if "file_path" in tool_input:
            tool_input["file_path"] = str(cwd / tool_input["file_path"])
        payload = {
            "hook_event_name": event,
            "tool_name": case.tool,
            "tool_input": tool_input,
            "cwd": str(cwd),
        }
        return subprocess.run(
            [sys.executable, str(HOOKS_DIR / self.hook)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(self.home), **(env or {})},
            check=False,
        )

    def assert_blocked(self, cases: list[Case]) -> None:
        for case in cases:
            with self.subTest(case.description):
                result = self.run_hook(case)
                self.assertEqual(result.returncode, 2, "止めるはずが通った")
                self.assertTrue(result.stderr.strip(), "止めた理由が出ていない")

    def assert_message_hides(self, cases: list[Case], hidden: str) -> None:
        for case in cases:
            with self.subTest(case.description):
                self.assertNotIn(hidden, self.run_hook(case).stderr)

    def assert_allowed(self, cases: list[Case]) -> None:
        for case in cases:
            with self.subTest(case.description):
                result = self.run_hook(case)
                self.assertEqual(result.returncode, 0, f"通るはずが止まった: {result.stderr}")

    def _make_repo(self, name: str, config: dict | None) -> None:
        repo = self.tmp / name
        repo.mkdir()
        git = ["git", "-C", str(repo)]
        subprocess.run([*git, "init", "-q"], check=True)
        url = f"https://github.com/{OWNER}/{name}.git"
        subprocess.run([*git, "remote", "add", "origin", url], check=True)
        if config is not None:
            (repo / ".claude").mkdir()
            (repo / ".claude" / "hooks.json").write_text(json.dumps(config))
