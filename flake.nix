{
  description = "devShell for dotfiles";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs =
    {
      self,
      nixpkgs,
      flake-utils,
    }:
    flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = import nixpkgs { inherit system; };
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            nixfmt
            pre-commit
            stylua
            shellcheck
            shfmt
            # pre-commit の zsh の構文チェックと、Claude Code の hook のテストで使う
            zsh
            python3
            jq
          ];
          shellHook = ''
            pre-commit install
          '';
        };
      }
    );
}
