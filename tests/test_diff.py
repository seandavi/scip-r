from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from scipr import build_index, write_index
from scipr import scip_pb2 as scip
from scipr.cli import app
from scipr.diff import diff_indexes, render_markdown

runner = CliRunner()

BuildVersion = Callable[..., scip.Index]


@pytest.fixture
def build_version(tmp_path: Path) -> BuildVersion:
    """Index one version of a package: ``build_version("1.0", {"R/a.R": ...})``.

    Unlike ``make_package``, each version gets its own directory.
    """

    def _build(version: str, files: dict[str, str], *, name: str = "pkg") -> scip.Index:
        root = tmp_path / f"{name}-{version}"
        root.mkdir()
        (root / "DESCRIPTION").write_text(f"Package: {name}\nVersion: {version}\n")
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return build_index(root)

    return _build


def changes(old: scip.Index, new: scip.Index) -> set[tuple[str, str, str]]:
    return {(r["scope"], r["change"], r["descriptor"]) for r in diff_indexes(old, new).rows}


# limma's topTableF() across Bioconductor 3.22 -> 3.23 -> 3.24, reduced.
LIMMA_NAMESPACE = 'exportPattern("^[^\\\\.]")\n'
LIMMA_3_66 = {
    "NAMESPACE": LIMMA_NAMESPACE,
    "R/topTableF.R": (
        "topTableF <- function(fit, number = 10, p.value = 1, fc = NULL, lfc = NULL) {\n"
        "  .topTableF(fit, number)\n"
        "}\n"
    ),
    "R/toptable.R": ".topTableF <- function(fit, number = 10, p.value = 1, lfc = 0) fit\n",
}
LIMMA_3_68 = {
    "NAMESPACE": LIMMA_NAMESPACE,
    "R/toptable.R": (
        "topTableF <- function(fit, number = 10, p.value = 1, lfc = 0) .topTableF(fit, number)\n"
        ".topTableF <- function(fit, number = 10, p.value = 1, lfc = 0) fit\n"
    ),
}
LIMMA_4_0 = {
    "NAMESPACE": LIMMA_NAMESPACE,
    "R/toptable.R": ".topTableF <- function(fit, number = 10, p.value = 1, lfc = 0) fit\n",
}


def test_identical_indexes_have_no_changes(testpkg_index: scip.Index) -> None:
    result = diff_indexes(testpkg_index, testpkg_index)
    assert result.rows == []
    assert result.package == "testpkg"
    assert render_markdown(result) == "## testpkg 0.1.0 -> 0.1.0\n\nNo changes.\n"


def test_signature_change_keeps_the_symbol(build_version: BuildVersion) -> None:
    old = build_version("3.66.0", LIMMA_3_66)
    new = build_version("3.68.5", LIMMA_3_68)
    rows = diff_indexes(old, new).rows
    assert [(r["scope"], r["change"], r["descriptor"]) for r in rows] == [
        ("symbol", "signature_changed", "topTableF().")
    ]
    row = rows[0]
    assert row["old_signature"] == (
        "topTableF(fit, number = 10, p.value = 1, fc = NULL, lfc = NULL)"
    )
    assert row["new_signature"] == "topTableF(fit, number = 10, p.value = 1, lfc = 0)"
    assert row["old_exported"] is True and row["new_exported"] is True
    assert row["relative_path"] == "R/toptable.R"
    assert row["old_symbol"] == "scip-r cran pkg 3.66.0 topTableF()."
    assert row["new_symbol"] == "scip-r cran pkg 3.68.5 topTableF()."
    assert row["version"] == "3.68.5"


def test_removed_symbol_records_its_old_side(build_version: BuildVersion) -> None:
    old = build_version("3.68.5", LIMMA_3_68)
    new = build_version("4.0.0", LIMMA_4_0)
    rows = diff_indexes(old, new).rows
    assert len(rows) == 1
    row = rows[0]
    assert (row["change"], row["descriptor"]) == ("removed", "topTableF().")
    assert row["old_exported"] is True and row["new_exported"] is None
    assert row["new_symbol"] is None and row["new_signature"] is None
    assert row["old_signature"] == "topTableF(fit, number = 10, p.value = 1, lfc = 0)"
    assert row["relative_path"] == "R/toptable.R"
    assert row["version"] == "3.68.5"  # parsed from the old symbol


