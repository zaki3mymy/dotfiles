#!/usr/bin/env bash
# Claude Code のクラウド環境のセットアップスクリプトから呼び、home/dot_claude を ~/.claude に入れる。
#
# 使い方: setup-claude-cloud.sh [守りたい非公開のリポジトリの名前]...
# セッションのリポジトリが clone されているディレクトリで実行する。
#
# 非公開のリポジトリの名前は、このリポジトリに書くと漏れるので、環境側から引数で受け取る。
# chezmoi はクラウド環境に入っておらず、apply すると .claude 以外の設定も入るので使わない。
set -euo pipefail

OWNER=zaki3mymy
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")/../home/dot_claude" && pwd)
DEST=$HOME/.claude
REPO_NAMES_CACHE=$HOME/.cache/claude-hooks/private-repo-names.json

main() {
  install_files
  merge_settings
  write_repo_names "$@"
}

install_files() {
  local file path name mode
  while IFS= read -r -d '' file; do
    path=${file#"$SRC"/}
    name=$(basename "$path")
    mode=644
    if [[ $name == executable_* ]]; then
      name=${name#executable_}
      mode=755
    fi
    mkdir -p "$DEST/$(dirname "$path")"
    install -m "$mode" "$file" "$DEST/$(dirname "$path")/$name"
  done < <(find "$SRC" -type f ! -path "$SRC/settings.json" -print0)
}

# クラウド側が置いた設定を消さないように、上書きせずに dotfiles の値を優先して合わせる
merge_settings() {
  local settings=$DEST/settings.json
  [[ -f $settings ]] || echo '{}' >"$settings"
  jq --slurpfile src "$SRC/settings.json" '. * $src[0]' "$settings" >"$settings.tmp"
  mv "$settings.tmp" "$settings"
}

# クラウドでは guard-other-repo-refs.py が GitHub から一覧を取れないので、代わりにキャッシュを置く
write_repo_names() {
  mkdir -p "$(dirname "$REPO_NAMES_CACHE")"
  {
    (($# == 0)) || printf '%s\n' "$@"
    cloned_repo_names
  } | jq -R . | jq -s '{fetched_at: now, names: (map(ascii_downcase) | unique)}' >"$REPO_NAMES_CACHE"
}

# 公開か確かめられないリポジトリは、漏れないほうに倒して非公開とみなす
cloned_repo_names() {
  local git_dir url name private
  for git_dir in */.git; do
    url=$(git -C "${git_dir%/.git}" remote get-url origin 2>/dev/null) || continue
    [[ ${url,,} =~ [/:]$OWNER/([^/]+)/*$ ]] || continue
    name=${BASH_REMATCH[1]%.git}
    private=$(gh api "repos/$OWNER/$name" --jq .private 2>/dev/null </dev/null) || private=unknown
    [[ $private == false ]] || echo "$name"
  done
}

main "$@"
