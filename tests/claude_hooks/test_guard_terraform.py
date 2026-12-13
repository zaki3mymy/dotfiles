"""guard-terraform.py: Terraform の書き方で、レビューで何度も直してきたものを止める。

- -chdir を付けない terraform のサブコマンド（リポジトリ直下でも -chdir=. と書く）
- cd してから tflint を実行する書き方（--chdir を使う）
- main / variables / outputs / versions / providers / backend / moved / imports / removed 以外の .tf を
  新しく作ること（main.tf にまとめる）

コマンドの書き方は、ファイルの種類によらず同じように見る（ワークフロー、pre-commit の設定、
Makefile、シェルスクリプトなど）。ただしドキュメント（Markdown など）は、説明の文章と
コマンドの見分けがつかないので見ない。
"""

from __future__ import annotations

import unittest
from typing import ClassVar

from hook_test_case import REPO, Case, HookTestCase

# .claude/hooks.json で extra_tf_file_patterns を設定するリポジトリ
MANAGER_REPO = "manager"

CHDIR_BLOCKED = [
    Case(
        "ワークフローの run: で cd してから terraform を実行する",
        "Write",
        {
            "file_path": ".github/workflows/plan.yml",
            "content": "      run: |\n        cd tf\n        terraform init\n",
        },
    ),
    Case(
        "cd の行と terraform の行でインデントが違っても止める",
        "Write",
        {
            "file_path": ".github/workflows/plan.yml",
            "content": "      run: |\n    cd tf\n\t\t  terraform init\n",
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
        "シェルスクリプトで cd してから terraform を実行する",
        "Write",
        {
            "file_path": "scripts/deploy.sh",
            "content": "#!/bin/sh\ncd tf || exit 1\nterraform apply\n",
        },
    ),
    Case(
        "Makefile で -chdir を付けずに terraform を実行する",
        "Edit",
        {
            "file_path": "Makefile",
            "old_string": "x",
            "new_string": "fmt:\n\tterraform fmt -recursive",
        },
    ),
    Case(
        "リポジトリ直下の tf でも -chdir=. を付けない",
        "Edit",
        {"file_path": "Makefile", "old_string": "x", "new_string": "plan:\n\tterraform plan"},
    ),
    Case(
        "-chdir 以外のオプションだけを付ける",
        "Edit",
        {"file_path": "Makefile", "old_string": "x", "new_string": "\tterraform -no-color plan"},
    ),
    Case(
        "行末の \\ で続けても -chdir がない",
        "Edit",
        {
            "file_path": "Makefile",
            "old_string": "x",
            "new_string": "\tterraform \\\n\t  plan -out=x",
        },
    ),
    Case(
        "cd 先のディレクトリを書き換えるだけで、書き方を直していない",
        "Edit",
        {
            "file_path": ".github/workflows/plan.yml",
            "old_string": "        cd terraform\n        terraform plan",
            "new_string": "        cd tf\n        terraform plan",
        },
    ),
    Case(
        "Claude が自分で -chdir を付けずに実行する",
        "Bash",
        {"command": "terraform plan"},
    ),
    Case(
        "Claude が自分で cd してから実行する",
        "Bash",
        {"command": "cd tf && terraform init -backend=false"},
    ),
]

CHDIR_ALLOWED = [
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
        "リポジトリ直下の tf に -chdir=. を付ける",
        "Edit",
        {"file_path": "Makefile", "old_string": "x", "new_string": "\tterraform -chdir=. plan"},
    ),
    Case(
        "行末の \\ で続けて -chdir を付ける",
        "Edit",
        {
            "file_path": "Makefile",
            "old_string": "x",
            "new_string": "\tterraform \\\n\t  -chdir=tf \\\n\t  plan",
        },
    ),
    Case(
        "もともとある -chdir のない書き方の行末にオプションを足す（書き方は増えていない）",
        "Edit",
        {
            "file_path": ".github/workflows/plan.yml",
            "old_string": "        cd tf\n        terraform plan",
            "new_string": "        cd tf\n        terraform plan -no-color",
        },
    ),
    Case(
        "作業ディレクトリによらないサブコマンド（version, -help）",
        "Edit",
        {
            "file_path": "Makefile",
            "old_string": "x",
            "new_string": "\tterraform version\n\tterraform -help",
        },
    ),
    Case(
        "terraform という語を含む別のもの",
        "Edit",
        {
            "file_path": ".github/workflows/plan.yml",
            "old_string": "x",
            "new_string": "uses: hashicorp/setup-terraform@v3\n# .terraform/ と terraform-docs と Terraform の plan",
        },
    ),
    Case(
        "ドキュメントに書く（説明の文章とコマンドの見分けがつかない）",
        "Edit",
        {
            "file_path": "docs/development.md",
            "old_string": "x",
            "new_string": "terraform plan の結果を確認する\n\n```sh\ncd tf && terraform plan\n```",
        },
    ),
    Case(
        "ドキュメントで cd してから tflint を実行する例",
        "Write",
        {"file_path": "README.rst", "content": "cd tf && tflint\n"},
    ),
    Case(
        "コミットメッセージに terraform plan と書く（実行するのではない）",
        "Bash",
        {"command": "git commit -m 'fix: terraform plan の差分をなくす'"},
    ),
    Case(
        "Claude が自分で -chdir を付けて実行する",
        "Bash",
        {"command": "terraform -chdir=tf plan > plan.txt"},
    ),
]

