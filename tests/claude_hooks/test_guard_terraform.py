"""guard-terraform.py: Terraform の書き方で、レビューで何度も直してきたものを止める。

- cd してから terraform / tflint を実行する書き方（-chdir / --chdir を使う）
- main / variables / outputs / versions / providers 以外の .tf を新しく作ること（main.tf にまとめる）
"""

from __future__ import annotations

import unittest
from typing import ClassVar

from hook_test_case import Case, HookTestCase

BLOCKED = [
    Case(
        "ワークフローの run: で cd してから terraform を実行する",
        "Write",
        {
            "file_path": ".github/workflows/plan.yml",
            "content": "      run: |\n        cd tf\n        terraform init\n",
        },
    ),
    Case(
        "pre-commit の entry で sh -c 'cd ... && terraform' と書く",
        "Edit",
        {
            "file_path": ".pre-commit-config.yaml",
            "old_string": "x",
            "new_string": 'entry: sh -c "cd tf/ && terraform validate"',
        },
    ),
    Case(
        "cd してから tflint を実行する",
        "Edit",
        {"file_path": "Makefile", "old_string": "x", "new_string": "\tcd tf; tflint --recursive"},
    ),
    Case(
        "cd 先のディレクトリを書き換える（書き方を直していない）",
        "Edit",
        {
            "file_path": ".github/workflows/plan.yml",
            "old_string": "        cd terraform\n        terraform plan",
            "new_string": "        cd tf\n        terraform plan\n        cd tf\n        terraform apply",
        },
    ),
    Case(
        "用途ごとの .tf を新しく作る",
        "Write",
        {"file_path": "tf/modules/app/schedule.tf", "content": 'resource "x" "y" {}'},
    ),
    Case(
        "ほかのリポジトリで例外にしているパターンでも、設定のないリポジトリでは止める",
        "Write",
        {"file_path": "tf/repo_x.tf", "content": ""},
    ),
    Case(
        "Bash のリダイレクトで .tf を作る",
        "Bash",
        {"command": "cat > tf/schedule.tf <<EOF\nresource {}\nEOF"},
    ),
    Case(
        "Bash の mv で .tf の名前を変える",
        "Bash",
        {"command": "mv tf/main.tf tf/schedule.tf"},
    ),
    Case(
        "Bash の touch で .tf を作る",
        "Bash",
        {"command": "touch tf/jobs.tf"},
    ),
]

ALLOWED = [
    Case(
        "-chdir でディレクトリを指定する",
        "Edit",
        {
            "file_path": ".pre-commit-config.yaml",
            "old_string": "x",
            "new_string": "entry: terraform -chdir=tf validate",
        },
    ),
    Case(
        "もともとある cd の書き方の近くを直す（増えていない）",
        "Edit",
        {
            "file_path": ".github/workflows/plan.yml",
            "old_string": "        cd tf\n        terraform plan",
            "new_string": "        cd tf\n        terraform plan -no-color",
        },
    ),
    Case(
        "1 行ずつ別のシェルで動く Makefile で、cd した次の行の terraform",
        "Edit",
        {
            "file_path": "Makefile",
            "old_string": "x",
            "new_string": "\tcd src && go build\n\tterraform fmt",
        },
    ),
    Case(
        "terraform を実行しない cd",
        "Edit",
        {"file_path": "Makefile", "old_string": "x", "new_string": "\tcd src && go test ./..."},
    ),
    Case(
        "決まった名前の .tf を新しく作る",
        "Write",
        {"file_path": "tf/modules/app/main.tf", "content": ""},
    ),
    Case(
        "もともとある .tf を書き換える",
        "Write",
        {"file_path": "tf/scheduler.tf", "content": 'resource "x" "z" {}'},
        files={"tf/scheduler.tf": 'resource "x" "y" {}'},
    ),
    Case(
        ".claude/hooks.json の extra_tf_file_patterns に合う .tf を作る",
        "Write",
        {"file_path": "github/repo_new_app.tf", "content": ""},
        cwd="manager",
    ),
    Case(
        "Bash で .tf 以外のファイルに出力する",
        "Bash",
        {"command": "terraform -chdir=tf plan > plan.txt"},
    ),
]


class GuardTerraformTest(HookTestCase):
    hook = "executable_guard-terraform.py"
    repos: ClassVar[dict[str, dict | None]] = {
        "mine": None,
        "manager": {"extra_tf_file_patterns": [r"^repo_\w+\.tf$"]},
    }

    def test_blocks(self) -> None:
        self.assert_blocked(BLOCKED)

    def test_allows(self) -> None:
        self.assert_allowed(ALLOWED)


if __name__ == "__main__":
    unittest.main()
