"""Static symbol extraction for R source, emitted as a SCIP index.

Design notes (see README for the full write-up):

- Parsing is done with tree-sitter-r. No R interpreter is invoked, so this
  works on any R source tree without installing the package or its
  dependencies.
- Symbol resolution is heuristic, not semantic. It knows about:
    * top-level assignments (``<-``, ``=``, ``<<-``, ``->``, ``->>``,
      chained, string-literal targets) -- package-level SCIP symbols
    * ``setClass``/``setRefClass``/``R6Class``/S7 ``new_class`` (classes),
      ``setGeneric`` and S7 ``new_generic`` (generics), ``setMethod`` and S7
      ``method<-`` (methods, also in a top-level ``local()``) and the members
      of R6 / reference classes and S7 properties (``Class#name``)
    * NAMESPACE: exported symbols are marked, ``importFrom`` names resolve
      to their package, ``S3method`` registrations link methods to generics
    * function parameters, ``for``-loop variables and in-body assignments
      -- SCIP "local" symbols, scoped to one function
    * full call signatures (every formal and its default) of functions,
      generics, S4 methods and R6/RC methods, in
      ``SymbolInformation.signature_documentation``
    * ``pkg::fun`` / ``pkg:::fun`` -- references to external symbols; the
      ``:::`` form is recorded on the occurrence
    * runtime S3 registration (``registerS3method``, ``.S3method``,
      ``s3_register``, ``register_s3_method``): literal arguments link the
      method to its generic like NAMESPACE ``S3method``; every call site
      carries a diagnostic, flagged unresolved when the arguments are not
      literal
    * writes into a namespace (``assign(envir = asNamespace("pkg"))``,
      ``assignInNamespace``, ``unlockBinding``) with a literal name are
      ``WriteAccess`` occurrences on the target symbol, with a diagnostic
      when the namespace is another package's
    * replacement calls: ``f(x) <- v`` is a call to ``f<-``
    * bare calls to names that resolve to nothing above are treated as
      calls into "base" R and flagged as guesses; ``scip-r resolve`` can
      replace them with real answers.
- What it does NOT do: S3/S4/R6 dispatch at call sites, ``library()``-driven
  scope changes, NSE-aware argument matching, or version pinning of
  external symbols. Treat this as "go to a plausible definition".
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict, cast

from tree_sitter import Node, Parser

from . import scip_pb2 as scip
from .package import (
    R_ESCAPES,
    R_LANGUAGE,
    NamespaceInfo,
    PackageInfo,
    S3Method,
    find_r_files,
    identifier_name,
    provenance,
    read_description,
    read_namespace,
    string_value,
)
from .symbols import (
    UNKNOWN_MANAGER,
    UNKNOWN_VERSION,
    class_descriptor,
    descriptor_for,
    member_descriptor,
    method_descriptor,
    symbol_string,
)

__all__ = [
    "GUESSED_NOTE",
    "GUESSED_PACKAGE",
    "DocumentIndexer",
    "GuessedPosition",
    "PackageInfo",
    "ParseDiagnostic",
    "TopLevelSymbol",
    "build_index",
    "collect_diagnostics",
    "collect_top_level_symbols",
    "find_r_files",
    "read_description",
]

ASSIGN_OPS = frozenset({"<-", "="})
# ``<<-`` writes to an enclosing/global scope; we still treat the LHS name as
# a definition site the first time we see it.
ASSIGN_OPS_ALL = ASSIGN_OPS | {"<<-"}
RIGHT_ASSIGN_OPS = frozenset({"->", "->>"})

GUESSED_PACKAGE = "base"
GUESSED_NOTE = "(unresolved call target; guessed to be base/attached R, not confirmed)"
IMPORTED_NOTE = "(imported via NAMESPACE importFrom)"
S3_GENERIC_NOTE = "(generic of an S3 method registered in NAMESPACE; package guessed)"
S3_DYNAMIC_NOTE = "(generic of an S3 method registered at runtime; package guessed)"
NAMESPACE_WRITE_NOTE = "(binding written at runtime from another package)"

# Diagnostic codes attached to occurrences (``Diagnostic.source`` is "scip-r").
DIAG_S3_REGISTRATION = "s3-dynamic-registration"
DIAG_S3_REGISTRATION_UNRESOLVED = "s3-dynamic-registration-unresolved"
DIAG_NAMESPACE_WRITE = "namespace-write"

# Runtime S3 registration calls -> their formals, in R's argument order.
# ``s3_register`` is the vctrs/rlang standalone helper (generic given as
# "pkg::generic"); ``register_s3_method`` is the older helper copied into
# many tidyverse packages. Both default the method to ``generic.class``.
S3_REGISTRARS: dict[str, tuple[str, ...]] = {
    "registerS3method": ("genname", "class", "method", "envir"),
    ".S3method": ("generic", "class", "method"),
    "s3_register": ("generic", "class", "method"),
    "register_s3_method": ("pkg", "generic", "class", "fun"),
}
_REGISTRAR_BYTES = tuple(n.encode() for n in S3_REGISTRARS)
# Calls that write a binding into an environment that may be a namespace.
NAMESPACE_WRITERS: dict[str, tuple[str, ...]] = {
    "assign": ("x", "value", "pos", "envir", "inherits", "immediate"),
    "assignInNamespace": ("x", "value", "ns", "pos", "envir"),
    "unlockBinding": ("sym", "env"),
}
LOOP_NODES = frozenset({"for_statement", "while_statement", "repeat_statement"})
# What can be modified in place: ``f(x) <- v``, ``x[i] <- v``, ``x[[i]] <- v``,
# ``x$a <- v`` and ``x@a <- v``.
REPLACEMENT_TARGETS = frozenset({"call", "subset", "subset2", "extract_operator"})
LITERAL_NODES = frozenset(
    {"string", "integer", "float", "complex", "true", "false", "null", "na", "inf", "nan"}
)
EXPORTED_DOC = "@export"

# Calls that define classes, generics and methods. Recognised by name only
# (``methods::setClass`` works too); a package that shadows these names will
# get odd results, which is acceptable.
# Class definers: system, the argument naming the class, and the arguments
# whose ``list(...)`` entries are members.
CLASS_DEFINERS = {
    "setClass": ("S4", "Class", ()),
    "setRefClass": ("RC", "Class", ("methods", "fields")),
    "R6Class": ("R6", "classname", ("public", "private", "active")),
    "new_class": ("S7", "name", ("properties",)),
}
S7_CLASS_FORMALS = (
    "name",
    "parent",
    "package",
    "properties",
    "abstract",
    "constructor",
    "validator",
)
GENERIC_DEFINERS = frozenset({"setGeneric"})
S7_GENERIC_DEFINERS = frozenset({"new_generic"})
METHOD_DEFINERS = frozenset({"setMethod"})
# Calls that return the value of their first formal, so a definer wrapped in
# one still defines: ``x <- suppressMessages(R6Class("x"))``. Not ``local``,
# whose block has a scope of its own.
VALUE_WRAPPERS = {
    "suppressMessages": ("expr", "classes"),
    "suppressWarnings": ("expr", "classes"),
    "invisible": ("x",),
}
SELF_NAMES = frozenset({"self", "private", ".self"})

Range = tuple[int, ...]


class ParseDiagnostic(TypedDict):
    """A place where tree-sitter could not parse the source.

    ``kind`` is ``"error"`` for an ``ERROR`` node (unexpected tokens) or
    ``"missing"`` for a token the parser had to invent to recover.
    Occurrences inside error regions are still emitted where the walker
    can make sense of them, so counts here measure how much of a file the
    index may be wrong about, not how much was skipped.
    """

    file: str
    line: int
    character: int
    end_line: int
    end_character: int
    kind: str


def collect_diagnostics(root: Node, relative_path: str) -> list[ParseDiagnostic]:
    """Every ``ERROR`` or missing node under ``root``. Cheap when the tree
    has no errors (``root.has_error`` short-circuits)."""
    if not root.has_error:
        return []
    out: list[ParseDiagnostic] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            (sl, sc), (el, ec) = node.start_point, node.end_point
            out.append(
                {
                    "file": relative_path,
                    "line": sl,
                    "character": sc,
                    "end_line": el,
                    "end_character": ec,
                    "kind": "missing" if node.is_missing else "error",
                }
            )
            if node.is_missing:
                continue
        stack.extend(reversed(node.children))
    out.sort(key=lambda d: (d["line"], d["character"]))
    return out


class GuessedPosition(TypedDict):
    """A call site whose target scip-r could only guess.

    ``enclosing`` is the name of the top-level function the call sits in,
    or ``None`` for top-level code.
    """

    file: str
    line: int
    character: int
    name: str
    enclosing: str | None


def _node_range(node: Node) -> Range:
    """SCIP ranges are ``[start_line, start_col, end_line, end_col]``,
    0-based, with ``end_line`` omitted when it equals ``start_line``."""
    sr, sc = node.start_point
    er, ec = node.end_point
    if sr == er:
        return (sr, sc, ec)
    return (sr, sc, er, ec)


def _decode(src: bytes, node: Node) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _name(src: bytes, node: Node) -> str:
    """The R name an identifier node spells (backticks and escapes undone)."""
    return identifier_name(_decode(src, node))


def signature_of(info: scip.SymbolInformation) -> scip.Signature:
    """``info.signature_documentation``, typed. The generated stub declares
    the field as ``Signature`` inside ``SymbolInformation``, where that name
    resolves to the ``Kind.Signature`` enum member, not the message."""
    return cast(scip.Signature, info.signature_documentation)


# ---- function signatures --------------------------------------------------------

_SYNTACTIC_NAME_RE = re.compile(r"^(?:(?:[A-Za-z]|\.[._A-Za-z])[._A-Za-z0-9]*|\.)$")
_RESERVED_WORDS = frozenset(
    {
        "if", "else", "repeat", "while", "function", "for", "next", "break", "in",
        "TRUE", "FALSE", "NULL", "Inf", "NaN", "NA", "NA_integer_", "NA_real_",
        "NA_character_", "NA_complex_",
    }
)  # fmt: skip


def _display_name(name: str) -> str:
    """``name`` as R would print it in a call: backticked unless syntactic."""
    if _SYNTACTIC_NAME_RE.fullmatch(name) and name not in _RESERVED_WORDS:
        return name
    escaped = name.replace("\\", "\\\\").replace("`", "\\`")
    for code, char in R_ESCAPES.items():
        escaped = escaped.replace(char, "\\" + code)
    return f"`{escaped}`"


def _atoms(node: Node) -> list[Node]:
    """Nodes requiring special rendering, in source order.

    Identifiers, like strings, can contain quoted whitespace and escapes.
    Brace blocks need statement separators rather than whitespace folding.
    """
    if node.type in ("string", "comment", "identifier", "braced_expression"):
        return [node]
    out: list[Node] = []
    for child in node.children:
        out.extend(_atoms(child))
    return out


_BREAK = "\0"  # R source cannot contain NUL, so it is safe as a marker
_LINE_BREAK_RE = re.compile(r"[ \t]*\r?\n\s*")
_FOLD_RE = re.compile(r"[ \t]*\0[\s\0]*")
_FOLD_TIGHT_RE = re.compile(r"(?<=[(\[{])\0|\0(?=[)\]},])")


def _compact_source(src: bytes, node: Node) -> str:
    """Source text of an expression on one line: comments dropped and line
    breaks (with their indentation) folded into a single space, or into
    nothing next to brackets. Brace-block statements are joined with
    semicolons. Other in-line spacing and quoted tokens are kept verbatim.
    """
    if node.type == "braced_expression":
        statements = (child for child in node.named_children if child.type != "comment")
        return "{" + "; ".join(_compact_source(src, child) for child in statements) + "}"
    parts: list[str] = []
    pos = node.start_byte
    for atom in _atoms(node):
        parts.append(
            _LINE_BREAK_RE.sub(_BREAK, src[pos : atom.start_byte].decode("utf-8", "replace"))
        )
        if atom.type == "comment":
            parts.append(_BREAK)
        elif atom.type == "braced_expression":
            parts.append(_compact_source(src, atom))
        else:
            parts.append(_decode(src, atom))
        pos = atom.end_byte
    parts.append(_LINE_BREAK_RE.sub(_BREAK, src[pos : node.end_byte].decode("utf-8", "replace")))
    text = _FOLD_RE.sub(_BREAK, "".join(parts)).strip(_BREAK)
    return _FOLD_TIGHT_RE.sub("", text).replace(_BREAK, " ")


def _formals(src: bytes, fn: Node) -> tuple[str, ...]:
    """Formals of a ``function_definition`` node as ``name`` or
    ``name = default`` strings, in declaration order."""
    params = fn.child_by_field_name("parameters")
    out: list[str] = []
    if params is None:
        return ()
    for p in params.children:
        if p.type != "parameter":
            continue
        name = p.child_by_field_name("name")
        if name is None:
            continue
        default = p.child_by_field_name("default")
        formal = _decode(src, name)
        if default is not None:
            formal += " = " + _compact_source(src, default)
        out.append(formal)
    return tuple(out)


# ---- symbol table ----------------------------------------------------------------


@dataclass
class TopLevelSymbol:
    name: str
    kind: str  # function, value, class, method, member_function, member_field
    signature: str
    file: Path
    range: Range
    disambiguator: str | None = None  # S4 method signature classes, joined by ","
    owner: str | None = None  # class name for member_* kinds
    private: bool = False  # member_* kinds: in an R6 ``private`` list
    generator: str | None = None  # class kind: variable holding an R6/RC/S7 generator
    contains: tuple[str, ...] = ()  # class kind: superclasses (S4 contains / R6, S7 parent)
    exported: bool | None = None  # None when the package has no NAMESPACE
    # Rendered formals (``"x"``, ``"na.rm = TRUE"``, ``"..."``) when the
    # definition is a literal ``function(...)``; None when source can't say.
    formals: tuple[str, ...] | None = None
    formals_from: str | None = None  # S4 method: top-level function given as its definition

    @property
    def signature_text(self) -> str | None:
        """``name(formal, formal = default, ...)``, or None without formals."""
        if self.formals is None:
            return None
        return f"{_display_name(self.name)}({', '.join(self.formals)})"

    @property
    def is_function(self) -> bool:
        return self.kind in ("function", "method", "member_function")

    @property
    def descriptor(self) -> str:
        if self.kind == "class":
            return class_descriptor(self.name)
        if self.kind == "method":
            return method_descriptor(self.name, (self.disambiguator or "").split(","))
        if self.kind in ("member_function", "member_field"):
            return member_descriptor(
                self.owner or "", self.name, is_function=self.kind == "member_function"
            )
        return descriptor_for(self.name, is_function=self.is_function)

    @property
    def scip_kind(self) -> Any:
        k = scip.SymbolInformation.Kind
        return {
            "function": k.Function,
            "method": k.Method,
            "member_function": k.Method,
            "member_field": k.Field,
            "class": k.Class,
        }.get(self.kind, k.Variable)


def _symbol_key(
    kind: str, name: str, disambiguator: str | None = None, owner: str | None = None
) -> str:
    """Key into the top-level table. Plain names (functions and values) are
    keyed by name alone, since that is what call sites use; classes, S4
    methods and members live in separate R namespaces and get a prefix."""
    if kind == "class":
        return f"class:{name}"
    if kind == "method":
        return f"method:{name}({disambiguator or ''})"
    if kind in ("member_function", "member_field"):
        return f"member:{owner}#{name}"
    return name


@dataclass(frozen=True)
class ExternalRef:
    package: str
    name: str
    is_call: bool
    guessed: bool  # True if resolved by base-R fallback rather than pkg::fn
    # namespace_operator | importFrom | guess | S3method | S3register | namespace_write
    via: str = "namespace_operator"
    descriptor_override: str | None = None  # for class references

    @property
    def symbol(self) -> str:
        desc = self.descriptor_override or descriptor_for(self.name, is_function=self.is_call)
        return symbol_string(self.package, UNKNOWN_VERSION, desc, manager=UNKNOWN_MANAGER)

    @property
    def documentation(self) -> str:
        doc = f"{self.package}::{_display_name(self.name)}"
        if self.via == "guess":
            return f"{doc}  {GUESSED_NOTE}"
        if self.via == "importFrom":
            return f"{doc}  {IMPORTED_NOTE}"
        if self.via == "S3method" and self.guessed:
            return f"{doc}  {S3_GENERIC_NOTE}"
        if self.via == "S3register" and self.guessed:
            return f"{doc}  {S3_DYNAMIC_NOTE}"
        if self.via == "namespace_write":
            return f"{doc}  {NAMESPACE_WRITE_NOTE}"
        return doc


class LocalCounter:
    """Per-document counter backing SCIP ``local N`` symbol ids."""

    def __init__(self) -> None:
        self._n = 0

    def next(self) -> int:
        n = self._n
        self._n += 1
        return n


@dataclass
class Scope:
    """One function's local names -> SCIP local symbol id."""

    counter: LocalCounter
    names: dict[str, str] = field(default_factory=dict)

    def define(self, name: str) -> str:
        if name in self.names:
            return self.names[name]
        sym = f"local {self.counter.next()}"
        self.names[name] = sym
        return sym

    def get(self, name: str) -> str | None:
        return self.names.get(name)