def test_index_columns_come_from_the_new_index(build_version: BuildVersion) -> None:
    old = build_version("3.68.5", LIMMA_3_68)
    new = build_version("4.0.0", LIMMA_4_0)
    row = diff_indexes(old, new).rows[0]
    assert row["index_package"] == "pkg"
    assert row["index_version"] == "4.0.0"
    assert row["index_manager"] == "cran"
    assert row["old_index_version"] == "3.68.5"
    assert row["resolve_run_id"] is None and row["old_resolve_run_id"] is None


def test_export_status_changes(build_version: BuildVersion) -> None:
    code = "f <- function(x) x\ng <- function(x) x\n"
    old = build_version("1.0", {"NAMESPACE": "export(f)\n", "R/a.R": code})
    new = build_version("2.0", {"NAMESPACE": "export(g)\n", "R/a.R": code})
    assert changes(old, new) == {
        ("symbol", "unexported", "f()."),
        ("symbol", "exported", "g()."),
    }


def test_added_symbol_records_its_new_side(build_version: BuildVersion) -> None:
    old = build_version("1.0", {"R/a.R": "f <- function(x) x\n"})
    new = build_version("2.0", {"R/a.R": "f <- function(x) x\n", "R/b.R": "h <- function() 1\n"})
    rows = diff_indexes(old, new).rows
    assert len(rows) == 1
    row = rows[0]
    assert (row["change"], row["descriptor"], row["relative_path"]) == ("added", "h().", "R/b.R")
    assert row["old_symbol"] is None and row["old_exported"] is None
    assert row["new_signature"] == "h()"


def test_unknown_signature_is_not_a_change(build_version: BuildVersion) -> None:
    generic = 'setGeneric("area", function(shape, ...) standardGeneric("area"))\n'
    old = build_version("1.0", {"R/a.R": generic})
    new = build_version("2.0", {"R/a.R": 'setGeneric("area")\n'})
    assert changes(old, new) == {("dependency", "removed", "standardGeneric().")}


def test_function_becoming_a_value_is_not_a_removal(build_version: BuildVersion) -> None:
    namespace = "export(f)\n"
    old = build_version("1.0", {"NAMESPACE": namespace, "R/a.R": "f <- function(x) x\n"})
    new = build_version("2.0", {"NAMESPACE": namespace, "R/a.R": "f <- make_f()\n"})
    assert changes(old, new) == {("dependency", "added", "make_f().")}

    new = build_version("3.0", {"R/a.R": "f <- make_f()\n"})
    rows = [r for r in diff_indexes(old, new).rows if r["scope"] == "symbol"]
    assert [(r["change"], r["old_symbol"], r["new_symbol"]) for r in rows] == [
        ("unexported", "scip-r cran pkg 1.0 f().", "scip-r cran pkg 3.0 f.")
    ]


def test_member_and_quoting_changes_keep_the_symbol(build_version: BuildVersion) -> None:
    old = build_version(
        "1.0",
        {
            "R/a.R": (
                '"%||%" <- function(x, y) if (is.null(x)) y else x\n'
                'Kid <- R6::R6Class("Kid", public = list(n = 0))\n'
            )
        },
    )
    new = build_version(
        "2.0",
        {
            "R/a.R": (
                "`%||%` <- function(x, y) if (is.null(x)) y else x\n"
                'Kid <- R6::R6Class("Kid", public = list(n = function() 0))\n'
            )
        },
    )
    assert [r for r in diff_indexes(old, new).rows if r["scope"] == "symbol"] == []


def test_s4_methods_match_on_their_signature_classes(build_version: BuildVersion) -> None:
    common = 'setGeneric("area", function(shape) standardGeneric("area"))\n'
    old = build_version(
        "1.0", {"R/a.R": common + 'setMethod("area", "Square", function(shape) 1)\n'}
    )
    new = build_version(
        "2.0", {"R/a.R": common + 'setMethod("area", "Circle", function(shape) 2)\n'}
    )
    assert changes(old, new) == {
        ("symbol", "removed", "area(Square)."),
        ("symbol", "added", "area(Circle)."),
    }


