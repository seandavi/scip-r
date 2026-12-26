"""Compare two indexes of the same package.

:func:`diff_indexes` matches what each index defines and references and
returns one row per change. Symbol strings embed the package version, so
matching is on the descriptor (``f().``, ``show(A).``, ``Foo#``), never on
the raw string. ``f().`` and ``f.`` match each other: both are the binding
``f``, and which one the indexer writes depends on whether it could tell
that the right-hand side is a function. Backticks are ignored too, so a
name defined as a quoted string or in backticks is the same symbol.

Two scopes:

``symbol``
    symbols the package defines (top level, S4 classes and methods, R6 and
    reference-class members): ``added``, ``removed``, ``exported``,
    ``unexported`` and ``signature_changed``. A signature that is null on
    either side is unknown, not changed, so it yields no row. When a name
    is defined more than once, the last definition in collation order
    wins, as it does in R.
``dependency``
    symbols of other packages that the code references, matched on package
    and descriptor: ``added``, ``removed`` and ``version_changed``.
    References that the static pass could only guess carry
    ``guessed = true``. Versions are compared only when both are known,
    which in practice means both indexes went through ``scip-r resolve``.

Every row carries the index columns of the *new* index, so a diff sits
with the release it describes, plus ``old_index_version`` and
``old_resolve_run_id`` from the old one. The parsed symbol columns describe
the new symbol, or the old one for removals.

:func:`render_markdown` is a readable view of the same rows. The Parquet
writer needs the optional ``export`` extra.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import scip_pb2 as scip
from .export import (
    INDEX_COLUMNS,
    MissingExtraError,
    Row,
    index_columns,
    symbol_columns,
    symbol_fields,
)
from .parser import EXPORTED_DOC, signature_of
from .symbols import UNKNOWN_VERSION, parse_symbol

# Also the order of the rows in the markdown summary.
CHANGES: tuple[str, ...] = (
    "removed",
    "added",
    "unexported",
    "exported",
    "signature_changed",
    "version_changed",
)


@dataclass(frozen=True)
class _Definition:
    symbol: str
    relative_path: str
    signature: str | None
    exported: bool


@dataclass(frozen=True)
class _Reference:
    symbol: str
    guessed: bool


@dataclass(frozen=True)
class IndexDiff:
    """The changes between two indexes of one package."""

    package: str | None
    old_version: str | None
    new_version: str | None
    rows: list[Row]


def _binding(descriptor: str) -> str:
    key = descriptor.replace("`", "")
    return key[: -len("().")] + "." if key.endswith("().") else key


def _definitions(index: scip.Index) -> dict[str, _Definition]:
    out: dict[str, _Definition] = {}
    for doc in index.documents:
        for info in doc.symbols:
            descriptor = parse_symbol(info.symbol).descriptor
            if descriptor is None:
                continue
            out[_binding(descriptor)] = _Definition(
                symbol=info.symbol,
                relative_path=doc.relative_path,
                signature=signature_of(info).text or None,
                exported=EXPORTED_DOC in info.documentation,
            )
    return out


def _references(index: scip.Index, package: str | None) -> dict[tuple[str, str], _Reference]:
    out: dict[tuple[str, str], _Reference] = {}
    for info in index.external_symbols:
        p = parse_symbol(info.symbol)
        if p.package is None or p.descriptor is None or p.package == package:
            continue
        out[(p.package, _binding(p.descriptor))] = _Reference(
            symbol=info.symbol,
            guessed=any("guessed" in d for d in info.documentation),
        )
    return out


def _symbol_row(change: str, old: _Definition | None, new: _Definition | None) -> Row:
    current = new or old
    assert current is not None
    return {
        "scope": "symbol",
        "change": change,
        "relative_path": current.relative_path,
        "old_symbol": old.symbol if old else None,
        "new_symbol": new.symbol if new else None,
        "old_signature": old.signature if old else None,
        "new_signature": new.signature if new else None,
        "old_exported": old.exported if old else None,
        "new_exported": new.exported if new else None,
        "guessed": None,
        **symbol_columns(current.symbol),
    }


def _dependency_row(change: str, old: _Reference | None, new: _Reference | None) -> Row:
    current = new or old
    assert current is not None
    return {
        "scope": "dependency",
        "change": change,
        "relative_path": None,
        "old_symbol": old.symbol if old else None,
        "new_symbol": new.symbol if new else None,
        "old_signature": None,
        "new_signature": None,
        "old_exported": None,
        "new_exported": None,
        "guessed": current.guessed,
        **symbol_columns(current.symbol),
    }


def _symbol_changes(old: dict[str, _Definition], new: dict[str, _Definition]) -> Iterator[Row]:
    for descriptor in sorted(old.keys() | new.keys()):
        a, b = old.get(descriptor), new.get(descriptor)
        if a is None or b is None:
            yield _symbol_row("added" if a is None else "removed", a, b)
            continue
        if a.exported != b.exported:
            yield _symbol_row("exported" if b.exported else "unexported", a, b)
        if a.signature and b.signature and a.signature != b.signature:
            yield _symbol_row("signature_changed", a, b)


def _dependency_changes(
    old: dict[tuple[str, str], _Reference], new: dict[tuple[str, str], _Reference]
) -> Iterator[Row]:
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        if a is None or b is None:
            yield _dependency_row("added" if a is None else "removed", a, b)
            continue
        va, vb = parse_symbol(a.symbol).version, parse_symbol(b.symbol).version
        if UNKNOWN_VERSION not in (va, vb) and va != vb:
            yield _dependency_row("version_changed", a, b)


def diff_indexes(old: scip.Index, new: scip.Index) -> IndexDiff:
    """Changes from ``old`` to ``new``, two indexes of the same package.

    Raises:
        ValueError: if the indexes are of different packages.
    """
    old_cols, new_cols = index_columns(old), index_columns(new)
    package = new_cols["index_package"]
    if old_cols["index_package"] != package:
        raise ValueError(
            f"cannot diff different packages: {old_cols['index_package']} and {package}"
        )
    common = {
        **new_cols,
        "old_index_version": old_cols["index_version"],
        "old_resolve_run_id": old_cols["resolve_run_id"],
    }
    changes = [
        *_symbol_changes(_definitions(old), _definitions(new)),
        *_dependency_changes(_references(old, package), _references(new, package)),
    ]
    return IndexDiff(
        package=package,
        old_version=old_cols["index_version"],
        new_version=new_cols["index_version"],
        rows=[{**common, **r} for r in changes],
    )


# ---- markdown ---------------------------------------------------------------------


def _code(text: str) -> str:
    """``text`` as an inline code span that is safe inside a table cell."""
    text = " ".join(text.splitlines()).replace("|", "\\|")
    n = 1
    while "`" * n in text:
        n += 1
    fence = "`" * n
    pad = " " if n > 1 else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _symbol_cells(row: Row) -> list[str]:
    exported = row["new_exported"] if row["new_exported"] is not None else row["old_exported"]
    before = after = ""
    if row["change"] == "signature_changed":
        before, after = _code(row["old_signature"]), _code(row["new_signature"])
    return [
        row["change"],
        _code(row["descriptor"]),
        "yes" if exported else "no",
        _code(row["relative_path"]),
        before,
        after,
    ]


def _dependency_cells(row: Row) -> list[str]:
    before = after = ""
    if row["change"] == "version_changed":
        before = parse_symbol(row["old_symbol"]).version or ""
        after = parse_symbol(row["new_symbol"]).version or ""
    package = f"{row['package']} (guessed)" if row["guessed"] else row["package"]
    return [row["change"], package, _code(row["descriptor"]), before, after]


def _count(n: int, scope: str) -> str:
    return f"{n} {scope} change{'' if n == 1 else 's'}"


def _table(header: list[str], cells: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    lines.extend("| " + " | ".join(c) + " |" for c in cells)
    return lines


def render_markdown(diff: IndexDiff) -> str:
    """A markdown summary of ``diff``: counts, then one table per scope."""
    order = {c: i for i, c in enumerate(CHANGES)}

    def scoped(scope: str) -> list[Row]:
        rows = [r for r in diff.rows if r["scope"] == scope]
        return sorted(rows, key=lambda r: order[r["change"]])

    symbols, dependencies = scoped("symbol"), scoped("dependency")
    lines = [f"## {diff.package} {diff.old_version} -> {diff.new_version}", ""]
    if not diff.rows:
        lines.append("No changes.")
        return "\n".join(lines) + "\n"
    lines.append(f"{_count(len(symbols), 'symbol')}, {_count(len(dependencies), 'dependency')}.")
    if symbols:
        lines += ["", "### Symbols", ""]
        lines += _table(
            ["change", "symbol", "exported", "file", "before", "after"],
            [_symbol_cells(r) for r in symbols],
        )
    if dependencies:
        lines += ["", "### Dependencies", ""]
        lines += _table(
            ["change", "package", "symbol", "before", "after"],
            [_dependency_cells(r) for r in dependencies],
        )
    return "\n".join(lines) + "\n"


# ---- Arrow / Parquet --------------------------------------------------------------


def diff_schema() -> Any:
    """The fixed Arrow schema of the diff table."""
    try:
        import pyarrow as pa
    except ImportError as e:
        raise MissingExtraError("pyarrow") from e

    return pa.schema(
        [
            *((c, pa.string()) for c in INDEX_COLUMNS),
            ("old_index_version", pa.string()),
            ("old_resolve_run_id", pa.string()),
            ("scope", pa.string()),
            ("change", pa.string()),
            ("relative_path", pa.string()),
            ("old_symbol", pa.string()),
            ("new_symbol", pa.string()),
            ("old_signature", pa.string()),
            ("new_signature", pa.string()),
            ("old_exported", pa.bool_()),
            ("new_exported", pa.bool_()),
            ("guessed", pa.bool_()),
            *symbol_fields(pa),
        ]
    )


def diff_to_arrow(diff: IndexDiff) -> Any:
    """The diff rows as a ``pyarrow.Table`` with :func:`diff_schema`."""
    try:
        import pyarrow as pa
    except ImportError as e:
        raise MissingExtraError("pyarrow") from e

    return pa.Table.from_pylist(diff.rows, schema=diff_schema())


def write_diff_parquet(diff: IndexDiff, path: Path | str) -> Path:
    """Write the diff table to one Parquet file and return its path."""
    try:
        import pyarrow.parquet as pq
    except ImportError as e:
        raise MissingExtraError("pyarrow") from e

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(diff_to_arrow(diff), out, compression="zstd")
    return out