# ---- syntax helpers ---------------------------------------------------------------


@dataclass(frozen=True)
class Assignment:
    target: Node  # the node the definition occurrence is attached to
    name: str
    value: Node


def _target_name(src: bytes, node: Node) -> str | None:
    """Name bound by an assignment target: a bare identifier (backticked
    names parse as identifiers too), or a string literal, which R accepts
    for operator and replacement-function definitions such as
    ``"%+%" <- function(a, b) ...`` and ``"foo<-" <- function(x, value) ...``.
    """
    if node.type == "identifier":
        return _name(src, node)
    if node.type == "string":
        return _string_value(src, node)
    return None


def _assign_call_parts(src: bytes, node: Node) -> Assignment | None:
    """``assign("name", value)`` with a literal name (common for S3 methods
    on operators, e.g. ``assign("[.RGList", function(...) ...)``)."""
    if node.type != "call" or _call_name(src, node) != "assign":
        return None
    args = _call_args(src, node)
    named = {n: v for n, v in args if n is not None}
    positional = [v for n, v in args if n is None]
    target = named.get("x", positional[0] if positional else None)
    value = named.get("value", positional[1] if len(positional) > 1 else None)
    if target is None or value is None or target.type != "string":
        return None
    if any(n in ("envir", "pos") for n in named):
        return None  # assigning somewhere other than the namespace
    name = _string_value(src, target)
    if name is None:
        return None
    return Assignment(target=target, name=name, value=value)


