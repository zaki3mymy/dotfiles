# dotfiles

開発環境の初期設定をする。
設定はdotfilesの管理ツールである[chezmoi](https://github.com/twpayne/chezmoi)によって行う。

```shell
# dotfilesを展開
chezmoi init --apply zaki3mymy

# NixOSの場合
chezmoi cd && cp -b etc/nixos/configuration.nix /etc/nixos/configuration.nix
# WSL再起動

# パッケージのインストール
nix run nixpkgs#home-manager -- switch \
  --flake ~/.config/home-manager#zaki3mymy \
  --extra-experimental-features "nix-command flakes"
```

## Claude Code のクラウド環境

クラウド環境のセットアップスクリプトに次のように書くと、`home/dot_claude/` が `~/.claude` に入る。
引数には、別のリポジトリに書かせたくない非公開のリポジトリの名前を渡す。このリポジトリは公開なので、名前はここに書かない。

```shell
(
  set -eu
  d=$(mktemp -d)
  git clone -q --depth 1 https://github.com/zaki3mymy/dotfiles "$d"
  bash "$d/scripts/setup-claude-cloud.sh" <非公開のリポジトリの名前>...
  rm -rf "$d"
) || echo "WARN: failed to set up Claude Code from dotfiles" >&2
```