def test_last_definition_wins(build_version: BuildVersion) -> None:
    old = build_version("1.0", {"R/a.R": "f <- function(x) x\n"})
    new = build_version(
        "2.0",
        {"R/a.R": "f <- function(x) x\n", "R/b.R": "f <- function(x, y = 1) x + y\n"},
    )
    rows = diff_indexes(old, new).rows
    assert [(r["change"], r["new_signature"], r["relative_path"]) for r in rows] == [
        ("signature_changed", "f(x, y = 1)", "R/b.R")
    ]


def test_dependency_changes(build_version: BuildVersion) -> None:
    old = build_version("1.0", {"R/a.R": "f <- function(x) stats::sd(x)\n"})
    new = build_version("2.0", {"R/a.R": "f <- function(x) stats::mad(x)\n"})
    rows = diff_indexes(old, new).rows
    assert {(r["scope"], r["change"], r["package"], r["descriptor"]) for r in rows} == {
        ("dependency", "removed", "stats", "sd()."),
        ("dependency", "added", "stats", "mad()."),
    }
    assert all(r["relative_path"] is None for r in rows)
    assert all(r["guessed"] is False for r in rows)


def test_guessed_references_are_flagged(build_version: BuildVersion) -> None:
    old = build_version("1.0", {"R/a.R": "f <- function(x) foo(x)\n"})
    new = build_version("2.0", {"R/a.R": "f <- function(x) bar(x)\n"})
    result = diff_indexes(old, new)
    assert {(r["change"], r["descriptor"], r["guessed"]) for r in result.rows} == {
        ("removed", "foo().", True),
        ("added", "bar().", True),
    }
    assert "| added | base (guessed) | `bar().` |  |  |" in render_markdown(result)


def test_references_to_the_package_itself_are_not_dependencies(
    build_version: BuildVersion,
) -> None:
    helpers = "g <- function(x) x\nh <- function(x) x\n"
    old = build_version("1.0", {"R/a.R": "f <- function(x) pkg::g(pkg:::h(x))\n" + helpers})
    new = build_version("2.0", {"R/a.R": "f <- function(x) x\n" + helpers})
    assert changes(old, new) == set()


def _with_dependency_version(index: scip.Index, package: str, version: str) -> scip.Index:
    for info in index.external_symbols:
        parts = info.symbol.split(" ")
        if parts[2] == package:
            parts[1], parts[3] = "cran", version
            info.symbol = " ".join(parts)
    return index


def test_dependency_version_change_needs_both_versions(build_version: BuildVersion) -> None:
    code = {"R/a.R": "f <- function(x) dplyr::filter(x)\n"}
    old = build_version("1.0", code)
    new = build_version("2.0", code)
    assert changes(old, new) == set()

    _with_dependency_version(old, "dplyr", "1.1.4")
    assert changes(old, new) == set()

    _with_dependency_version(new, "dplyr", "1.2.0")
    rows = diff_indexes(old, new).rows
    assert [(r["change"], r["package"], r["version"]) for r in rows] == [
        ("version_changed", "dplyr", "1.2.0")
    ]
    assert rows[0]["old_symbol"] == "scip-r cran dplyr 1.1.4 filter()."


def test_different_packages_are_refused(build_version: BuildVersion) -> None:
    a = build_version("1.0", {"R/a.R": "f <- 1\n"}, name="a")
    b = build_version("1.0", {"R/a.R": "f <- 1\n"}, name="b")
    with pytest.raises(ValueError, match="different packages: a and b"):
        diff_indexes(a, b)


def test_markdown_summary(build_version: BuildVersion) -> None:
    old = build_version("1.0", {"NAMESPACE": "export(f)\n", "R/a.R": "f <- function(x) x\n"})
    new = build_version(
        "2.0",
        {
            "NAMESPACE": "export(f)\n",
            "R/a.R": "f <- function(x, op = `|`) stats::sd(x)\n",
        },
    )
    assert render_markdown(diff_indexes(old, new)) == (
        "## pkg 1.0 -> 2.0\n"
        "\n"
        "1 symbol change, 1 dependency change.\n"
        "\n"
        "### Symbols\n"
        "\n"
        "| change | symbol | exported | file | before | after |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| signature_changed | `f().` | yes | `R/a.R` | `f(x)` | `` f(x, op = `\\|`) `` |\n"
        "\n"
        "### Dependencies\n"
        "\n"
        "| change | package | symbol | before | after |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| added | stats | `sd().` |  |  |\n"
    )