def _assignment_parts(src: bytes, node: Node) -> Assignment | None:
    """If ``node`` is ``name <op> value`` (or ``value -> name``) with a
    simple name on the target side, or ``assign("name", value)``, describe
    it; else ``None``.

    Targets such as ``names(x) <- v``, ``x[i] <- v`` or ``obj$field <- v``
    bind no new name; see :func:`_replacement_target`.
    """
    if node.type == "call":
        return _assign_call_parts(src, node)
    if node.type != "binary_operator":
        return None
    op = node.child_by_field_name("operator")
    lhs = node.child_by_field_name("lhs")
    rhs = node.child_by_field_name("rhs")
    if op is None or lhs is None or rhs is None:
        return None
    if op.type in ASSIGN_OPS_ALL:
        target, value = lhs, rhs
    elif op.type in RIGHT_ASSIGN_OPS:
        target, value = rhs, lhs
    else:
        return None
    name = _target_name(src, target)
    if name is None:
        return None
    return Assignment(target=target, name=name, value=value)


def _replacement_target(node: Node) -> Node | None:
    """Target of an assignment that modifies part of an object:
    ``names(x)`` in ``names(x) <- v``, ``x$a`` in ``v -> x$a``."""
    op = node.child_by_field_name("operator")
    if op is None:
        return None
    if op.type in ASSIGN_OPS_ALL:
        target = node.child_by_field_name("lhs")
    elif op.type in RIGHT_ASSIGN_OPS:
        target = node.child_by_field_name("rhs")
    else:
        return None
    return target if target is not None and target.type in REPLACEMENT_TARGETS else None


def _callee(node: Node) -> Node | None:
    """Function node of a ``call``, unwrapping parentheses: ``(f)(...)`` calls
    ``f`` (a trick packages use to hide calls from R CMD check)."""
    fn = node.child_by_field_name("function")
    while fn is not None and fn.type == "parenthesized_expression":
        fn = fn.child_by_field_name("body")
    return fn


def _call_name(src: bytes, node: Node) -> str | None:
    """Callee name of a ``call`` node when it is ``f(...)`` or ``pkg::f(...)``."""
    fn = _callee(node)
    if fn is None:
        return None
    if fn.type == "identifier":
        return _name(src, fn)
    if fn.type == "namespace_operator":
        rhs = fn.child_by_field_name("rhs")
        return _name(src, rhs) if rhs is not None else None
    return None


def _string_value(src: bytes, node: Node) -> str | None:
    return string_value(src, node) if node.type == "string" else None


def _string_list(src: bytes, node: Node) -> list[str] | None:
    """Strings in ``"A"``, ``c("A", "B")`` or ``signature("A", x = "B")``."""
    single = _string_value(src, node)
    if single is not None:
        return [single]
    if node.type == "call" and _call_name(src, node) in ("c", "signature"):
        out: list[str] = []
        for _name, value in _call_args(src, node):
            sv = _string_value(src, value)
            if sv is None:
                return None
            out.append(sv)
        return out
    return None


def _call_args(src: bytes, node: Node) -> list[tuple[str | None, Node]]:
    """``[(argument name or None, value node)]`` for a call."""
    args = node.child_by_field_name("arguments")
    out: list[tuple[str | None, Node]] = []
    if args is None:
        return out
    for a in args.children:
        if a.type != "argument":
            continue
        value = a.child_by_field_name("value")
        if value is None:
            continue
        name_node = a.child_by_field_name("name")
        name = None
        if name_node is not None:
            name = _target_name(src, name_node) or _decode(src, name_node)
        out.append((name, value))
    return out


def _match_args(src: bytes, node: Node, formals: tuple[str, ...]) -> dict[str, Node]:
    """R argument matching for a call against ``formals``: exact names, then
    unique partial names, then positional arguments fill the remaining
    formals in order. Empty arguments (``f(a, , b)``) are not seen."""
    args = _call_args(src, node)
    out = {n: v for n, v in args if n in formals}
    for n, v in args:
        if n is not None and n not in formals:
            hits = [f for f in formals if f.startswith(n) and f not in out]
            if len(hits) == 1:
                out[hits[0]] = v
    free = iter(f for f in formals if f not in out)
    for n, v in args:
        if n is None:
            f = next(free, None)
            if f is None:
                break
            out[f] = v
    return out


@dataclass(frozen=True)
class S3Registration:
    """A runtime S3 registration call. Fields are ``None`` where the
    argument is not a string literal (or, for ``method``, an anonymous
    function)."""

    generic: str | None
    generic_package: str | None
    cls: str | None
    method: str | None
    generic_node: Node | None

    @property
    def resolved(self) -> bool:
        return self.generic is not None and self.cls is not None


def _s3_registration(src: bytes, node: Node) -> S3Registration | None:
    if node.type != "call":
        return None
    name = _call_name(src, node)
    formals = S3_REGISTRARS.get(name or "")
    if formals is None:
        return None
    a = _match_args(src, node, formals)

    def lit(key: str) -> str | None:
        v = a.get(key)
        return _string_value(src, v) if v is not None else None

    pkg: str | None = None
    if name == "register_s3_method":
        gen_key, method_key, pkg = "generic", "fun", lit("pkg")
    else:
        gen_key, method_key = formals[0], "method"
    generic, cls = lit(gen_key), lit("class")
    if name == "s3_register" and generic is not None and "::" in generic:
        pkg, generic = generic.split("::", 1)
    method_node = a.get(method_key)
    method: str | None = None
    if method_node is None or method_node.type == "null":
        if generic is not None and cls is not None:
            method = f"{generic}.{cls}"
    elif method_node.type == "identifier":
        method = _name(src, method_node)
    else:
        method = _string_value(src, method_node)
    return S3Registration(generic, pkg, cls, method, a.get(gen_key))


@dataclass(frozen=True)
class NamespaceWrite:
    """``assign`` / ``assignInNamespace`` / ``unlockBinding`` aimed at a
    namespace, with a literal binding name."""

    function: str
    package: str
    name: str
    name_node: Node
    value: Node | None


def _namespace_of(src: bytes, node: Node) -> str | None:
    """Package named by ``asNamespace("pkg")``, ``getNamespace("pkg")``,
    ``baseenv()``, ``.BaseNamespaceEnv`` or a bare ``"pkg"`` string."""
    if node.type == "string":
        return _string_value(src, node)
    if node.type == "identifier":
        return "base" if _name(src, node) == ".BaseNamespaceEnv" else None
    if node.type != "call":
        return None
    fn = _call_name(src, node)
    if fn == "baseenv":
        return "base"
    if fn in ("asNamespace", "getNamespace"):
        args = _call_args(src, node)
        return _string_value(src, args[0][1]) if args else None
    return None


