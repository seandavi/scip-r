from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from scipr import write_index
from scipr.cli import app
from scipr.diff import diff_indexes
from scipr.labels import label_rows, render_markdown
from tests.conftest import BuildVersion
from tests.test_diff import LIMMA_3_66, LIMMA_3_68, LIMMA_4_0

runner = CliRunner()


def row(change: str, **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "index_package": "pkg",
        "index_version": "2.0",
        "index_manager": "cran",
        "resolve_run_id": None,
        "old_index_version": "1.0",
        "scope": "symbol",
        "change": change,
        "descriptor": "f().",
        "old_signature": None,
        "new_signature": None,
        "old_exported": True,
        "new_exported": True,
        "is_method": False,
    }
    return {**base, **fields}


def labelled(r: dict[str, Any]) -> tuple[str | None, str | None]:
    [out] = label_rows([r])
    return out["label"], out["label_reason"]


@pytest.mark.parametrize(
    ("old", "new", "label", "reason"),
    [
        (
            "f(x, fc = NULL, lfc = NULL)",
            "f(x, lfc = 0)",
            "breaking",
            "argument fc removed; default of lfc changed from NULL to 0",
        ),
        ("f(x, y = 1)", "f(x, y = 1, z = 2)", "additive", "argument z added"),
        ("f(x, y = 1)", "f(x, z = 2, y = 1)", "possibly_breaking", "argument z inserted before y"),
        (
            "f(x, ...)",
            "f(x, fixed = TRUE, ...)",
            "possibly_breaking",
            "argument fixed inserted before ...",
        ),
        (
            "f(x, ...)",
            "f(x, ..., fixed = TRUE)",
            "possibly_breaking",
            "argument fixed added after ..., which used to pass it on",
        ),
        (
            "f(x)",
            "f(x, ..., fixed = TRUE)",
            "additive",
            "argument ... added; argument fixed added",
        ),
        ("f(x)", "f(x, ...)", "additive", "argument ... added"),
        ("f(x)", "f(x, y)", "possibly_breaking", "argument y added without a default"),
        ("f(x, y)", "f(y, x)", "possibly_breaking", "arguments reordered"),
        (
            "f(x, y, ...)",
            "f(x, ..., y)",
            "possibly_breaking",
            "argument y now after ..., matched by name only",
        ),
        (
            "f(x, y)",
            "f(x, ..., y)",
            "possibly_breaking",
            "argument y now after ..., matched by name only; argument ... added",
        ),
        (
            "f(x, ..., y = 1)",
            "f(x, y = 1, ...)",
            "possibly_breaking",
            "argument y now reached by position",
        ),
        (
            "f(x, ..., a = 1, b = 2)",
            "f(x, ..., b = 2, a = 1)",
            "cosmetic",
            "no change visible to callers",
        ),
        (
            'f(x, adjust.method = "BH")',
            'f(x, adjust.method = "BH", adjust = 1)',
            "possibly_breaking",
            "argument adjust added, sharing a prefix with adjust.method",
        ),
        (
            "f(x, adjust = 1)",
            'f(x, adjust = 1, adjust.method = "BH")',
            "possibly_breaking",
            "argument adjust.method added, sharing a prefix with adjust",
        ),
        ("f(n = 1)", "f(n = 1, n.iter = 10)", "additive", "argument n.iter added"),
        ("`f<-`(x, value)", "`f<-`(x, i = 1, value)", "additive", "argument i added"),
        ("g(`x` = 1)", "g(x = 1)", "cosmetic", "no change visible to callers"),
        ("f(x, y = 1)", "f(x, y)", "possibly_breaking", "default of y removed"),
        ("f(x, y)", "f(x, y = 1)", "additive", "default added for y"),
        (
            "f(x, fc = NULL, ...)",
            "f(x, ...)",
            "possibly_breaking",
            "argument fc removed, now taken by ...",
        ),
        (
            "f(x = 'a',  y = c('a','b'))",
            'f(x = "a", y = c("a", "b"))',
            "cosmetic",
            "no change visible to callers",
        ),
        ("f(x", "f(x)", None, "signature could not be parsed"),
        (None, "f(x)", None, "signature unknown"),
    ],
)
def test_signature_changes(old: str | None, new: str, label: str | None, reason: str) -> None:
    assert labelled(row("signature_changed", old_signature=old, new_signature=new)) == (
        label,
        reason,
    )


@pytest.mark.parametrize(
    ("r", "label", "reason"),
    [
        (row("removed", new_exported=None), "breaking", "exported symbol removed"),
        (
            row(
                "removed", descriptor="`area,Square-method`().", is_method=True, new_exported=None
            ),
            "possibly_breaking",
            "exported method removed; a parent class's method may apply",
        ),
        (row("removed", old_exported=False, new_exported=None), "internal", "not exported"),
        (row("added", old_exported=None), "additive", "exported symbol added"),
        (row("added", old_exported=None, new_exported=False), "internal", "not exported"),
        (row("unexported", new_exported=False), "breaking", "no longer exported"),
        (row("exported", old_exported=False), "additive", "newly exported"),
        (
            row(
                "signature_changed",
                old_exported=False,
                new_exported=False,
                old_signature="f(x, y)",
                new_signature="f(x)",
            ),
            "internal",
            "argument y removed",
        ),
        (
            row(
                "signature_changed",
                old_exported=False,
                old_signature="f(x, y)",
                new_signature="f(x)",
            ),
            "internal",
            "argument y removed",
        ),
        (
            row("removed", scope="dependency", old_exported=None, new_exported=None),
            None,
            None,
        ),
    ],
)
def test_change_labels(r: dict[str, Any], label: str | None, reason: str | None) -> None:
    assert labelled(r) == (label, reason)


