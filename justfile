# Task runner. `just --list` for recipes.

default:
    @just --list

# needs a C compiler (tree-sitter-r is built from its git tag)
sync:
    uv sync --all-extras

# the lint, type and test commands of .github/workflows/ci.yml; R tests are skipped without R
check: sync
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy
    uv run pytest

# regenerate tests/snapshots; needs the scip version CI pins, from https://github.com/scip-code/scip/releases
snapshots:
    #!/usr/bin/env bash
    set -euo pipefail
    want=$(sed -n 's/^ *SCIP_VERSION: //p' .github/workflows/ci.yml)
    have=$(scip --version) || { echo "scip $want must be on PATH" >&2; exit 1; }
    [ "$have" = "scip version $want" ] || { echo "need scip $want, found: $have" >&2; exit 1; }
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    for pkg in oddnames testpkg; do
        uv run scip-r index "tests/fixtures/$pkg" -o "$tmp/$pkg.scip"
        # --strict=false: v0.10.0's strict mode fails on every index
        scip snapshot --strict=false --comment-syntax '#' --project-root "tests/fixtures/$pkg" \
            --from "$tmp/$pkg.scip" --to "$tmp/snapshots/$pkg"
    done
    rm -rf tests/snapshots
    cp -R "$tmp/snapshots" tests/snapshots