def _namespace_write(src: bytes, node: Node) -> NamespaceWrite | None:
    if node.type != "call":
        return None
    fn = _call_name(src, node)
    formals = NAMESPACE_WRITERS.get(fn or "")
    if fn is None or formals is None:
        return None
    a = _match_args(src, node, formals)
    name_node = a.get(formals[0])
    env = next((a[k] for k in ("ns", "envir", "env", "pos") if k in a), None)
    if name_node is None or env is None:
        return None
    name = _string_value(src, name_node)
    if fn == "assign" and env.type == "string":
        return None  # assign(envir = "x") is an error in R, not a namespace
    pkg = _namespace_of(src, env)
    if name is None or pkg is None:
        return None
    return NamespaceWrite(fn, pkg, name, name_node, a.get("value"))


def collect_s3_registrations(
    files: list[Path], sources: dict[Path, bytes] | None = None
) -> list[S3Method]:
    """Runtime S3 registrations with literal generic, class and method name,
    anywhere in the package (usually inside ``.onLoad``)."""
    parser = Parser(R_LANGUAGE)
    out: list[S3Method] = []
    for path in files:
        src = sources[path] if sources is not None else path.read_bytes()
        if not any(b in src for b in _REGISTRAR_BYTES):
            continue  # cheap prefilter: most files register nothing
        stack = [parser.parse(src).root_node]
        while stack:
            node = stack.pop()
            reg = _s3_registration(src, node)
            if reg is not None and reg.resolved and reg.method is not None:
                assert reg.generic is not None and reg.cls is not None
                out.append(
                    S3Method(reg.generic, reg.cls, reg.method, reg.generic_package, dynamic=True)
                )
            stack.extend(node.children)
    return out


@dataclass(frozen=True)
class Member:
    """One entry of an R6 ``public``/``private``/``active`` list, an RC
    ``methods``/``fields`` list or an S7 ``properties`` list."""

    name: str
    name_node: Node
    value: Node
    is_function: bool
    argument: Node  # the ``name = value`` argument node (enclosing range)
    section: str


@dataclass(frozen=True)
class DefinerCall:
    """A ``setClass("Foo", ...)`` / ``setGeneric`` / ``setMethod`` /
    ``setRefClass`` / ``R6Class`` / ``new_class`` call."""

    kind: str  # "class", "function" (generic) or "method"
    name: str
    name_node: Node
    signature: tuple[str, ...] = ()
    contains: tuple[str, ...] = ()
    inherit: str | None = None  # R6 inherit / S7 parent: generator variable name
    members: tuple[Member, ...] = ()
    system: str = ""  # S4 | RC | R6 | S7 for classes
    function: Node | None = None  # generic ``def`` / method ``definition``, if literal
    function_ref: str | None = None  # method ``definition`` given as a bare name

    @property
    def disambiguator(self) -> str | None:
        return ",".join(self.signature) if self.kind == "method" else None


def _members_of(src: bytes, section_value: Node, section: str) -> list[Member]:
    if section_value.type != "call" or _call_name(src, section_value) != "list":
        return []
    out: list[Member] = []
    args = section_value.child_by_field_name("arguments")
    if args is None:
        return out
    for a in args.children:
        if a.type != "argument":
            continue
        name_node = a.child_by_field_name("name")
        value = a.child_by_field_name("value")
        if name_node is None or value is None:
            continue
        name = _target_name(src, name_node)
        if name is None:
            continue
        out.append(
            Member(
                name=name,
                name_node=name_node,
                value=value,
                is_function=value.type == "function_definition",
                argument=a,
                section=section,
            )
        )
    return out


def _s7_generic_formals(src: bytes, node: Node) -> tuple[str, ...] | None:
    """Formals of the function ``new_generic(name, dispatch_args, fun)`` returns:
    those of ``fun``, else the dispatch arguments and ``...``."""
    args = _match_args(src, node, ("name", "dispatch_args", "fun"))
    if (fun := args.get("fun")) is not None:
        return _formals(src, fun) if fun.type == "function_definition" else None
    dispatch = args.get("dispatch_args")
    names = _string_list(src, dispatch) if dispatch is not None else None
    return None if names is None else (*names, "...")


def _s7_method_parts(src: bytes, node: Node) -> tuple[Node, Node] | None:
    """``(target, value)`` of ``method(generic, signature) <- value``."""
    target = _replacement_target(node) if node.type == "binary_operator" else None
    if target is None or target.type != "call" or _call_name(src, target) != "method":
        return None
    lhs = node.child_by_field_name("lhs")
    return target, cast(Node, node.child_by_field_name("rhs" if target == lhs else "lhs"))


def _s7_class_name(src: bytes, node: Node, generators: dict[str, str]) -> str | None:
    """A class in an S7 signature: the class a package variable holds,
    ``S3<by>`` for ``new_S3_class("by")`` as S7 prints it, else the name as
    written. None for a union, which stands for several classes."""
    if node.type == "namespace_operator":
        node = node.child_by_field_name("rhs") or node
    if node.type == "identifier":
        return generators.get(_name(src, node), _name(src, node))
    callee = _call_name(src, node) if node.type == "call" else None
    if callee == "new_S3_class":
        cls = _match_args(src, node, ("class", "constructor", "validator")).get("class")
        if s3 := _string_list(src, cls) if cls is not None else None:
            return f"S3<{'/'.join(s3)}>"
    op = node.child_by_field_name("operator")
    if callee == "new_union" or (op is not None and op.type == "|"):
        return None
    return _compact_source(src, node)


def _s7_method(src: bytes, node: Node, generators: dict[str, str]) -> DefinerCall | None:
    """``method(generic, signature) <- definition``; through chained
    assignments, the definition is the final value."""
    if (parts := _s7_method_parts(src, node)) is None:
        return None
    target, value = parts
    while (inner := _s7_method_parts(src, value)) is not None:
        value = inner[1]
    args = _match_args(src, target, ("generic", "signature"))
    generic, signature = args.get("generic"), args.get("signature")
    if generic is not None and generic.type == "namespace_operator":
        generic = generic.child_by_field_name("rhs")
    if generic is None or generic.type != "identifier" or signature is None:
        return None
    is_list = signature.type == "call" and _call_name(src, signature) == "list"
    classes = [v for _n, v in _call_args(src, signature)] if is_list else [signature]
    name = _name(src, generic)
    names = tuple(n for c in classes if (n := _s7_class_name(src, c, generators)) is not None)
    if len(names) < len(classes) or any("," in n for n in (name, *names)):
        return None  # a comma would split the method's name
    return DefinerCall(
        kind="method",
        name=name,
        name_node=generic,
        signature=names,
        function=value if value.type == "function_definition" else None,
        function_ref=_name(src, value) if value.type == "identifier" else None,
    )


def _s7_method_statements(src: bytes, stmt: Node) -> Iterator[Node]:
    """The ``method(...) <- ...`` assignments of a top-level statement: at the
    end of an assignment chain, chained, or in ``local()``."""
    node = stmt
    while (parts := _assignment_parts(src, node)) is not None:
        node = parts.value
    node = _unwrap(src, node)
    while (assignment := _s7_method_parts(src, node)) is not None:
        yield node
        node = assignment[1]
    for inner in _local_body(src, node):
        yield from _s7_method_statements(src, inner)


def _local_body(src: bytes, node: Node) -> list[Node]:
    """Statements of ``local({ ... })`` or ``local(statement)``."""
    if node.type != "call" or _call_name(src, node) != "local":
        return []
    expr = _match_args(src, node, ("expr", "envir")).get("expr")
    if expr is None:
        return []
    return expr.children if expr.type == "braced_expression" else [expr]


def _unwrap(src: bytes, node: Node) -> Node:
    """``node`` without the ``VALUE_WRAPPERS`` calls around it."""
    while node.type == "call" and (formals := VALUE_WRAPPERS.get(_call_name(src, node) or "")):
        inner = _match_args(src, node, formals).get(formals[0])
        if inner is None:
            break
        node = inner
    return node