TFLINT_BLOCKED = [
    Case(
        "cd してから tflint を実行する",
        "Edit",
        {"file_path": "Makefile", "old_string": "x", "new_string": "\tcd tf; tflint --recursive"},
    ),
    Case(
        "ワークフローの run: で cd してから tflint を実行する",
        "Write",
        {
            "file_path": ".github/workflows/lint.yml",
            "content": "      run: |\n        cd tf\n        tflint\n",
        },
    ),
]

TFLINT_ALLOWED = [
    Case(
        "--chdir でディレクトリを指定する",
        "Edit",
        {
            "file_path": ".pre-commit-config.yaml",
            "old_string": "x",
            "new_string": "entry: tflint --chdir=tf --recursive",
        },
    ),
    Case(
        "1 行ずつ別のシェルで動く Makefile で、cd した次の行の tflint",
        "Edit",
        {
            "file_path": "Makefile",
            "old_string": "x",
            "new_string": "\tcd src && go build\n\ttflint",
        },
    ),
]

TF_FILE_BLOCKED = [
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

TF_FILE_ALLOWED = [
    Case(
        "決まった名前の .tf を新しく作る",
        "Write",
        {"file_path": "tf/modules/app/main.tf", "content": ""},
    ),
    Case(
        "backend.tf を新しく作る",
        "Write",
        {"file_path": "tf/backend.tf", "content": ""},
    ),
    Case(
        "moved ブロックの一時的なファイルを新しく作る",
        "Write",
        {"file_path": "tf/moved.tf", "content": ""},
    ),
    Case(
        "import ブロックの一時的なファイルを新しく作る",
        "Write",
        {"file_path": "tf/imports.tf", "content": ""},
    ),
    Case(
        "removed ブロックの一時的なファイルを新しく作る",
        "Write",
        {"file_path": "tf/removed.tf", "content": ""},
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
        cwd=MANAGER_REPO,
    ),
    Case(
        "Bash で .tf 以外のファイルに出力する",
        "Bash",
        {"command": "terraform -chdir=tf show -json > plan.json"},
    ),
]


class GuardTerraformTest(HookTestCase):
    hook = "executable_guard-terraform.py"
    repos: ClassVar[dict[str, dict | None]] = {
        REPO: None,
        MANAGER_REPO: {"extra_tf_file_patterns": [r"^repo_\w+\.tf$"]},
    }

    def test_terraform_requires_chdir(self) -> None:
        self.assert_blocked(CHDIR_BLOCKED)
        self.assert_allowed(CHDIR_ALLOWED)

    def test_tflint_requires_chdir_instead_of_cd(self) -> None:
        self.assert_blocked(TFLINT_BLOCKED)
        self.assert_allowed(TFLINT_ALLOWED)

    def test_only_standard_tf_files_can_be_created(self) -> None:
        self.assert_blocked(TF_FILE_BLOCKED)
        self.assert_allowed(TF_FILE_ALLOWED)

    def test_message_does_not_tell_how_to_add_an_exception(self) -> None:
        # 例外の設定のしかたを伝えると、Claude が自分で例外を足す抜け道を探す手がかりになる
        self.assert_message_hides(CHDIR_BLOCKED + TFLINT_BLOCKED + TF_FILE_BLOCKED, "hooks.json")


if __name__ == "__main__":
    unittest.main()