@pytest.mark.parametrize(
    ("default", "cell"),
    [
        ("`a`", "`` f(x = `a`) ``"),
        ('"``"', '``` f(x = "``") ```'),
        ('"a\nb"', '`f(x = "a b")`'),
    ],
)
def test_markdown_cells_stay_in_their_row(
    build_version: BuildVersion, default: str, cell: str
) -> None:
    old = build_version("1.0", {"R/__init__.R": "f <- function(x) x\n"})
    new = build_version("2.0", {"R/__init__.R": f"f <- function(x = {default}) x\n"})
    table_row = render_markdown(diff_indexes(old, new)).splitlines()[-1]
    assert table_row == f"| signature_changed | `f().` | no | `R/__init__.R` | `f(x)` | {cell} |"


def _write_pair(tmp_path: Path, old: scip.Index, new: scip.Index) -> tuple[Path, Path]:
    return write_index(old, tmp_path / "old.scip"), write_index(new, tmp_path / "new.scip")


def test_cli_markdown_and_json(build_version: BuildVersion, tmp_path: Path) -> None:
    old_file, new_file = _write_pair(
        tmp_path, build_version("3.68.5", LIMMA_3_68), build_version("4.0.0", LIMMA_4_0)
    )
    result = runner.invoke(app, ["diff", str(old_file), str(new_file)])
    assert result.exit_code == 0, result.output
    assert result.output.startswith("## pkg 3.68.5 -> 4.0.0\n")
    assert "| removed | `topTableF().` | yes | `R/toptable.R` |" in result.output

    out = tmp_path / "diff.json"
    args = ["diff", str(old_file), str(new_file), "-f", "json", "-o", str(out)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    rows = json.loads(out.read_text())
    assert [(r["change"], r["descriptor"]) for r in rows] == [("removed", "topTableF().")]


def test_cli_refuses_different_packages(build_version: BuildVersion, tmp_path: Path) -> None:
    old_file, new_file = _write_pair(
        tmp_path,
        build_version("1.0", {"R/a.R": "f <- 1\n"}, name="a"),
        build_version("1.0", {"R/a.R": "f <- 1\n"}, name="b"),
    )
    result = runner.invoke(app, ["diff", str(old_file), str(new_file)])
    assert result.exit_code == 2
    assert "cannot diff different packages" in result.output


def test_cli_parquet_without_the_extra(
    build_version: BuildVersion, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scipr.diff as diff_mod
    from scipr.export import MissingExtraError

    def boom(*_args: object, **_kwargs: object) -> None:
        raise MissingExtraError("pyarrow")

    monkeypatch.setattr(diff_mod, "write_diff_parquet", boom)
    old_file, new_file = _write_pair(
        tmp_path, build_version("3.68.5", LIMMA_3_68), build_version("4.0.0", LIMMA_4_0)
    )
    result = runner.invoke(app, ["diff", str(old_file), str(new_file), "-f", "parquet"])
    assert result.exit_code == 3
    assert "scip-r[export]" in result.output


@pytest.mark.export
def test_parquet(build_version: BuildVersion, tmp_path: Path) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    old_file, new_file = _write_pair(
        tmp_path, build_version("3.66.0", LIMMA_3_66), build_version("4.0.0", LIMMA_4_0)
    )
    result = runner.invoke(app, ["diff", str(old_file), str(new_file), "-f", "parquet"])
    assert result.exit_code == 0, result.output
    path = tmp_path / "new.diff.parquet"
    assert f"diff: 1 rows -> {path}" in result.output
    table = pq.read_table(path)
    assert table.column("change").to_pylist() == ["removed"]
    assert table.schema.field("old_exported").type == "bool"
    assert table.column_names[:6] == [
        "index_package",
        "index_version",
        "index_manager",
        "resolve_run_id",
        "old_index_version",
        "old_resolve_run_id",
    ]
    assert table.schema.field("guessed").type == "bool"


@pytest.mark.export
def test_parquet_empty_diff_keeps_schema(testpkg_index: scip.Index, tmp_path: Path) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    from scipr.diff import write_diff_parquet

    path = write_diff_parquet(diff_indexes(testpkg_index, testpkg_index), tmp_path / "d.parquet")
    table = pq.read_table(path)
    assert table.num_rows == 0
    assert "new_signature" in table.column_names
