"""Label the rows of a ``scip-r diff`` table by what they mean for callers.

:func:`label_rows` reads diff rows, as :func:`scipr.diff.diff_indexes`
returns them or as read back from the JSON or Parquet table, and adds

``label``
    ``breaking``, ``possibly_breaking``, ``additive``, ``cosmetic`` or
    ``internal`` for symbol rows. Dependency rows describe what the package
    uses rather than what it offers, so their label is null, as it is for a
    signature that is unknown or cannot be parsed.
``label_reason``
    what the label rests on, such as ``argument fc removed``.

A symbol is part of the API when it is exported: on the old side for a
removal, the new side for an addition, and both sides for a signature
change. Otherwise its rows are ``internal``. For API symbols:

- removed or unexported: ``breaking``, except a removed S4 or S7 method, which is
  ``possibly_breaking`` because a method for a parent class may still
  apply; added or newly exported: ``additive``.
- signature changes are compared argument by argument, following R's
  argument matching, and take the most severe finding. Positional calls
  reach every argument up to and including ``...`` (except ``value`` of a
  replacement function); arguments after ``...`` match by exact name only.

  - an argument removed is ``breaking``, or ``possibly_breaking`` when the
    new signature has ``...`` to take it;
  - an argument added without a default is ``possibly_breaking``: R only
    fails if the function uses it, and many check ``missing()``;
  - an argument added with a default is ``additive``, unless it lands
    before an existing argument that positional calls reach, after a
    ``...`` that used to pass it on, or its name and an existing one's are
    prefixes of each other (so an abbreviated name can match differently):
    then ``possibly_breaking``;
  - an argument moving into or out of positional reach, or the reachable
    arguments changing order, is ``possibly_breaking``;
  - a default removed or changed is ``possibly_breaking``, added
    ``additive``;
  - none of these (spacing, quote style, comments, the order of name-only
    arguments): ``cosmetic``.

Names and defaults are compared as tokens, so ``10`` and ``1e1`` differ.
The labels describe a change; deciding what to do about one is left to
whoever reads them.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tree_sitter import Node, Parser

from .diff import _code, _table, diff_schema
from .export import INDEX_COLUMNS, MissingExtraError, Row
from .package import R_LANGUAGE
from .parser import _decode

LABELS: tuple[str, ...] = ("breaking", "possibly_breaking", "additive", "cosmetic", "internal")
DOTS = "..."

_DIFF_COLUMNS = frozenset(
    {
        *INDEX_COLUMNS,
        "old_index_version",
        "scope",
        "change",
        "descriptor",
        "old_signature",
        "new_signature",
        "old_exported",
        "new_exported",
        "is_method",
    }
)


@dataclass(frozen=True)
class _Formal:
    name: str
    default: str | None  # as written
    tokens: tuple[str, ...] | None  # the default with spacing and quote style removed

    @property
    def required(self) -> bool:
        return self.default is None and self.name != DOTS


@dataclass(frozen=True)
class _Signature:
    formals: tuple[_Formal, ...]
    replacement: bool

    def reachable(self) -> list[str]:
        """Names a positional call can reach, in order."""
        names = [f.name for f in self.formals]
        if DOTS in names:
            names = names[: names.index(DOTS) + 1]
        return [n for n in names if not (self.replacement and n == "value")]


def _tokens(src: bytes, node: Node) -> Iterator[str]:
    if node.type == "string":
        content = next((c for c in node.children if c.type == "string_content"), None)
        yield '"' + (_decode(src, content) if content else "") + '"'
    elif node.child_count == 0:
        yield _decode(src, node)
    else:
        for child in node.children:
            yield from _tokens(src, child)


def _parse_signature(signature: str) -> _Signature | None:
    """``name(formal, formal = default, ...)``, or None if it does not parse."""
    src = signature.encode("utf-8")
    root = Parser(R_LANGUAGE).parse(src).root_node
    if root.has_error or root.named_child_count != 1 or root.named_children[0].type != "call":
        return None
    call = root.named_children[0]
    function, args = call.child_by_field_name("function"), call.child_by_field_name("arguments")
    formals: list[_Formal] = []
    for arg in args.named_children if args is not None else ():
        if arg.type != "argument":
            continue
        name, value = arg.child_by_field_name("name"), arg.child_by_field_name("value")
        if name is None:
            if value is None:
                return None
            name, value = value, None
        formals.append(
            _Formal(
                name=_decode(src, name).strip("`"),
                default=None if value is None else _decode(src, value),
                tokens=None if value is None else tuple(_tokens(src, value)),
            )
        )
    replacement = function is not None and _decode(src, function).strip("`").endswith("<-")
    return _Signature(tuple(formals), replacement)


def _prefix_clash(name: str, others: Iterable[str]) -> str | None:
    """An argument that an abbreviated name could now confuse with ``name``.

    Callers abbreviating ``other`` reach ``name`` instead when ``name`` is a
    prefix of it, and become ambiguous when ``name`` extends it, unless
    ``other`` is one character long and has no shorter abbreviation.
    """
    return next(
        (o for o in others if o.startswith(name) or (name.startswith(o) and len(o) > 1)), None
    )


def _signature_findings(old: _Signature, new: _Signature) -> Iterator[tuple[str, str]]:
    before = {f.name: f for f in old.formals}
    after = {f.name: f for f in new.formals}
    old_reach, new_reach = old.reachable(), new.reachable()
    for name in before:
        if name not in after:
            if DOTS in after:
                yield "possibly_breaking", f"argument {name} removed, now taken by ..."
            else:
                yield "breaking", f"argument {name} removed"

    partial = [n for n in new_reach if n != DOTS and n in before]
    for f in new.formals:
        if f.name in before:
            continue
        if f.required:
            yield "possibly_breaking", f"argument {f.name} added without a default"
            continue
        reach = new_reach.index(f.name) + 1 if f.name in new_reach else len(new_reach)
        later = next((n for n in new_reach[reach:] if n in before), None)
        clash = _prefix_clash(f.name, partial) if f.name in new_reach else None
        if later is not None:
            yield "possibly_breaking", f"argument {f.name} inserted before {later}"
        elif f.name not in new_reach and DOTS in before:
            yield (
                "possibly_breaking",
                f"argument {f.name} added after ..., which used to pass it on",
            )
        elif clash is not None and f.name != DOTS:
            yield "possibly_breaking", f"argument {f.name} added, sharing a prefix with {clash}"
        else:
            yield "additive", f"argument {f.name} added"

    for name in before:
        if name in after and (name in old_reach) != (name in new_reach):
            if name in new_reach:
                yield "possibly_breaking", f"argument {name} now reached by position"
            else:
                yield "possibly_breaking", f"argument {name} now after ..., matched by name only"
    kept = [n for n in old_reach if n in new_reach]
    if kept != [n for n in new_reach if n in kept]:
        yield "possibly_breaking", "arguments reordered"

    for f in new.formals:
        was = before.get(f.name)
        if was is None or was.tokens == f.tokens:
            continue
        if was.default is None:
            yield "additive", f"default added for {f.name}"
        elif f.default is None:
            yield "possibly_breaking", f"default of {f.name} removed"
        else:
            yield (
                "possibly_breaking",
                f"default of {f.name} changed from {was.default} to {f.default}",
            )


def _signature_label(
    old_signature: str | None, new_signature: str | None
) -> tuple[str | None, str]:
    if not old_signature or not new_signature:
        return None, "signature unknown"
    old, new = _parse_signature(old_signature), _parse_signature(new_signature)
    if old is None or new is None:
        return None, "signature could not be parsed"
    findings = sorted(_signature_findings(old, new), key=lambda f: LABELS.index(f[0]))
    if not findings:
        return "cosmetic", "no change visible to callers"
    return findings[0][0], "; ".join(reason for _, reason in findings)


def _label(row: Row) -> tuple[str | None, str | None]:
    if row["scope"] != "symbol":
        return None, None
    change = row["change"]
    if change == "unexported":
        return "breaking", "no longer exported"
    if change == "exported":
        return "additive", "newly exported"
    if change == "signature_changed":
        label, reason = _signature_label(row["old_signature"], row["new_signature"])
        if label is not None and not (row["old_exported"] and row["new_exported"]):
            label = "internal"
        return label, reason
    if not (row["old_exported"] if change == "removed" else row["new_exported"]):
        return "internal", "not exported"
    if change == "removed" and row["is_method"]:
        return "possibly_breaking", "exported method removed; a parent class's method may apply"
    if change == "removed":
        return "breaking", "exported symbol removed"
    return "additive", "exported symbol added"


def label_rows(rows: Iterable[Row]) -> list[Row]:
    """``rows`` of a diff table, each with ``label`` and ``label_reason`` added.

    Raises:
        ValueError: if the rows are not those of a diff table.
    """
    out: list[Row] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("not a scip-r diff table: rows must be objects")
        missing = _DIFF_COLUMNS - row.keys()
        if missing:
            raise ValueError(f"not a scip-r diff table: missing {', '.join(sorted(missing))}")
        label, reason = _label(row)
        out.append({**row, "label": label, "label_reason": reason})
    return out


def read_diff(path: Path | str) -> list[Row]:
    """The rows of a diff table written as ``.json`` or ``.parquet``."""
    path = Path(path)
    if path.suffix == ".parquet":
        try:
            import pyarrow.parquet as pq
        except ImportError as e:
            raise MissingExtraError("pyarrow") from e
        rows: list[Row] = pq.read_table(path).to_pylist()
        return rows
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("expected a JSON list of diff rows")
    return data


# ---- markdown ---------------------------------------------------------------------


def render_markdown(rows: list[Row]) -> str:
    """Counts per label, then the labelled symbol rows, internal ones left out."""
    if not rows:
        return "No changes.\n"
    first = rows[0]
    lines = [
        f"## {first['index_package']} {first['old_index_version']} -> {first['index_version']}",
        "",
    ]
    counts = {label: sum(r["label"] == label for r in rows) for label in LABELS}
    summary = [f"{n} {label.replace('_', ' ')}" for label, n in counts.items() if n]
    unlabelled = sum(r["scope"] == "symbol" and r["label"] is None for r in rows)
    if unlabelled:
        summary.append(f"{unlabelled} unlabelled")
    dependencies = sum(r["scope"] == "dependency" for r in rows)
    if dependencies:
        summary.append(f"{dependencies} dependency change{'' if dependencies == 1 else 's'}")
    lines.append(", ".join(summary) + ".")

    order = {label: i for i, label in enumerate(LABELS)}
    shown = sorted(
        (r for r in rows if r["scope"] == "symbol" and r["label"] != "internal"),
        key=lambda r: order.get(r["label"], len(LABELS)),
    )
    if shown:
        lines.append("")
        lines += _table(
            ["label", "change", "symbol", "reason"],
            [
                [
                    (r["label"] or "").replace("_", " "),
                    r["change"],
                    _code(r["descriptor"]),
                    _code(r["label_reason"]) if r["label_reason"] else "",
                ]
                for r in shown
            ],
        )
    return "\n".join(lines) + "\n"


# ---- Arrow / Parquet --------------------------------------------------------------


def labels_schema() -> Any:
    """:func:`scipr.diff.diff_schema` plus ``label`` and ``label_reason``."""
    try:
        import pyarrow as pa
    except ImportError as e:
        raise MissingExtraError("pyarrow") from e

    return (
        diff_schema()
        .append(pa.field("label", pa.string()))
        .append(pa.field("label_reason", pa.string()))
    )


def write_labels_parquet(rows: list[Row], path: Path | str) -> Path:
    """Write labelled diff rows to one Parquet file and return its path."""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as e:
        raise MissingExtraError("pyarrow") from e

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=labels_schema()), out, compression="zstd")
    return out