def test_rows_must_come_from_a_diff_table() -> None:
    r = row("added")
    del r["change"], r["descriptor"]
    with pytest.raises(ValueError, match="missing change, descriptor"):
        label_rows([r])
    with pytest.raises(ValueError, match="rows must be objects"):
        label_rows([1])  # type: ignore[list-item]


def test_limma_top_table_f(build_version: BuildVersion) -> None:
    v3_66 = build_version("3.66.0", LIMMA_3_66)
    v3_68 = build_version("3.68.5", LIMMA_3_68)
    v4_0 = build_version("4.0.0", LIMMA_4_0)
    [changed] = label_rows(diff_indexes(v3_66, v3_68).rows)
    assert (changed["label"], changed["label_reason"]) == (
        "breaking",
        "argument fc removed; default of lfc changed from NULL to 0",
    )
    [removed] = label_rows(diff_indexes(v3_68, v4_0).rows)
    assert (removed["descriptor"], removed["label"]) == ("topTableF().", "breaking")


def test_markdown_summary() -> None:
    rows = label_rows(
        [
            row("removed", descriptor="g().", new_exported=None),
            row("added", descriptor="h().", old_exported=None, new_exported=False),
            row(
                "signature_changed",
                old_signature="f(x, op = `|`)",
                new_signature="f(x, op = `|`, n = 1)",
            ),
            row("added", scope="dependency", descriptor="sd().", old_exported=None),
        ]
    )
    assert render_markdown(rows) == (
        "## pkg 1.0 -> 2.0\n"
        "\n"
        "1 breaking, 1 additive, 1 internal, 1 dependency change.\n"
        "\n"
        "| label | change | symbol | reason |\n"
        "| --- | --- | --- | --- |\n"
        "| breaking | removed | `g().` | `exported symbol removed` |\n"
        "| additive | signature_changed | `f().` | `argument n added` |\n"
    )
    assert render_markdown([]) == "No changes.\n"


def _diff_json(build_version: BuildVersion, tmp_path: Path) -> Path:
    old = write_index(build_version("3.66.0", LIMMA_3_66), tmp_path / "old.scip")
    new = write_index(build_version("3.68.5", LIMMA_3_68), tmp_path / "new.scip")
    out = tmp_path / "diff.json"
    result = runner.invoke(app, ["diff", str(old), str(new), "-f", "json", "-o", str(out)])
    assert result.exit_code == 0, result.output
    return out


def test_cli_markdown_and_json(build_version: BuildVersion, tmp_path: Path) -> None:
    diff_file = _diff_json(build_version, tmp_path)
    result = runner.invoke(app, ["label", str(diff_file)])
    assert result.exit_code == 0, result.output
    assert "| breaking | signature_changed | `topTableF().` |" in result.output

    result = runner.invoke(app, ["label", str(diff_file), "-f", "json"])
    assert result.exit_code == 0, result.output
    [r] = json.loads(result.output)
    assert (r["label"], r["index_version"]) == ("breaking", "3.68.5")


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ('[{"symbol": "x"}]', "not a scip-r diff table: missing"),
        ("[1, 2]", "not a scip-r diff table: rows must be objects"),
        ('{"rows": []}', "expected a JSON list of diff rows"),
    ],
)
def test_cli_refuses_other_tables(tmp_path: Path, content: str, message: str) -> None:
    bad = tmp_path / "rows.json"
    bad.write_text(content)
    result = runner.invoke(app, ["label", str(bad)])
    assert result.exit_code == 2
    assert f"{bad}: {message}" in " ".join(result.output.split())


@pytest.mark.export
def test_parquet_round_trip(build_version: BuildVersion, tmp_path: Path) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    old = write_index(build_version("3.66.0", LIMMA_3_66), tmp_path / "old.scip")
    new = write_index(build_version("3.68.5", LIMMA_3_68), tmp_path / "new.scip")
    assert runner.invoke(app, ["diff", str(old), str(new), "-f", "parquet"]).exit_code == 0
    diff_file = tmp_path / "new.diff.parquet"

    result = runner.invoke(app, ["label", str(diff_file), "-f", "parquet"])
    assert result.exit_code == 0, result.output
    path = tmp_path / "new.diff.labels.parquet"
    assert f"label: 1 rows -> {path}" in result.output
    table = pq.read_table(path)
    assert table.column_names[-2:] == ["label", "label_reason"]
    assert table.column("label").to_pylist() == ["breaking"]
