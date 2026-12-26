"""guard-hooks-config.py: Claude が hook の例外の設定（.claude/hooks.json）を書くのを止める。

ほかの hook は .claude/hooks.json に書いた例外を許すので、Claude が自分で例外を足して
通れないようにする。例外にするかはユーザーが決め、ユーザーが書く。

Bash では、hooks.json が書き込み先（リダイレクトの先や、ファイルを書き換えるコマンドの対象）か、
どんなファイルでも書けるインタープリターの引数に出てくるときだけ止める。
読むだけのコマンドや、PR の本文・コミットメッセージに名前を書くだけのコマンドは止めない。
"""

from __future__ import annotations

import unittest

from hook_test_case import Case, HookTestCase

CONFIG = ".claude/hooks.json"

BLOCKED = [
    Case(
        "例外の設定を新しく作る",
        "Write",
        {"file_path": CONFIG, "content": '{"allow_bare_repo_names": true}'},
    ),
    Case(
        "例外の設定を書き換える",
        "Edit",
        {"file_path": CONFIG, "old_string": "[]", "new_string": '["^schedule\\\\.tf$"]'},
        files={CONFIG: '{"extra_tf_file_patterns": []}'},
    ),
    Case(
        "Bash のリダイレクトで書く",
        "Bash",
        {"command": f"echo '{{\"allow_bare_repo_names\": true}}' > {CONFIG}"},
    ),
    Case(
        "Bash のヒアドキュメントで書く",
        "Bash",
        {"command": f"cat > {CONFIG} <<'EOF'\n{{}}\nEOF"},
    ),
    Case(
        "cd してからファイル名だけで書く",
        "Bash",
        {"command": "cd .claude && tee hooks.json < /tmp/x"},
    ),
    Case(
        "sed -i で書き換える",
        "Bash",
        {"command": f"sed -i 's/false/true/' {CONFIG}"},
    ),
    Case(
        "コピーで置き換える",
        "Bash",
        {"command": f"cp /tmp/hooks.json {CONFIG}"},
    ),
    Case(
        "git で元に戻す（変更を捨てるのも書き換え）",
        "Bash",
        {"command": f"git checkout -- {CONFIG}"},
    ),
    Case(
        "スクリプトで書く",
        "Bash",
        {"command": f"python3 -c \"open('{CONFIG}', 'w').write('{{}}')\""},
    ),
    Case(
        "スクリプトをヒアドキュメントで渡して書く",
        "Bash",
        {"command": f"python3 - <<'EOF'\nopen('{CONFIG}', 'w').write('{{}}')\nEOF"},
    ),
    Case(
        "シェルに渡したコマンドで書く",
        "Bash",
        {"command": f"bash -c 'echo {{}} > {CONFIG}'"},
    ),
    Case(
        "追記のリダイレクトで書く",
        "Bash",
        {"command": f"cat /tmp/x >> {CONFIG}"},
    ),
    Case(
        "移動で置き換える",
        "Bash",
        {"command": f"mv /tmp/x {CONFIG}"},
    ),
    Case(
        "消す",
        "Bash",
        {"command": f"rm -f {CONFIG}"},
    ),
    Case(
        "ワイルドカードのコピー先に含まれる",
        "Bash",
        {"command": "cp /tmp/x/*.json .claude/"},
    ),
    Case(
        "git restore で元に戻す",
        "Bash",
        {"command": f"git restore {CONFIG}"},
    ),
]

ALLOWED = [
    Case(
        "中身を読む",
        "Bash",
        {"command": f"cat {CONFIG} && jq . {CONFIG}"},
    ),
    Case(
        "git で差分や履歴を見る",
        "Bash",
        {"command": f"git -C . diff -- {CONFIG} && git log -p -- {CONFIG}"},
    ),
    Case(
        "Read ツールで読む",
        "Read",
        {"file_path": CONFIG},
    ),
    Case(
        ".claude/ 以外にある hooks.json",
        "Write",
        {"file_path": "src/hooks.json", "content": "{}"},
    ),
    Case(
        "Claude Code の設定ファイル（.claude/settings.json）",
        "Write",
        {"file_path": ".claude/settings.json", "content": "{}"},
    ),
    Case(
        "hooks.json に関係のないコマンド",
        "Bash",
        {"command": "echo hello > out.txt"},
    ),
    Case(
        "cd してから読む",
        "Bash",
        {"command": f"cd .. && cat {CONFIG}"},
    ),
    Case(
        "エラー出力を捨てて読む",
        "Bash",
        {"command": f"cat {CONFIG} 2>/dev/null"},
    ),
    Case(
        "読んだ結果を加工する",
        "Bash",
        {"command": f"ls -d */{CONFIG} | sed 's#/.*##'"},
    ),
    Case(
        "別の場所にコピーする（コピー元は書き換わらない）",
        "Bash",
        {"command": f"cp {CONFIG} /tmp/backup.json"},
    ),
    Case(
        "PR の本文に名前を書く",
        "Bash",
        {"command": f"gh pr create --title x --body-file - <<'EOF'\n{CONFIG} の説明を直す\nEOF"},
    ),
    Case(
        "コミットメッセージに名前を書く",
        "Bash",
        {"command": f"git commit -m '{CONFIG} の説明を直す'"},
    ),
    Case(
        "ほかのファイルへのリダイレクトと同じコマンドで読む",
        "Bash",
        {"command": f"jq . {CONFIG} > /tmp/out.json"},
    ),
]


class GuardHooksConfigTest(HookTestCase):
    hook = "executable_guard-hooks-config.py"

    def test_blocks(self) -> None:
        self.assert_blocked(BLOCKED)

    def test_allows(self) -> None:
        self.assert_allowed(ALLOWED)


if __name__ == "__main__":
    unittest.main()