def _definer_call(src: bytes, node: Node) -> DefinerCall | None:
    if node.type != "call":
        return None
    callee = _call_name(src, node)
    if callee is None:
        return None
    args = _call_args(src, node)
    named = {n: v for n, v in args if n is not None}
    positional = [v for n, v in args if n is None]

    def arg(name: str, position: int) -> Node | None:
        if name in named:
            return named[name]
        return positional[position] if len(positional) > position else None

    if callee in CLASS_DEFINERS:
        system, name_arg, sections = CLASS_DEFINERS[callee]
        if system == "S7":
            named = _match_args(src, node, S7_CLASS_FORMALS)
        name_node = arg(name_arg, 0)
        name = _string_value(src, name_node) if name_node is not None else None
        if name is None or name_node is None:
            return None
        contains: tuple[str, ...] = ()
        inherit: str | None = None
        if system in ("S4", "RC"):
            c = named.get("contains")
            contains = tuple(_string_list(src, c) or ()) if c is not None else ()
        else:
            parent = named.get("parent" if system == "S7" else "inherit")
            if parent is not None and parent.type == "identifier":
                inherit = _name(src, parent)
        members = [m for s in sections if s in named for m in _members_of(src, named[s], s)]
        return DefinerCall(
            kind="class",
            name=name,
            name_node=name_node,
            contains=contains,
            inherit=inherit,
            members=tuple(members),
            system=system,
        )
    if callee in GENERIC_DEFINERS:
        name_node = arg("name", 0)
        name = _string_value(src, name_node) if name_node is not None else None
        if name is None or name_node is None:
            return None
        fn = _match_args(src, node, ("name", "def")).get("def")
        if fn is None or fn.type != "function_definition":
            fn = named.get("useAsDefault")
        return DefinerCall(
            kind="function",
            name=name,
            name_node=name_node,
            function=fn if fn is not None and fn.type == "function_definition" else None,
        )
    if callee in METHOD_DEFINERS:
        name_node = arg("f", 0)
        name = _string_value(src, name_node) if name_node is not None else None
        if name is None or name_node is None:
            return None
        sig_node = arg("signature", 1)
        sig = _string_list(src, sig_node) if sig_node is not None else None
        if sig is None:
            return None
        fn = _match_args(src, node, ("f", "signature", "definition")).get("definition")
        return DefinerCall(
            kind="method",
            name=name,
            name_node=name_node,
            signature=tuple(sig),
            function=fn if fn is not None and fn.type == "function_definition" else None,
            function_ref=_name(src, fn) if fn is not None and fn.type == "identifier" else None,
        )
    return None


# ---- pass 1 ---------------------------------------------------------------------------


def collect_top_level_symbols(
    files: list[Path],
    namespace: NamespaceInfo | None = None,
    sources: dict[Path, bytes] | None = None,
) -> dict[str, TopLevelSymbol]:
    """Pass 1: find every definition at module top level, across all files,
    so cross-file references within the package resolve correctly.

    Covers assignments (chained ones define every name), ``setClass`` /
    ``setRefClass`` / ``R6Class`` / ``new_class`` classes and their members,
    ``setGeneric`` and ``setMethod``, also inside ``VALUE_WRAPPERS`` such as
    ``suppressMessages(...)``. A variable assigned ``new_generic(...)`` is a
    function. When a name is defined in more than one file the last file
    wins, mirroring R's "last source wins" collation behaviour.
    ``namespace`` (parsed NAMESPACE) marks exported symbols. ``sources``
    lets a caller that has already read the files pass their bytes in.
    """
    parser = Parser(R_LANGUAGE)
    symbols: dict[str, TopLevelSymbol] = {}
    s7_methods: list[tuple[Path, bytes, Node]] = []
    for path in files:
        src = sources[path] if sources is not None else path.read_bytes()
        tree = parser.parse(src)
        for stmt in tree.root_node.children:
            sig_line = src[stmt.start_byte : stmt.end_byte].split(b"\n")[0]
            if len(sig_line) > 120:
                sig_line = sig_line[:117] + b"..."
            signature = sig_line.decode("utf-8", "replace")
            chain: list[Assignment] = []
            node = stmt
            while (parts := _assignment_parts(src, node)) is not None:
                chain.append(parts)
                node = parts.value
            s7_methods.extend((path, src, m) for m in _s7_method_statements(src, stmt))
            value = _unwrap(src, node)
            definer = _definer_call(src, value)
            if definer is not None:
                key = _symbol_key(definer.kind, definer.name, definer.disambiguator)
                symbols[key] = TopLevelSymbol(
                    name=definer.name,
                    kind=definer.kind,
                    signature=signature,
                    file=path,
                    range=_node_range(definer.name_node),
                    disambiguator=definer.disambiguator,
                    generator=chain[0].name if chain and definer.kind == "class" else None,
                    contains=definer.contains,
                    formals=_formals(src, definer.function) if definer.function else None,
                    formals_from=definer.function_ref,
                )
                if definer.kind == "class" and definer.inherit:
                    symbols[key].contains = (definer.inherit,)
                for m in definer.members:
                    mkind = "member_function" if m.is_function else "member_field"
                    mkey = _symbol_key(mkind, m.name, owner=definer.name)
                    symbols[mkey] = TopLevelSymbol(
                        name=m.name,
                        kind=mkind,
                        signature=_decode(src, m.argument).split("\n")[0][:120],
                        file=path,
                        range=_node_range(m.name_node),
                        owner=definer.name,
                        private=m.section == "private",
                        formals=_formals(src, m.value) if m.is_function else None,
                    )
            if not chain:
                continue
            is_fn = node.type == "function_definition"
            formals = _formals(src, node) if is_fn else None
            if value.type == "call" and _call_name(src, value) in S7_GENERIC_DEFINERS:
                is_fn, formals = True, _s7_generic_formals(src, value)
            for a in chain:
                symbols[a.name] = TopLevelSymbol(
                    name=a.name,
                    kind="function" if is_fn else "value",
                    signature=signature,
                    file=path,
                    range=_node_range(a.target),
                    formals=formals,
                )
    generators = _generators(symbols)
    for path, src, node in s7_methods:
        if (definer := _s7_method(src, node, generators)) is not None:
            key = _symbol_key("method", definer.name, definer.disambiguator)
            symbols[key] = TopLevelSymbol(
                name=definer.name,
                kind="method",
                signature=_decode(src, node).split("\n")[0][:120],
                file=path,
                range=_node_range(definer.name_node),
                disambiguator=definer.disambiguator,
                formals=_formals(src, definer.function) if definer.function else None,
                formals_from=definer.function_ref,
            )
    # setMethod("f", "A", .f_impl): borrow the formals of the named function.
    for sym in symbols.values():
        if sym.formals is None and sym.formals_from is not None:
            impl = symbols.get(sym.formals_from)
            if impl is not None and impl.kind == "function":
                sym.formals = impl.formals
    if namespace is not None:
        for s3 in namespace.s3methods:
            alias = symbols.get(s3.method)
            if alias is not None and alias.kind == "value":
                alias.kind = "function"  # e.g. "dimnames<-.MAList" <- .setdimnames
        _mark_exports(symbols, namespace)
    return symbols


def _generators(symbols: dict[str, TopLevelSymbol]) -> dict[str, str]:
    """Class name by the variable holding its generator."""
    return {s.generator: s.name for s in symbols.values() if s.kind == "class" and s.generator}


def _mark_exports(symbols: dict[str, TopLevelSymbol], ns: NamespaceInfo) -> None:
    generator_exported: dict[str, bool] = {}
    for sym in symbols.values():
        if sym.kind in ("function", "value"):
            sym.exported = ns.is_exported(sym.name)
            generator_exported[sym.name] = sym.exported
    for sym in symbols.values():
        if sym.kind == "class":
            sym.exported = (
                sym.name in ns.export_classes
                or ns.is_exported(sym.name)
                or bool(sym.generator and generator_exported.get(sym.generator))
            )
        elif sym.kind == "method":
            sym.exported = sym.name in ns.export_methods or ns.is_exported(sym.name)
    for sym in symbols.values():
        if sym.kind in ("member_function", "member_field"):
            owner = symbols.get(_symbol_key("class", sym.owner or ""))
            sym.exported = bool(owner and owner.exported) and not sym.private


# ---- pass 2 ---------------------------------------------------------------------------


class DocumentIndexer:
    """Pass 2: walk one file's AST, emitting SCIP occurrences."""

    def __init__(
        self,
        src: bytes,
        relative_path: str,
        package: PackageInfo,
        top_level: dict[str, TopLevelSymbol],
        namespace: NamespaceInfo | None = None,
        s3_registrations: list[S3Method] | None = None,
    ) -> None:
        self.src = src
        self.relative_path = relative_path
        self.package = package
        self.top_level = top_level
        self.generators = _generators(top_level)
        self.namespace = namespace
        # NAMESPACE entries win over runtime registrations of the same method.
        self.s3_methods: dict[str, S3Method] = {
            m.method: m
            for m in [*(s3_registrations or []), *(namespace.s3methods if namespace else [])]
        }
        self.n_s3_registrations = 0
        self.n_s3_unresolved = 0
        self.n_namespace_writes = 0
        self.document = scip.Document(
            relative_path=relative_path,
            language="R",
            position_encoding=scip.PositionEncoding.UTF8CodeUnitOffsetFromLineStart,
        )
        self.external_refs: dict[str, ExternalRef] = {}
        self.symbols_emitted: set[str] = set()
        self.guessed_positions: list[GuessedPosition] = []
        self._counter = LocalCounter()
        self._enclosing: str | None = None
        self._stmt: Node | None = None
        self._class_ctx: str | None = None  # R6/RC class whose method is being walked
        self._s7_methods: set[int] = set()  # ids of the S7 method assignments pass 1 saw

    # -- helpers -------------------------------------------------------------

    def name(self, node: Node) -> str:
        return _name(self.src, node)

    def top_level_symbol_string(self, sym: TopLevelSymbol) -> str:
        return symbol_string(
            self.package.name, self.package.version, sym.descriptor, manager=self.package.manager
        )

    def emit_occurrence(
        self,
        node: Node,
        symbol: str,
        roles: int = 0,
        *,
        enclosing: Node | None = None,
        override_documentation: str | None = None,
    ) -> None:
        occ = self.document.occurrences.add()
        occ.range.extend(_node_range(node))
        occ.symbol = symbol
        occ.symbol_roles = roles
        if enclosing is not None:
            occ.enclosing_range.extend(_node_range(enclosing))
        if override_documentation:
            occ.override_documentation.append(override_documentation)

    def note_external(self, ref: ExternalRef) -> None:
        self.external_refs.setdefault(ref.symbol, ref)

    def _class_symbol(self, name: str) -> str | None:
        """Symbol of a class defined in this package, by class name or by
        the variable holding its generator."""
        sym = self.top_level.get(_symbol_key("class", name))
        if sym is None:
            sym = next(
                (s for s in self.top_level.values() if s.kind == "class" and s.generator == name),
                None,
            )
        return self.top_level_symbol_string(sym) if sym is not None else None

    def _add_relationship(self, info: scip.SymbolInformation, target: str) -> None:
        if any(r.symbol == target and r.is_implementation for r in info.relationships):
            return
        rel = info.relationships.add()
        rel.symbol = target
        rel.is_implementation = True

    def emit_top_level_definition(
        self, sym: TopLevelSymbol, name_node: Node, enclosing: Node | None = None
    ) -> None:
        symbol = self.top_level_symbol_string(sym)
        self.emit_occurrence(
            name_node, symbol, scip.SymbolRole.Definition, enclosing=enclosing or self._stmt
        )
        if symbol in self.symbols_emitted:
            return
        self.symbols_emitted.add(symbol)
        info = self.document.symbols.add()
        info.symbol = symbol
        info.documentation.append(sym.signature)
        if sym.exported:
            info.documentation.append(EXPORTED_DOC)
        info.kind = sym.scip_kind
        signature_text = sym.signature_text
        if signature_text is not None:
            sig = signature_of(info)
            sig.language = "R"
            sig.text = signature_text
        if sym.kind == "method":
            # An S4 method implements its generic. When the generic is
            # defined in this package we can say so statically; for
            # external generics `scip-r resolve` fills the relationship in.
            generic = self.top_level.get(sym.name)
            if generic is not None and generic.is_function:
                self._add_relationship(info, self.top_level_symbol_string(generic))
        elif sym.kind == "class":
            for parent in sym.contains:
                target = self._class_symbol(parent)
                if target is not None:
                    self._add_relationship(info, target)
        elif sym.kind == "function" and sym.name in self.s3_methods:
            m = self.s3_methods[sym.name]
            self._add_relationship(
                info, self._s3_generic_symbol(m.generic, m.generic_package, dynamic=m.dynamic)
            )

    def _s3_generic_symbol(self, generic: str, package: str | None, *, dynamic: bool) -> str:
        """Symbol of an S3 generic: this package's function of that name if
        there is one, else an external (guessed-base when ``package`` is
        ``None``)."""
        sym = self.top_level.get(generic)
        if sym is not None and sym.is_function and package in (None, self.package.name):
            return self.top_level_symbol_string(sym)
        ref = ExternalRef(
            package or GUESSED_PACKAGE,
            generic,
            is_call=True,
            guessed=package is None,
            via="S3register" if dynamic else "S3method",
        )
        self.note_external(ref)
        return ref.symbol

    @staticmethod
    def _diagnose(occ: Any, severity: int, code: str, message: str) -> None:
        d = occ.diagnostics.add()
        d.severity = severity
        d.code = code
        d.message = message
        d.source = "scip-r"

    def _handle_s3_registration(self, node: Node, reg: S3Registration, first: int) -> None:
        """Point the generic string at its symbol and put a diagnostic on the
        registering call's occurrence (``first``, emitted by ``_walk_call``)."""
        occs = self.document.occurrences
        fn = _callee(node)
        if fn is not None and fn.type == "namespace_operator":
            fn = fn.child_by_field_name("rhs")
        callee = occs[first] if len(occs) > first else None
        if callee is None or fn is None or list(callee.range) != list(_node_range(fn)):
            callee = None  # defensive: _walk_call emits the callee first
        if reg.resolved:
            assert reg.generic is not None and reg.generic_node is not None
            self.n_s3_registrations += 1
            self.emit_occurrence(
                reg.generic_node,
                self._s3_generic_symbol(reg.generic, reg.generic_package, dynamic=True),
            )
            qualified = _display_name(reg.generic)
            if reg.generic_package:
                qualified = f"{reg.generic_package}::{qualified}"
            severity = scip.Severity.Information
            code = DIAG_S3_REGISTRATION
            message = f"registers S3 method {qualified} for class {reg.cls} at runtime"
        else:
            self.n_s3_unresolved += 1
            in_loop = False
            p = node.parent
            while p is not None and not in_loop:
                in_loop = p.type in LOOP_NODES
                p = p.parent
            severity = scip.Severity.Information
            code = DIAG_S3_REGISTRATION_UNRESOLVED
            message = "registers an S3 method at runtime; generic or class is not a literal"
            if in_loop:
                message += " (inside a loop)"
        if callee is not None:
            self._diagnose(callee, severity, code, message)

    def _handle_namespace_write(self, w: NamespaceWrite) -> None:
        # ponytail: bindings patched this way are nearly always functions, so
        # anything but a literal value (and unlockBinding) is assumed to be one.
        is_fn = w.value is None or w.value.type not in LITERAL_NODES
        write = scip.SymbolRole.WriteAccess
        if w.package == self.package.name:
            sym = self.top_level.get(w.name)
            symbol = (
                self.top_level_symbol_string(sym)
                if sym is not None
                else symbol_string(
                    self.package.name,
                    self.package.version,
                    descriptor_for(w.name, is_function=is_fn),
                    manager=self.package.manager,
                )
            )
            self.emit_occurrence(w.name_node, symbol, write)
            return
        ref = ExternalRef(w.package, w.name, is_call=is_fn, guessed=False, via="namespace_write")
        self.note_external(ref)
        self.emit_occurrence(w.name_node, ref.symbol, write)
        self.n_namespace_writes += 1
        self._diagnose(
            self.document.occurrences[-1],
            scip.Severity.Warning,
            DIAG_NAMESPACE_WRITE,
            f"{w.function}() writes {w.package}::{_display_name(w.name)} at runtime",
        )

    def index(self, root: Node) -> None:
        """Walk every top-level statement of a parsed file."""
        self._s7_methods = {
            m.id for stmt in root.children for m in _s7_method_statements(self.src, stmt)
        }
        for stmt in root.children:
            self._stmt = stmt
            self.walk(stmt, None)
        self._stmt = None

    # -- walking -------------------------------------------------------------

    def walk(self, node: Node, scope: Scope | None) -> None:
        t = node.type

        if t == "function_definition":
            self._walk_function(node, scope)
            return

        if t == "binary_operator":
            parts = _assignment_parts(self.src, node)
            if parts is not None:
                self._handle_assignment(parts, scope)
                if scope is None and parts.value.type == "function_definition":
                    self._enclosing = parts.name
                    self.walk(parts.value, scope)
                    self._enclosing = None
                else:
                    self.walk(parts.value, scope)
                return
            if node.id in self._s7_methods and (m := _s7_method(self.src, node, self.generators)):
                sym = self.top_level.get(_symbol_key("method", m.name, m.disambiguator))
                if sym is not None:
                    self.emit_top_level_definition(sym, m.name_node, enclosing=node)
            target = _replacement_target(node)
            if target is not None:
                for child in node.children:
                    if child.id == target.id:
                        self._walk_replacement(child, scope)
                    else:
                        self.walk(child, scope)
                return
            # fall through to generic recursion for non-assignment binary ops

        if t == "call":
            parts = _assign_call_parts(self.src, node)
            if parts is not None:
                # assign("name", value): record the definition, then walk the
                # call normally so `assign` itself is still a reference.
                self._handle_assignment(parts, scope)
            first = len(self.document.occurrences)
            self._walk_call(node, scope)
            reg = _s3_registration(self.src, node)
            if reg is not None:
                # Skip the body of a vendored helper such as s3_register(),
                # whose inner registerS3method() call is never literal.
                if self._enclosing not in S3_REGISTRARS:
                    self._handle_s3_registration(node, reg, first)
            elif (w := _namespace_write(self.src, node)) is not None:
                self._handle_namespace_write(w)
            return

        if t == "argument":
            # ``f(name = value)``: the ``name`` is a formal-argument label,
            # not a variable read, so only the value is walked.
            value = node.child_by_field_name("value")
            if value is not None:
                self.walk(value, scope)
            return

        if t == "namespace_operator":
            # ``pkg::name`` used as a value rather than called, e.g.
            # ``sapply(x, stats::median)``.
            self._handle_namespace_ref(node, is_call=False)
            return

        if t == "extract_operator":
            self._walk_extract(node, scope)
            return

        if t == "for_statement":
            self._walk_for(node, scope)
            return

        if t == "identifier":
            self.handle_name_use(node, scope, is_call=False)
            return

        for child in node.children:
            self.walk(child, scope)

    def _walk_function(self, node: Node, scope: Scope | None) -> None:
        inner = Scope(self._counter)
        params = node.child_by_field_name("parameters")
        if params is not None:
            for p in params.children:
                if p.type != "parameter":
                    continue
                name_node = p.child_by_field_name("name")
                if name_node is not None and name_node.type == "identifier":
                    local_sym = inner.define(self.name(name_node))
                    self.emit_occurrence(name_node, local_sym, scip.SymbolRole.Definition)
                default = p.child_by_field_name("default")
                if default is not None:
                    # Defaults are evaluated lazily in the function's own
                    # frame in R, so earlier parameters are visible to them.
                    self.walk(default, inner)
        body = node.child_by_field_name("body")
        if body is not None:
            self.walk(body, inner)

    def _handle_assignment(self, a: Assignment, scope: Scope | None) -> None:
        if scope is None:
            if a.name in self.top_level:
                self.emit_top_level_definition(self.top_level[a.name], a.target)
            return
        existing = scope.get(a.name)
        if existing is None:
            self.emit_occurrence(a.target, scope.define(a.name), scip.SymbolRole.Definition)
        else:
            self.emit_occurrence(a.target, existing, 0)

    def _handle_namespace_ref(self, node: Node, *, is_call: bool, suffix: str = "") -> None:
        pkg_node = node.child_by_field_name("lhs")
        name_node = node.child_by_field_name("rhs")
        op = node.child_by_field_name("operator")
        if pkg_node is None or name_node is None:
            return
        package = _target_name(self.src, pkg_node)
        name = _target_name(self.src, name_node)
        if package is None or name is None:
            return
        ref = ExternalRef(package, name + suffix, is_call=is_call, guessed=False)
        self.note_external(ref)
        internal = op is not None and op.type == ":::"
        self.emit_occurrence(
            name_node,
            ref.symbol,
            override_documentation=f"{ref.package}:::{_display_name(ref.name)}"
            if internal
            else None,
        )

    def _walk_extract(self, node: Node, scope: Scope | None) -> None:
        """``x$name`` / ``x@slot``: ``x`` is a read; ``name`` is a field label,
        not a variable, except ``self$name`` / ``private$name`` inside an R6
        or reference-class method, which resolves to the class member."""
        lhs = node.child_by_field_name("lhs")
        rhs = node.child_by_field_name("rhs")
        if lhs is not None:
            if (
                lhs.type == "identifier"
                and self._class_ctx is not None
                and self.name(lhs) in SELF_NAMES
                and rhs is not None
                and rhs.type == "identifier"
            ):
                name = self.name(rhs)
                for kind in ("member_function", "member_field"):
                    sym = self.top_level.get(_symbol_key(kind, name, owner=self._class_ctx))
                    if sym is not None:
                        self.emit_occurrence(rhs, self.top_level_symbol_string(sym))
                        break
                return
            self.walk(lhs, scope)

    def _walk_call(self, node: Node, scope: Scope | None) -> None:
        if scope is None:
            definer = _definer_call(self.src, node)
            if definer is not None:
                self._walk_definer(node, definer, scope)
                return
        fn = _callee(node)
        args = node.child_by_field_name("arguments")
        if fn is not None:
            self._walk_callee(fn, scope)
        if args is not None:
            self.walk(args, scope)

    def _walk_callee(self, fn: Node, scope: Scope | None, suffix: str = "") -> None:
        """Record a call to ``fn``, or with ``suffix="<-"`` to its
        replacement function. R reads ``"f"(x)`` as ``f(x)``."""
        if fn.type in ("identifier", "string"):
            self.handle_name_use(fn, scope, is_call=True, suffix=suffix)
        elif fn.type == "namespace_operator":
            self._handle_namespace_ref(fn, is_call=True, suffix=suffix)
        else:
            self.walk(fn, scope)

    def _walk_replacement(self, node: Node, scope: Scope | None, *, nested: bool = False) -> None:
        """Walk the target of ``target <- v``. ``f(x) <- v`` calls ``f<-``;
        an inner level, as ``names`` in ``names(x)[1] <- v``, is read with
        ``names`` and written back with ``names<-``, so it gets both.

        ``[<-``, ``[[<-``, ``$<-`` and ``@<-`` are not recorded, just as
        ``x[i]`` and ``x$a`` are not: which method runs depends on the class.
        """
        if node.type not in REPLACEMENT_TARGETS:
            self.walk(node, scope)
            return
        if node.type == "extract_operator":
            lhs = node.child_by_field_name("lhs")
            if lhs is not None and lhs.type in REPLACEMENT_TARGETS:
                self._walk_replacement(lhs, scope, nested=True)
            else:
                self._walk_extract(node, scope)
            return
        args = node.child_by_field_name("arguments")
        inner: Node | None = None  # the object being modified, if inside ``args``
        fn = _callee(node)
        if fn is not None and node.type != "call":
            self._walk_replacement(fn, scope, nested=True)
        elif fn is not None:
            if nested:
                self._walk_callee(fn, scope)
            if not nested or fn.type in ("identifier", "string", "namespace_operator"):
                self._walk_callee(fn, scope, suffix="<-")
            if args is not None:
                inner = next((a for a in args.children if a.type == "argument"), None)
        for a in args.children if args is not None else ():
            value = a.child_by_field_name("value") if a.type == "argument" else None
            if inner is not None and a.id == inner.id and value is not None:
                self._walk_replacement(value, scope, nested=True)
            else:
                self.walk(a, scope)

    def _walk_definer(self, node: Node, definer: DefinerCall, scope: Scope | None) -> None:
        key = _symbol_key(definer.kind, definer.name, definer.disambiguator)
        sym = self.top_level.get(key)
        if sym is not None:
            self.emit_top_level_definition(sym, definer.name_node)
        fn = _callee(node)
        if fn is not None:
            if fn.type == "identifier":
                self.handle_name_use(fn, scope, is_call=True)
            elif fn.type == "namespace_operator":
                self._handle_namespace_ref(fn, is_call=True)
        member_args = {m.argument.id: m for m in definer.members}
        args = node.child_by_field_name("arguments")
        if args is None:
            return
        for a in args.children:
            if a.type != "argument":
                continue
            value = a.child_by_field_name("value")
            if value is None:
                continue
            if definer.members and any(
                m.argument.parent is not None
                and m.argument.parent.parent is not None
                and m.argument.parent.parent.id == value.id
                for m in definer.members
            ):
                # a public/private/active/methods/fields list: emit members
                self._walk_member_list(value, definer, member_args, scope)
                continue
            self.walk(value, scope)

    def _walk_member_list(
        self,
        list_call: Node,
        definer: DefinerCall,
        members: dict[int, Member],
        scope: Scope | None,
    ) -> None:
        fn = list_call.child_by_field_name("function")
        if fn is not None and fn.type == "identifier":
            self.handle_name_use(fn, scope, is_call=True)
        args = list_call.child_by_field_name("arguments")
        if args is None:
            return
        for a in args.children:
            if a.type != "argument":
                continue
            m = members.get(a.id)
            value = a.child_by_field_name("value")
            if m is None:
                if value is not None:
                    self.walk(value, scope)
                continue
            kind = "member_function" if m.is_function else "member_field"
            sym = self.top_level.get(_symbol_key(kind, m.name, owner=definer.name))
            if sym is not None:
                self.emit_top_level_definition(sym, m.name_node, enclosing=a)
            saved_ctx, saved_enclosing = self._class_ctx, self._enclosing
            self._class_ctx = definer.name
            if m.is_function:
                self._enclosing = f"{definer.name}${m.name}"
            self.walk(m.value, scope)
            self._class_ctx, self._enclosing = saved_ctx, saved_enclosing

    def _walk_for(self, node: Node, scope: Scope | None) -> None:
        # ``for (var in seq) body``: the grammar exposes ``body`` as a field
        # but not ``var``/``seq``, so pick them positionally.
        body = node.child_by_field_name("body")
        var_seen = False
        for child in node.children:
            if body is not None and child.id == body.id:  # Node wrappers aren't identical
                continue
            if child.type == "identifier" and not var_seen:
                var_seen = True
                if scope is not None:
                    existing = scope.get(self.name(child))
                    if existing is None:
                        self.emit_occurrence(
                            child, scope.define(self.name(child)), scip.SymbolRole.Definition
                        )
                    else:
                        self.emit_occurrence(child, existing, 0)
                continue
            self.walk(child, scope)
        if body is not None:
            self.walk(body, scope)

    def handle_name_use(
        self, node: Node, scope: Scope | None, *, is_call: bool, suffix: str = ""
    ) -> None:
        name = _target_name(self.src, node)
        if not name:
            return
        name += suffix
        if scope is not None:
            local_sym = scope.get(name)
            if local_sym is not None:
                self.emit_occurrence(node, local_sym, 0)
                return
        if name in self.top_level:
            self.emit_occurrence(node, self.top_level_symbol_string(self.top_level[name]))
            return
        if self.namespace is not None and name in self.namespace.imports:
            ref = ExternalRef(
                self.namespace.imports[name],
                name,
                is_call=is_call,
                guessed=False,
                via="importFrom",
            )
            self.note_external(ref)
            self.emit_occurrence(node, ref.symbol)
            return
        if is_call:
            # Unresolved call target: guess it's base/attached R. Flagged as a
            # guess in the emitted documentation, not asserted as fact, and
            # recorded with its name and enclosing function so a second pass
            # (`scip-r resolve`, or any other consumer) can replace the guess.
            line, char = node.start_point
            self.guessed_positions.append(
                {
                    "file": self.relative_path,
                    "line": line,
                    "character": char,
                    "name": name,
                    "enclosing": self._enclosing,
                }
            )
            ref = ExternalRef(GUESSED_PACKAGE, name, is_call=True, guessed=True, via="guess")
            self.note_external(ref)
            self.emit_occurrence(node, ref.symbol)
            return
        # Bare unresolved identifier read (not a call, not local, not
        # top-level): most often a base-R constant or a name from a
        # ``library()``-attached package we can't see from source alone.
        # Skip rather than guess -- low value, high noise.


# ---- driver ---------------------------------------------------------------------------


def build_index(
    pkg_dir: Path | str,
    *,
    positions_out: list[GuessedPosition] | None = None,
    diagnostics_out: list[ParseDiagnostic] | None = None,
    tool_version: str | None = None,
    manager: str | None = None,
    extra_arguments: dict[str, str] | None = None,
) -> scip.Index:
    """Index an R package directory and return a SCIP ``Index`` message.

    Args:
        pkg_dir: package root (contains ``DESCRIPTION`` and ``R/``). A bare
            directory of ``.R`` files also works; name/version then fall
            back to the directory name and ``0.0.0``.
        positions_out: if a list is passed, it is extended in place with
            every guessed-external call site across the package as
            ``{"file", "line", "character", "name", "enclosing"}``.
        diagnostics_out: if a list is passed, it is extended in place with
            every tree-sitter parse error (see :class:`ParseDiagnostic`).
            The package-level totals are always stamped into
            ``tool_info.arguments`` as ``parse_errors`` and
            ``parse_error_documents``.
        tool_version: recorded in ``metadata.tool_info.version``; defaults
            to scip-r's own version.
        manager: override the inferred package manager (``cran``,
            ``bioconductor``, ...), used in this package's symbols.
        extra_arguments: additional ``key=value`` provenance stamps for
            ``metadata.tool_info.arguments`` (e.g. a tarball digest).

    Besides provenance, the stamps record the input size (``source_files``,
    ``source_lines``, ``source_bytes``), parse health (``parse_errors``,
    ``parse_error_documents``) and runtime-effect counts
    (``s3_dynamic_registrations``, ``s3_dynamic_unresolved``,
    ``namespace_writes``).

    Raises:
        NotADirectoryError: if ``pkg_dir`` is not a directory.
    """
    from . import __version__

    pkg_dir = Path(pkg_dir)
    if not pkg_dir.is_dir():
        raise NotADirectoryError(f"not a directory: {pkg_dir}")

    package = read_description(pkg_dir, manager=manager)
    namespace = read_namespace(pkg_dir)
    files = find_r_files(pkg_dir, package.collate)
    # Read every file exactly once: both passes and the size stamps use
    # these bytes. Opening freshly written files is surprisingly costly on
    # some systems, and it dominated the batch timings before this.
    sources = {path: path.read_bytes() for path in files}
    top_level = collect_top_level_symbols(files, namespace, sources)
    s3_registrations = collect_s3_registrations(files, sources)
    for s3 in s3_registrations:
        alias = top_level.get(s3.method)
        if alias is not None and alias.kind == "value":
            alias.kind = "function"  # print.foo <- impl; registerS3method(...)

    parser = Parser(R_LANGUAGE)
    index = scip.Index()
    index.metadata.version = scip.ProtocolVersion.UnspecifiedProtocolVersion
    index.metadata.tool_info.name = "scip-r"
    index.metadata.tool_info.version = tool_version or __version__
    index.metadata.project_root = pkg_dir.resolve().as_uri()
    index.metadata.text_document_encoding = scip.TextEncoding.UTF8
    stamps = {"package": package.name, "version": package.version, "manager": package.manager}
    stamps.update(provenance(pkg_dir, package.fields))
    stamps.update(extra_arguments or {})

    all_external: dict[str, ExternalRef] = {}
    n_parse_errors = 0
    n_error_docs = 0
    n_s3_registrations = n_s3_unresolved = n_namespace_writes = 0

    for path in files:
        rel = path.relative_to(pkg_dir).as_posix()
        src = sources[path]
        tree = parser.parse(src)
        diagnostics = collect_diagnostics(tree.root_node, rel)
        if diagnostics:
            n_parse_errors += len(diagnostics)
            n_error_docs += 1
            if diagnostics_out is not None:
                diagnostics_out.extend(diagnostics)
        di = DocumentIndexer(src, rel, package, top_level, namespace, s3_registrations)
        di.index(tree.root_node)
        n_s3_registrations += di.n_s3_registrations
        n_s3_unresolved += di.n_s3_unresolved
        n_namespace_writes += di.n_namespace_writes
        index.documents.append(di.document)
        all_external.update(di.external_refs)
        if positions_out is not None:
            positions_out.extend(di.guessed_positions)

    stamps["source_files"] = str(len(files))
    stamps["source_lines"] = str(
        sum(b.count(b"\n") + (1 if b and not b.endswith(b"\n") else 0) for b in sources.values())
    )
    stamps["source_bytes"] = str(sum(len(b) for b in sources.values()))
    stamps["parse_errors"] = str(n_parse_errors)
    stamps["parse_error_documents"] = str(n_error_docs)
    stamps["s3_dynamic_registrations"] = str(n_s3_registrations)
    stamps["s3_dynamic_unresolved"] = str(n_s3_unresolved)
    stamps["namespace_writes"] = str(n_namespace_writes)
    index.metadata.tool_info.arguments.extend(f"{k}={v}" for k, v in stamps.items())

    for _symbol, ref in sorted(all_external.items()):
        info = index.external_symbols.add()
        info.symbol = ref.symbol
        info.documentation.append(ref.documentation)
        # A called name is a function. A ``pkg::name`` used as a value is
        # usually a function too, but source alone can't say.
        info.kind = (
            scip.SymbolInformation.Kind.Function
            if ref.is_call
            else scip.SymbolInformation.Kind.UnspecifiedKind
        )

    return index


def index_arguments(index: scip.Index) -> dict[str, str]:
    """``key=value`` stamps from ``metadata.tool_info.arguments`` as a dict."""
    out: dict[str, str] = {}
    for a in index.metadata.tool_info.arguments:
        if "=" in a:
            k, v = a.split("=", 1)
            out[k] = v
    return out
