from __future__ import annotations

from pathlib import Path

import pytest

from scipr import build_index
from scipr import scip_pb2 as scip
from scipr.parser import (
    EXPORTED_DOC,
    GUESSED_NOTE,
    IMPORTED_NOTE,
    S3_GENERIC_NOTE,
    collect_top_level_symbols,
    find_r_files,
    index_arguments,
    read_description,
)
from tests.conftest import MakePackage, occurrences, symbols_at

DEF = scip.SymbolRole.Definition


# --- DESCRIPTION / file discovery -------------------------------------------


def test_read_description(make_package: MakePackage) -> None:
    root = make_package({}, name="mypkg", version="2.3.4")
    info = read_description(root)
    assert (info.name, info.version, info.manager) == ("mypkg", "2.3.4", "cran")


def test_read_description_missing_file_falls_back_to_dirname(make_package: MakePackage) -> None:
    root = make_package({}, name="loose", description=False)
    info = read_description(root)
    assert (info.name, info.version) == ("loose", "0.0.0")


def test_read_description_missing_fields(make_package: MakePackage) -> None:
    root = make_package({}, name="onlyname", version=None)
    info = read_description(root)
    assert (info.name, info.version) == ("onlyname", "0.0.0")


def test_find_r_files_only_directly_under_R_dir_and_sorted(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/zeta.R": "",
            "R/alpha.r": "",
            "R/sub/nested.R": "",  # R CMD INSTALL ignores R/ subdirectories
            "R/notes.txt": "",
            "tests/testthat/test-x.R": "",
            "vignettes/v.R": "",
        }
    )
    rel = [p.relative_to(root).as_posix() for p in find_r_files(root)]
    assert rel == ["R/alpha.r", "R/zeta.R"]


def test_find_r_files_without_R_dir_searches_whole_tree(make_package: MakePackage) -> None:
    root = make_package({"a.R": "", "deep/b.R": ""}, description=False)
    rel = [p.relative_to(root).as_posix() for p in find_r_files(root)]
    assert rel == ["a.R", "deep/b.R"]  # loose scripts: recursive


def test_build_index_rejects_non_directory(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        build_index(tmp_path / "nope")


# --- top-level symbol collection --------------------------------------------


def test_collect_top_level_symbols_kinds_and_signatures(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": "f <- function(x) x\nCONST = 42\ng <<- function() NULL\n",
            "R/b.R": "obj$field <- 1\n" + "long <- function(" + "a, " * 60 + ") NULL\n",
        }
    )
    syms = collect_top_level_symbols(find_r_files(root))
    assert set(syms) == {"f", "CONST", "g", "long"}  # obj$field is not an identifier LHS
    assert syms["f"].kind == "function"
    assert syms["CONST"].kind == "value"
    assert syms["g"].kind == "function"
    assert syms["f"].signature == "f <- function(x) x"
    assert syms["long"].signature.endswith("...")
    assert len(syms["long"].signature) == 120
    assert syms["f"].range == (0, 0, 1)


def test_later_file_wins_on_duplicate_names(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- 1\n", "R/b.R": "f <- function() 2\n"})
    syms = collect_top_level_symbols(find_r_files(root))
    assert syms["f"].kind == "function"
    assert syms["f"].file.name == "b.R"


# --- metadata ----------------------------------------------------------------


def test_metadata(testpkg_index: scip.Index, testpkg_dir: Path) -> None:
    from scipr import __version__

    md = testpkg_index.metadata
    assert md.tool_info.name == "scip-r"
    assert md.tool_info.version == __version__
    assert md.project_root == testpkg_dir.resolve().as_uri()
    assert md.text_document_encoding == scip.TextEncoding.UTF8
    assert [d.relative_path for d in testpkg_index.documents] == [
        "R/classes.R",
        "R/pipeline.R",
        "R/stats_helpers.R",
    ]
    assert all(d.language == "R" for d in testpkg_index.documents)


def test_tool_version_override(testpkg_dir: Path) -> None:
    idx = build_index(testpkg_dir, tool_version="9.9.9")
    assert idx.metadata.tool_info.version == "9.9.9"


def test_relative_paths_are_posix(make_package: MakePackage) -> None:
    root = make_package({"sub/dir/f.R": "f <- function() 1\n"}, description=False)
    idx = build_index(root)
    assert idx.documents[0].relative_path == "sub/dir/f.R"


# --- resolution on the fixture package --------------------------------------


def test_cross_file_calls_resolve_to_package_symbols(testpkg_index: scip.Index) -> None:
    occ = symbols_at(testpkg_index, "R/pipeline.R")
    assert occ["scip-r cran testpkg 0.1.0 zscore()."] == [[2, 7, 13]]
    assert occ["scip-r cran testpkg 0.1.0 winsorize()."] == [[4, 9, 18]]


def test_definition_role_and_symbol_information(testpkg_index: scip.Index) -> None:
    doc = testpkg_index.documents[2]
    assert doc.relative_path == "R/stats_helpers.R"
    infos = {s.symbol: s for s in doc.symbols}
    assert set(infos) == {
        "scip-r cran testpkg 0.1.0 zscore().",
        "scip-r cran testpkg 0.1.0 winsorize().",
    }
    z = infos["scip-r cran testpkg 0.1.0 zscore()."]
    assert z.kind == scip.SymbolInformation.Kind.Function
    assert z.documentation == ["zscore <- function(x, na.rm = TRUE) {", EXPORTED_DOC]
    defs = [
        o for o in doc.occurrences if o.symbol_roles & DEF and not o.symbol.startswith("local")
    ]
    assert [(list(o.range), o.symbol) for o in defs] == [
        ([1, 0, 6], "scip-r cran testpkg 0.1.0 zscore()."),
        ([8, 0, 9], "scip-r cran testpkg 0.1.0 winsorize()."),
    ]


def test_namespaced_calls_become_external_refs(testpkg_index: scip.Index) -> None:
    occ = symbols_at(testpkg_index, "R/stats_helpers.R")
    assert occ["scip-r . stats . quantile()."] == [[9, 15, 23]]


def test_unresolved_calls_are_guessed_as_base(testpkg_index: scip.Index) -> None:
    occ = symbols_at(testpkg_index, "R/stats_helpers.R")
    assert occ["scip-r . base . mean()."] == [[2, 8, 12]]
    assert occ["scip-r . stats . sd()."] == [[3, 7, 9]]  # importFrom(stats, sd) in NAMESPACE
    assert occ["scip-r . base . c()."] == [[8, 33, 34]]


def test_external_symbols_sorted_and_documented(testpkg_index: scip.Index) -> None:
    ext = {s.symbol: s for s in testpkg_index.external_symbols}
    assert list(ext) == sorted(ext)
    assert {
        "scip-r . base . mean().",
        "scip-r . stats . sd().",
        "scip-r . stats . quantile().",
        "scip-r . base . print().",
    } <= set(ext)
    assert ext["scip-r . base . mean()."].documentation == [f"base::mean  {GUESSED_NOTE}"]
    assert ext["scip-r . stats . quantile()."].documentation == ["stats::quantile"]
    assert ext["scip-r . stats . sd()."].documentation == [f"stats::sd  {IMPORTED_NOTE}"]
    assert ext["scip-r . base . print()."].documentation == [f"base::print  {S3_GENERIC_NOTE}"]
    assert all(s.kind == scip.SymbolInformation.Kind.Function for s in ext.values())


def test_locals_parameters_and_body_assignments(testpkg_index: scip.Index) -> None:
    occ = occurrences(testpkg_index, "R/pipeline.R")
    # run_pipeline <- function(x, clip = TRUE) {
    #   y <- zscore(x); if (clip) { y <- winsorize(y) }; y
    # }
    assert occ[1] == ([1, 25, 26], "local 0", DEF)  # x
    assert occ[2] == ([1, 28, 32], "local 1", DEF)  # clip
    assert occ[3] == ([2, 2, 3], "local 2", DEF)  # y <-
    assert ([2, 14, 15], "local 0", 0) in occ  # zscore(x)
    assert ([3, 6, 10], "local 1", 0) in occ  # if (clip)
    assert ([4, 4, 5], "local 2", 0) in occ  # y <- winsorize(y): re-assignment is not a def
    assert ([6, 2, 3], "local 2", 0) in occ  # trailing y


def test_local_ids_are_unique_per_document(testpkg_index: scip.Index) -> None:
    occ = occurrences(testpkg_index, "R/stats_helpers.R")
    defs = [(sym, rng) for rng, sym, roles in occ if sym.startswith("local") and roles & DEF]
    ids = [sym for sym, _ in defs]
    assert ids == [f"local {i}" for i in range(len(ids))]
    assert len(ids) == 7  # x, na.rm, mu, s | x, probs, qs


def test_guessed_positions(testpkg_dir: Path) -> None:
    positions: list = []
    build_index(testpkg_dir, positions_out=positions)
    sh = [
        (p["line"], p["character"], p["name"], p["enclosing"])
        for p in positions
        if p["file"] == "R/stats_helpers.R"
    ]
    assert sh == [
        (2, 8, "mean", "zscore"),
        (4, 2, "structure", "zscore"),
        (8, 33, "c", "winsorize"),
    ]
    top = {p["name"] for p in positions if p["file"] == "R/classes.R" and p["enclosing"] is None}
    assert {"representation", "standardGeneric", "list"} <= top  # setClass etc. are imports
    assert "cat" not in top  # inside print.zresult, so enclosing is set
    assert {p["enclosing"] for p in positions if p["name"] == "cat"} == {"print.zresult"}
    assert {p["enclosing"] for p in positions if p["name"] == "invisible"} == {
        "print.zresult",
        "Counter$add",
    }


# --- targeted syntax cases ---------------------------------------------------


def test_multiline_range_uses_four_elements(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x) {\n  `multi\nline` <- 1\n}\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    ranges = [rng for rng, _, _ in occ]
    assert any(len(r) == 4 for r in ranges)


def test_equals_and_superassignment_define_top_level(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "a = function() b()\nb <<- function() 1\n"})
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 a()."] == [[0, 0, 1]]
    assert occ["scip-r cran pkg 1.0.0 b()."] == [[0, 15, 16], [1, 0, 1]]
    assert idx.external_symbols == []


def test_value_symbol_kind_is_variable(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "LIMIT <- 10\nf <- function() LIMIT\n"})
    idx = build_index(root)
    infos = {s.symbol: s.kind for s in idx.documents[0].symbols}
    assert infos["scip-r cran pkg 1.0.0 LIMIT."] == scip.SymbolInformation.Kind.Variable
    assert symbols_at(idx, "R/a.R")["scip-r cran pkg 1.0.0 LIMIT."] == [[0, 0, 5], [1, 16, 21]]


def test_lambda_shorthand_and_dots(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- \\(x, ...) x + 1\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    assert ([0, 0, 1], "scip-r cran pkg 1.0.0 f().", DEF) in occ
    assert ([0, 7, 8], "local 0", DEF) in occ
    assert ([0, 15, 16], "local 0", 0) in occ
    assert not any(sym == "local 1" for _, sym, _ in occ)  # `...` is not a local


def test_locals_shadow_package_symbols(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "mean <- function(x) 1\nf <- function(mean) mean(2)\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    # inside f, `mean` is the parameter (local 1; local 0 is the first
    # function's x), not the package-level function
    assert ([1, 14, 18], "local 1", DEF) in occ
    assert ([1, 20, 24], "local 1", 0) in occ
    assert idx.external_symbols == []


def test_unresolved_bare_identifier_reads_are_skipped(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function() pi + letters\n"})
    idx = build_index(root)
    assert [sym for _, sym, _ in occurrences(idx, "R/a.R")] == ["scip-r cran pkg 1.0.0 f()."]
    assert idx.external_symbols == []


def test_for_loop_variable_is_local(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(n) {\n  for (i in seq_len(n)) print(i)\n}\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    assert ([1, 7, 8], "local 1", DEF) in occ  # i
    assert ([1, 30, 31], "local 1", 0) in occ  # print(i)
    assert ([1, 20, 21], "local 0", 0) in occ  # seq_len(n)
    ext = sorted(s.symbol for s in idx.external_symbols)
    assert ext == ["scip-r . base . print().", "scip-r . base . seq_len()."]


def test_parameter_defaults_see_earlier_parameters(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x, n = length(x)) n\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    assert ([0, 28, 29], "local 0", 0) in occ  # length(x) -> x is the parameter


def test_nested_functions_get_their_own_scope(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x) {\n  g <- function(x) x\n  g(x)\n}\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    # outer x = local 0, g = local 1, inner x = local 2
    assert ([1, 16, 17], "local 2", DEF) in occ
    assert ([1, 19, 20], "local 2", 0) in occ
    assert ([2, 2, 3], "local 1", 0) in occ
    assert ([2, 4, 5], "local 0", 0) in occ


def test_triple_colon_and_method_call_targets(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x) {\n  pkg:::hidden(x)\n  x$method(1)\n}\n"})
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r . pkg . hidden()."] == [[1, 8, 14]]
    # x$method(1): the callee is an extract expression, so `x` is a local
    # read and nothing is guessed.
    assert [s.symbol for s in idx.external_symbols] == ["scip-r . pkg . hidden()."]
    assert [2, 2, 3] in occ["local 0"]


def test_non_utf8_source_does_not_crash(make_package: MakePackage) -> None:
    root = make_package({})
    (root / "R").mkdir()
    (root / "R" / "latin1.R").write_bytes(b"f <- function() 'caf\xe9'\n")
    idx = build_index(root)
    assert [s.symbol for s in idx.documents[0].symbols] == ["scip-r cran pkg 1.0.0 f()."]


def test_empty_package(make_package: MakePackage) -> None:
    root = make_package({})
    idx = build_index(root)
    assert list(idx.documents) == []
    assert list(idx.external_symbols) == []


# --- regressions from review -------------------------------------------------


def test_named_argument_keys_are_not_reads(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x, na.rm) mean(x, na.rm = na.rm)\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    # `na.rm =` (cols 32-37) is a label; only the value `na.rm` (cols 40-45) is a read
    assert ([0, 40, 45], "local 1", 0) in occ
    assert not any(rng == [0, 32, 37] for rng, _, _ in occ)
    assert sum(1 for _, sym, _ in occ if sym == "local 1") == 2  # def + one read


def test_named_argument_key_matching_top_level_symbol(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "data <- 1\nf <- function() g(data = 2)\n"})
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 data."] == [[0, 0, 4]]  # definition only


def test_namespace_reference_without_call(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x) sapply(x, stats::median)\ng <- utils::head\n"})
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r . stats . median."] == [[0, 34, 40]]
    assert occ["scip-r . utils . head."] == [[1, 12, 16]]
    ext = {s.symbol: s for s in idx.external_symbols}
    assert ext["scip-r . stats . median."].kind == scip.SymbolInformation.Kind.UnspecifiedKind
    assert ext["scip-r . stats . median."].documentation == ["stats::median"]


def test_namespace_call_and_value_forms_are_distinct_symbols(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x) { stats::sd(x); stats::sd }\n"})
    idx = build_index(root)
    assert [s.symbol for s in idx.external_symbols] == [
        "scip-r . stats . sd().",
        "scip-r . stats . sd.",
    ]


def test_chained_top_level_assignment_defines_every_name(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "a <- b <- function() 1\nc <- d <- 2\n"})
    idx = build_index(root)
    infos = {s.symbol: s.kind for s in idx.documents[0].symbols}
    assert infos == {
        "scip-r cran pkg 1.0.0 a().": scip.SymbolInformation.Kind.Function,
        "scip-r cran pkg 1.0.0 b().": scip.SymbolInformation.Kind.Function,
        "scip-r cran pkg 1.0.0 c.": scip.SymbolInformation.Kind.Variable,
        "scip-r cran pkg 1.0.0 d.": scip.SymbolInformation.Kind.Variable,
    }
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 b()."] == [[0, 5, 6]]
    assert occ["scip-r cran pkg 1.0.0 d."] == [[1, 5, 6]]


def test_chained_assignment_inside_function(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function() { a <- b <- 1; a + b }\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    assert ([0, 18, 19], "local 0", DEF) in occ
    assert ([0, 23, 24], "local 1", DEF) in occ
    assert ([0, 35, 36], "local 1", 0) in occ


def test_right_assignment(make_package: MakePackage) -> None:
    root = make_package(
        {"R/a.R": "1 -> LIMIT\n(function(x) x) ->> g\nf <- function() { 2 -> y; y }\n"}
    )
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 LIMIT."] == [[0, 5, 10]]
    assert occ["scip-r cran pkg 1.0.0 g."] == [[1, 20, 21]]  # rhs is a paren expr, so "value"
    assert occ["local 0"] == [[1, 10, 11], [1, 13, 14]]  # the lambda's x
    assert occ["local 1"] == [[2, 23, 24], [2, 26, 27]]  # y inside f


def test_string_literal_lhs_defines_operator_and_replacement_functions(
    make_package: MakePackage,
) -> None:
    root = make_package(
        {"R/a.R": "\"%+%\" <- function(a, b) paste(a, b)\n'foo<-' <- function(x, value) x\n"}
    )
    idx = build_index(root)
    infos = {s.symbol: s.kind for s in idx.documents[0].symbols}
    assert infos == {
        "scip-r cran pkg 1.0.0 `%+%`().": scip.SymbolInformation.Kind.Function,
        "scip-r cran pkg 1.0.0 `foo<-`().": scip.SymbolInformation.Kind.Function,
    }
    occ = symbols_at(idx, "R/a.R")
    # whole string literal incl. quotes
    assert occ["scip-r cran pkg 1.0.0 `%+%`()."] == [[0, 0, 5]]


# --- one spelling per R name ------------------------------------------------


@pytest.mark.parametrize(
    ("src", "descriptor"),
    [
        ('"f<-" <- function(x, value) x\n', "`f<-`()."),
        ("`f<-` <- function(x, value) x\n", "`f<-`()."),
        ('"$<-.uneval" <- function(x, i, value) x\n', "`$<-.uneval`()."),
        ("`$.theme` <- function(x, i) x\n", "`$.theme`()."),
        ("print.demo <- function(x, ...) x\n", "`print.demo`()."),
        ("`plain` <- function(x) x\n", "plain()."),
        ("`a\\`b` <- 1\n", "`a``b`."),
    ],
)
def test_quoting_in_source_does_not_change_the_symbol(
    make_package: MakePackage, src: str, descriptor: str
) -> None:
    idx = build_index(make_package({"R/a.R": src}))
    assert [s.symbol for s in idx.documents[0].symbols] == [f"scip-r cran pkg 1.0.0 {descriptor}"]


def test_s3method_link_and_backticked_call_share_one_symbol(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": '"[.foo" <- function(x, i) x\ng <- function(x) `[`(x, 1)\n'})
    (root / "NAMESPACE").write_text('S3method("[", foo)\n')
    idx = build_index(root)
    bracket = "scip-r . base . `[`()."
    assert [s.symbol for s in idx.external_symbols] == [bracket]
    method = idx.documents[0].symbols[0]
    assert method.symbol == "scip-r cran pkg 1.0.0 `[.foo`()."
    assert [r.symbol for r in method.relationships] == [bracket]
    assert symbols_at(idx, "R/a.R")[bracket] == [[1, 17, 20]]


def test_backticked_call_finds_string_defined_function(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": '"f<-" <- function(x, value) x\ng <- function(a) `f<-`(a, 1)\n'})
    positions: list = []
    idx = build_index(root, positions_out=positions)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 `f<-`()."] == [[0, 0, 5], [1, 17, 22]]
    assert list(idx.external_symbols) == [] and positions == []


def _refs(idx: scip.Index, line: int) -> list[tuple[int, str]]:
    """(start column, symbol) of the non-local references on ``line``."""
    return [
        (o.range[1], o.symbol)
        for o in idx.documents[0].occurrences
        if o.range[0] == line and not o.symbol_roles and not o.symbol.startswith("local ")
    ]


@pytest.mark.parametrize(
    ("stmt", "expected"),
    [
        ("mcols(x) <- m", [(0, "S4Vectors . `mcols<-`().")]),
        ("m -> mcols(x)", [(5, "S4Vectors . `mcols<-`().")]),
        ("mcols(x) <<- m", [(0, "S4Vectors . `mcols<-`().")]),
        ("Pkg::mcols(x) <- m", [(5, "Pkg . `mcols<-`().")]),
        ('"mcols"(x) <- m', [(0, "S4Vectors . `mcols<-`().")]),
        ('"mcols<-"(x, m)', [(0, "S4Vectors . `mcols<-`().")]),
        ("tag(x) <- m", [(0, "SELF `tag<-`().")]),
        ("names(x)[1] <- m", [(0, "base . names()."), (0, "base . `names<-`().")]),
        ("names(x)$a <- m", [(0, "base . names()."), (0, "base . `names<-`().")]),
        (
            "tag(P::g(x), n(m)) <- m",
            [
                (0, "SELF `tag<-`()."),
                (7, "P . g()."),
                (7, "P . `g<-`()."),
                (13, "base . n()."),
            ],
        ),
        ("x[n(m)] <- m", [(2, "base . n().")]),
        ("x$a[[n(m)]] <- m", [(5, "base . n().")]),
        ("x@a <- n(m)", [(7, "base . n().")]),
        ("x$get(m)", []),
    ],
)
def test_replacement_calls(
    make_package: MakePackage, stmt: str, expected: list[tuple[int, str]]
) -> None:
    src = f'"tag<-" <- function(x, value) x\nf <- function(x, m) {{\n{stmt}\n}}\n'
    root = make_package({"R/a.R": src})
    (root / "NAMESPACE").write_text('importFrom(S4Vectors, "mcols<-")\n')
    want = [
        (col, s.replace("SELF", "scip-r cran pkg 1.0.0") if "SELF" in s else f"scip-r . {s}")
        for col, s in expected
    ]
    assert _refs(build_index(root), 2) == want


def test_replacement_call_ignores_variable_named_like_the_getter(
    make_package: MakePackage,
) -> None:
    root = make_package({"R/a.R": "f <- function(x, names) {\nnames(x) <- names\n}\n"})
    assert _refs(build_index(root), 1) == [(0, "scip-r . base . `names<-`().")]


def test_replacement_in_r6_method_keeps_member_reference(make_package: MakePackage) -> None:
    src = (
        'A <- R6Class("A", public = list(d = NULL, set = function(v) {\n'
        "names(self$d)[1] <- v\n}))\n"
    )
    assert _refs(build_index(make_package({"R/a.R": src})), 1) == [
        (0, "scip-r . base . names()."),
        (0, "scip-r . base . `names<-`()."),
        (11, "scip-r cran pkg 1.0.0 A#d."),
    ]


def test_guessed_and_qualified_names_are_plain(make_package: MakePackage) -> None:
    src = 'f <- function(x) { `names<-`(x, "b"); pkg::`g<-`(x, 1); base::`[[`(x, 1) }\n'
    positions: list = []
    idx = build_index(make_package({"R/a.R": src}), positions_out=positions)
    assert [p["name"] for p in positions] == ["names<-"]
    assert sorted(s.symbol for s in idx.external_symbols) == [
        "scip-r . base . `[[`().",
        "scip-r . base . `names<-`().",
        "scip-r . pkg . `g<-`().",
    ]


def test_namespace_operator_reads_quoted_names(make_package: MakePackage) -> None:
    src = 'f <- function(x) { stats::sd(x); stats::"sd"(x); base:::`[.data.frame`(x, 1) }\n'
    idx = build_index(make_package({"R/a.R": src}))
    assert {s.symbol: list(s.documentation) for s in idx.external_symbols} == {
        "scip-r . stats . sd().": ["stats::sd"],
        "scip-r . base . `[.data.frame`().": ["base::`[.data.frame`"],
    }
    occ = symbols_at(idx, "R/a.R")
    assert len(occ["scip-r . stats . sd()."]) == 2
    docs = [o.override_documentation for o in idx.documents[0].occurrences]
    assert ["base:::`[.data.frame`"] in [list(d) for d in docs]


def test_dotted_class_s4_and_member_names_are_escaped(make_package: MakePackage) -> None:
    src = (
        'setClass("my.class", representation(x = "numeric"))\n'
        'setGeneric("area", function(a, b) standardGeneric("area"))\n'
        'setMethod("area", signature("A", "B"), function(a, b) 1)\n'
        'Counter <- R6::R6Class("Counter", public = list(\n'
        "  `add.one` = function() self$`add.one`(),\n"
        '  "n.max" = 1\n'
        "))\n"
    )
    root = make_package({"R/a.R": src})
    idx = build_index(root)
    syms = {s.symbol.split(" ", 4)[4] for s in idx.documents[0].symbols}
    assert {
        "`my.class`#",
        "area().",
        "`area,A,B-method`().",
        "Counter#",
        "Counter#`add.one`().",
        "Counter#`n.max`.",
    } <= syms
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 Counter#`add.one`()."] == [[4, 2, 11], [4, 30, 39]]
    names = {(s.owner, s.name) for s in collect_top_level_symbols(find_r_files(root)).values()}
    assert {("Counter", "add.one"), ("Counter", "n.max"), (None, "my.class")} <= names


def test_backticked_parameter_is_the_same_local(make_package: MakePackage) -> None:
    idx = build_index(make_package({"R/a.R": "f <- function(`x`) x + `x`\n"}))
    assert symbols_at(idx, "R/a.R")["local 0"] == [[0, 14, 17], [0, 19, 20], [0, 23, 26]]


def test_destructuring_targets_are_walked_not_defined(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x, i) { x[i] <- 1; names(x) <- 'a'; x }\n"})
    idx = build_index(root)
    occ = occurrences(idx, "R/a.R")
    # x and i are read inside the targets; no new locals are created
    assert ([0, 22, 23], "local 0", 0) in occ
    assert ([0, 24, 25], "local 1", 0) in occ
    assert not any(sym == "local 2" for _, sym, _ in occ)
    assert [s.symbol for s in idx.external_symbols] == ["scip-r . base . `names<-`()."]


# --- S4 / R6 definitions ------------------------------------------------------


def test_s4_class_generic_and_method_symbols(testpkg_index: scip.Index) -> None:
    doc = testpkg_index.documents[0]
    assert doc.relative_path == "R/classes.R"
    infos = {s.symbol: s for s in doc.symbols}
    K = scip.SymbolInformation.Kind
    assert infos["scip-r cran testpkg 0.1.0 Interval#"].kind == K.Class
    assert infos["scip-r cran testpkg 0.1.0 width()."].kind == K.Function
    assert infos["scip-r cran testpkg 0.1.0 `width,Interval-method`()."].kind == K.Method
    assert infos["scip-r cran testpkg 0.1.0 Counter#"].kind == K.Class
    assert infos["scip-r cran testpkg 0.1.0 Counter."].kind == K.Variable
    occ = symbols_at(testpkg_index, "R/classes.R")
    assert occ["scip-r cran testpkg 0.1.0 Interval#"] == [[1, 9, 19]]  # the string literal
    assert occ["scip-r cran testpkg 0.1.0 width()."] == [[3, 11, 18]]
    assert occ["scip-r cran testpkg 0.1.0 `width,Interval-method`()."] == [[5, 10, 17]]
    assert occ["scip-r cran testpkg 0.1.0 Counter#"] == [[14, 19, 28]]


def test_s4_method_implements_local_generic(testpkg_index: scip.Index) -> None:
    doc = testpkg_index.documents[0]
    method = next(s for s in doc.symbols if s.symbol.endswith("`width,Interval-method`()."))
    assert [(r.symbol, r.is_implementation) for r in method.relationships] == [
        ("scip-r cran testpkg 0.1.0 width().", True)
    ]
    generic = next(s for s in doc.symbols if s.symbol.endswith(" width()."))
    assert list(generic.relationships) == []


@pytest.mark.parametrize(
    ("generic", "definition"),
    [
        ('setGeneric("area", function(x) standardGeneric("area"))', [0, 11, 17]),
        ('area <- S7::new_generic("area", "x")', [0, 0, 4]),
    ],
)
def test_generic_calls_resolve_to_generic_definition(
    make_package: MakePackage, generic: str, definition: list[int]
) -> None:
    root = make_package({"R/a.R": f"{generic}\nf <- function(s) area(s)\n"})
    occ = symbols_at(build_index(root), "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 area()."] == [definition, [1, 17, 21]]


def test_setmethod_signature_forms(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'setMethod("show", "Foo", function(object) NULL)\n'
                'setMethod("combine", c("A", "B"), function(x, y) NULL)\n'
                'setMethod("merge", signature(x = "A", y = "ANY"), function(x, y) NULL)\n'
                'methods::setMethod("length", "Foo", function(x) 0L)\n'
                'setMethod(dynamic_name, "Foo", function(x) NULL)\n'
            )
        }
    )
    idx = build_index(root)
    syms = sorted(s.symbol for s in idx.documents[0].symbols)
    assert syms == [
        "scip-r cran pkg 1.0.0 `combine,A,B-method`().",
        "scip-r cran pkg 1.0.0 `length,Foo-method`().",
        "scip-r cran pkg 1.0.0 `merge,A-method`().",  # trailing ANY dropped
        "scip-r cran pkg 1.0.0 `show,Foo-method`().",
    ]
    # external generic: no static relationship (scip-r resolve adds it)
    assert all(list(s.relationships) == [] for s in idx.documents[0].symbols)


def test_setrefclass_and_r6class_define_classes(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'Acc <- setRefClass("Account", fields = list(b = "numeric"))\n'
                'P <- R6::R6Class("Person")\n'
            )
        }
    )
    idx = build_index(root)
    infos = {s.symbol: s.kind for s in idx.documents[0].symbols}
    K = scip.SymbolInformation.Kind
    assert infos["scip-r cran pkg 1.0.0 Account#"] == K.Class
    assert infos["scip-r cran pkg 1.0.0 Person#"] == K.Class
    assert infos["scip-r cran pkg 1.0.0 Acc."] == K.Variable


def test_definer_calls_inside_functions_are_not_definitions(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": 'f <- function() setClass("Late")\n'})
    idx = build_index(root)
    assert [s.symbol for s in idx.documents[0].symbols] == ["scip-r cran pkg 1.0.0 f()."]


@pytest.mark.parametrize(
    ("src", "descriptor"),
    [
        ('suppressWarnings(setGeneric("go"))\n', "go()."),
        ('suppressWarnings(classes = "warning", expr = setGeneric("go"))\n', "go()."),
        ('invisible(setMethod("show", "Foo", function(object) NULL))\n', "`show,Foo-method`()."),
        ('invisible(suppressMessages(setClass("Foo")))\n', "Foo#"),
    ],
)
def test_definer_calls_inside_value_wrappers_are_definitions(
    make_package: MakePackage, src: str, descriptor: str
) -> None:
    idx = build_index(make_package({"R/a.R": src}))
    assert [s.symbol for s in idx.documents[0].symbols] == [f"scip-r cran pkg 1.0.0 {descriptor}"]


@pytest.mark.parametrize("src", ['identity(setClass("Foo"))\n', 'local({ setClass("Foo") })\n'])
def test_definer_calls_inside_other_calls_are_not_definitions(
    make_package: MakePackage, src: str
) -> None:
    idx = build_index(make_package({"R/a.R": src}))
    assert list(idx.documents[0].symbols) == []


def test_enclosing_function_in_positions(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                "top()\nf <- function() inner()\ng = function() { h <- function() deep(); h() }\n"
            )
        }
    )
    positions: list = []
    build_index(root, positions_out=positions)
    assert [(p["name"], p["enclosing"]) for p in positions] == [
        ("top", None),
        ("inner", "f"),
        ("deep", "g"),
    ]


# --- review-gap features ---------------------------------------------------------


def test_documents_declare_utf8_byte_offsets(testpkg_index: scip.Index) -> None:
    assert all(
        d.position_encoding == scip.PositionEncoding.UTF8CodeUnitOffsetFromLineStart
        for d in testpkg_index.documents
    )


def test_columns_are_utf8_bytes(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": 'f <- function(x) { "café"; g(x) }\n'})
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    # "café" is 6 bytes with quotes; g sits at byte 28, one past its character column
    assert occ["scip-r . base . g()."] == [[0, 28, 29]]


def test_triple_colon_is_marked_on_the_occurrence(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function() { pkg:::secret(); pkg::open() }\n"})
    idx = build_index(root)
    by_name = {o.symbol: o for o in idx.documents[0].occurrences if "pkg" in o.symbol}
    assert list(by_name["scip-r . pkg . secret()."].override_documentation) == ["pkg:::secret"]
    assert list(by_name["scip-r . pkg . open()."].override_documentation) == []


def test_tool_info_stamps(testpkg_index: scip.Index) -> None:
    stamps = index_arguments(testpkg_index)
    assert stamps["package"] == "testpkg" and stamps["version"] == "0.1.0"
    assert stamps["manager"] == "cran"
    assert "git_commit" in stamps  # the fixture lives inside this repository


def test_manager_inferred_from_biocviews_and_overridable(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function() 1\n"}, name="bpkg")
    (root / "DESCRIPTION").write_text("Package: bpkg\nVersion: 1.0\nbiocViews: Software\n")
    idx = build_index(root)
    assert [s.symbol for s in idx.documents[0].symbols] == ["scip-r bioconductor bpkg 1.0 f()."]
    assert index_arguments(idx)["manager"] == "bioconductor"
    idx = build_index(root, manager="github")
    assert [s.symbol for s in idx.documents[0].symbols] == ["scip-r github bpkg 1.0 f()."]


def test_extra_arguments_are_stamped(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function() 1\n"})
    idx = build_index(root, extra_arguments={"source_sha256": "abc"})
    assert index_arguments(idx)["source_sha256"] == "abc"


def test_exported_flag_from_namespace(testpkg_index: scip.Index) -> None:
    docs = {s.symbol: list(s.documentation) for d in testpkg_index.documents for s in d.symbols}
    assert EXPORTED_DOC in docs["scip-r cran testpkg 0.1.0 zscore()."]
    assert EXPORTED_DOC not in docs["scip-r cran testpkg 0.1.0 `print.zresult`()."]
    assert EXPORTED_DOC in docs["scip-r cran testpkg 0.1.0 Interval#"]  # exportClasses
    assert (
        EXPORTED_DOC in docs["scip-r cran testpkg 0.1.0 `width,Interval-method`()."]
    )  # exportMethods
    assert EXPORTED_DOC not in docs["scip-r cran testpkg 0.1.0 width()."]
    assert EXPORTED_DOC in docs["scip-r cran testpkg 0.1.0 Counter#"]  # via export(Counter)
    assert EXPORTED_DOC in docs["scip-r cran testpkg 0.1.0 Counter#add()."]


def test_export_pattern(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "pub <- function() 1\n.hidden <- function() 2\n"})
    (root / "NAMESPACE").write_text('exportPattern("^[^\\\\.]")\n')
    idx = build_index(root)
    docs = {s.symbol: list(s.documentation) for s in idx.documents[0].symbols}
    assert EXPORTED_DOC in docs["scip-r cran pkg 1.0.0 pub()."]
    assert EXPORTED_DOC not in docs["scip-r cran pkg 1.0.0 `.hidden`()."]


def test_backticked_names_match_namespace_exports(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                "`%||%` <- function(x, y) if (is.null(x)) y else x\n"
                '"%&&%" <- function(x, y) x && y\n'
                "`f<-` <- function(x, value) x\n"
                "`%:%` <- function(a, b) a\n"
                "`hidden<-` <- function(x, value) x\n"
                'setClass("Box", representation(x = "numeric"))\n'
                'setMethod("[", "Box", function(x, i, ...) x@x[i])\n'
            )
        }
    )
    (root / "NAMESPACE").write_text(
        'export("%||%")\nexport(`%&&%`)\nexport("f<-")\nexportPattern("^%:")\nexportMethods(`[`)\n'
    )
    idx = build_index(root)
    exported = {
        s.symbol.rsplit(" ", 1)[1]
        for s in idx.documents[0].symbols
        if EXPORTED_DOC in s.documentation
    }
    assert exported == {"`%||%`().", "`%&&%`().", "`f<-`().", "`%:%`().", "`[,Box-method`()."}


def test_no_namespace_means_no_export_marks(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function() 1\n"})
    idx = build_index(root)
    assert idx.documents[0].symbols[0].documentation == ["f <- function() 1"]


def test_importfrom_resolves_without_r(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(x) filter(x) + mutate\n"})
    (root / "NAMESPACE").write_text("importFrom(dplyr, filter, mutate)\n")
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r . dplyr . filter()."] == [[0, 17, 23]]
    assert occ["scip-r . dplyr . mutate."] == [[0, 29, 35]]
    ext = {s.symbol: s.documentation[0] for s in idx.external_symbols}
    assert ext["scip-r . dplyr . filter()."] == f"dplyr::filter  {IMPORTED_NOTE}"
    assert not any("guessed" in d for d in ext.values())


def test_s3method_links_to_local_and_qualified_generics(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                "area <- function(x, ...) UseMethod('area')\n"
                "area.square <- function(x, ...) x$s^2\n"
                "format.square <- function(x, ...) 'sq'\n"
                "summarise_it <- function(x) NULL\n"
            )
        }
    )
    (root / "NAMESPACE").write_text(
        "S3method(area, square)\nS3method(base::format, square)\n"
        "S3method(dplyr::summarise, square, summarise_it)\n"
    )
    idx = build_index(root)
    rels = {
        s.symbol: [r.symbol for r in s.relationships if r.is_implementation]
        for s in idx.documents[0].symbols
    }
    assert rels["scip-r cran pkg 1.0.0 `area.square`()."] == ["scip-r cran pkg 1.0.0 area()."]
    assert rels["scip-r cran pkg 1.0.0 `format.square`()."] == ["scip-r . base . format()."]
    assert rels["scip-r cran pkg 1.0.0 summarise_it()."] == ["scip-r . dplyr . summarise()."]
    ext = {s.symbol: s.documentation[0] for s in idx.external_symbols}
    assert ext["scip-r . base . format()."] == "base::format"  # package given, not guessed


def test_r6_members_and_self_resolution(testpkg_index: scip.Index) -> None:
    doc = testpkg_index.documents[0]
    kinds = {s.symbol: s.kind for s in doc.symbols}
    K = scip.SymbolInformation.Kind
    assert kinds["scip-r cran testpkg 0.1.0 Counter#n."] == K.Field
    assert kinds["scip-r cran testpkg 0.1.0 Counter#add()."] == K.Method
    occ = symbols_at(testpkg_index, "R/classes.R")
    assert occ["scip-r cran testpkg 0.1.0 Counter#n."] == [[16, 4, 5], [18, 11, 12], [18, 21, 22]]
    assert occ["scip-r cran testpkg 0.1.0 Counter#add()."] == [[17, 4, 7]]
    defs = {o.symbol: list(o.enclosing_range) for o in doc.occurrences if o.symbol_roles & DEF}
    assert defs["scip-r cran testpkg 0.1.0 Counter#add()."] == [17, 4, 20, 5]
    assert defs["scip-r cran testpkg 0.1.0 Counter#"] == [14, 0, 22, 1]


def test_r6_private_and_active_and_inherit(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'Base <- R6Class("Base", public = list(hello = function() 1))\n'
                'Kid <- R6Class("Kid", inherit = Base,\n'
                "  private = list(secret = 1),\n"
                "  active = list(twice = function() private$secret * 2),\n"
                "  public = list(go = function() { private$secret; self$twice; self$nothere })\n"
                ")\n"
            )
        }
    )
    idx = build_index(root)
    doc = idx.documents[0]
    syms = {s.symbol: s for s in doc.symbols}
    assert "scip-r cran pkg 1.0.0 Kid#secret." in syms
    assert "scip-r cran pkg 1.0.0 Kid#twice()." in syms
    kid = syms["scip-r cran pkg 1.0.0 Kid#"]
    assert [r.symbol for r in kid.relationships] == ["scip-r cran pkg 1.0.0 Base#"]
    occ = symbols_at(idx, "R/a.R")
    assert len(occ["scip-r cran pkg 1.0.0 Kid#secret."]) == 3  # def + 2 reads
    assert len(occ["scip-r cran pkg 1.0.0 Kid#twice()."]) == 2
    assert not any("nothere" in s for s in occ)


def test_r6_private_members_are_not_exported(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'Kid <- R6Class("Kid",\n'
                "  public = list(go = function() private$bump()),\n"
                "  private = list(secret = 1, bump = function() private$secret),\n"
                "  active = list(twice = function() private$secret * 2)\n"
                ")\n"
            )
        }
    )
    (root / "NAMESPACE").write_text("export(Kid)\n")
    idx = build_index(root)
    exported = {
        s.symbol.rsplit(" ", 1)[1]: EXPORTED_DOC in s.documentation
        for s in idx.documents[0].symbols
    }
    assert exported == {
        "Kid#": True,
        "Kid#go().": True,
        "Kid#twice().": True,
        "Kid#secret.": False,
        "Kid#bump().": False,
        "Kid.": True,
    }


def test_wrapped_r6class_defines_class_and_members(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'x <- suppressMessages(R6::R6Class("x",\n'
                "  public = list(f = function() 1),\n"
                "  private = list(p = NULL)\n"
                "))\n"
            )
        }
    )
    (root / "NAMESPACE").write_text("export(x)\n")
    idx = build_index(root)
    exported = {
        s.symbol.rsplit(" ", 1)[1]: EXPORTED_DOC in s.documentation
        for s in idx.documents[0].symbols
    }
    assert exported == {"x#": True, "x#f().": True, "x#p.": False, "x.": True}


@pytest.mark.parametrize(
    "definer",
    [
        'new_class("point", properties = list(x = class_double, y = class_double))',
        'S7::new_class(properties = list(x = class_double, y = class_double), name = "point")',
    ],
)
def test_s7_class_and_properties_exported_via_variable(
    make_package: MakePackage, definer: str
) -> None:
    root = make_package({"R/a.R": f"class_point <- {definer}\n"})
    (root / "NAMESPACE").write_text("export(class_point)\n")
    idx = build_index(root)
    K = scip.SymbolInformation.Kind
    infos = {
        s.symbol.rsplit(" ", 1)[1]: (s.kind, EXPORTED_DOC in s.documentation)
        for s in idx.documents[0].symbols
    }
    assert infos == {
        "point#": (K.Class, True),
        "point#x.": (K.Field, True),
        "point#y.": (K.Field, True),
        "class_point.": (K.Variable, True),
    }


def test_s7_parent_relationship(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'shape <- new_class("shape", parent = S7::S7_object)\n'
                'blob <- new_class("blob", S7_object)\n'
                'circle <- new_class("circle", shape)\n'
                'square <- new_class(parent = shape, name = "square")\n'
                'dot <- new_class(name = "dot", circle)\n'
            )
        }
    )
    idx = build_index(root)
    rels = {
        s.symbol.rsplit(" ", 1)[1]: [r.symbol for r in s.relationships]
        for s in idx.documents[0].symbols
        if s.symbol.endswith("#")
    }
    assert rels == {
        "shape#": [],
        "blob#": [],
        "circle#": ["scip-r cran pkg 1.0.0 shape#"],
        "square#": ["scip-r cran pkg 1.0.0 shape#"],
        "dot#": ["scip-r cran pkg 1.0.0 circle#"],
    }


def test_s7_method_forms(make_package: MakePackage) -> None:
    src = (
        "method(print, class_pt) <- function(x, ...) x\n"
        "if (FALSE) method(print, class_pt) <- function(x, ...) x\n"
        "local({\n"
        "  S7::method(plot, class_pt) <- S7::method(summary, class_pt) <- function(x, ...) x\n"
        "  a <- local(method(rev, class_pt) <- function(x) x)\n"
        "})\n"
        "suppressMessages(method(max, class_pt) <- function(x, ...) x)\n"
        "local(method(format, class_pt) <- function(x, ...) x)\n"
        "S7::method(`+`, list(class_pt, S7::class_any)) <- function(e1, e2) e1\n"
        'method(combine, list(NULL, new_S3_class(class = "by"), other::class_x)) <- combine_fn\n'
        "method(signature = class_pt, generic = base::length) <- function(x) 1L\n"
        "pt_list <- method(as.list, class_pt) <- function(x, ...) list()\n"
        'class_pt <- S7::new_class("point")\n'
    )
    idx = build_index(make_package({"R/a.R": src}))
    methods = {
        s.symbol.rsplit(" ", 1)[1]
        for s in idx.documents[0].symbols
        if s.kind == scip.SymbolInformation.Kind.Method
    }
    assert methods == {
        "`print,point-method`().",
        "`plot,point-method`().",
        "`summary,point-method`().",
        "`rev,point-method`().",
        "`max,point-method`().",
        "`format,point-method`().",
        "`+,point,class_any-method`().",
        "`combine,NULL,S3<by>,class_x-method`().",
        "`length,point-method`().",
        "`as.list,point-method`().",
    }
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 `print,point-method`()."] == [[0, 7, 12]]


@pytest.mark.parametrize(
    "src",
    [
        "f <- function() method(print, class_pt) <- function(x) x\n",
        "if (TRUE) method(print, class_pt) <- function(x) x\n",
        "for (cls in list(class_pt)) method(print, cls) <- function(x) x\n",
        'method(print, new_S4_class("P", package = "p")) <- function(x) x\n',
        "method(print, class_pt | class_b) <- function(x) x\n",
    ],
)
def test_s7_methods_not_named_statically_are_skipped(make_package: MakePackage, src: str) -> None:
    idx = build_index(make_package({"R/a.R": f'class_pt <- S7::new_class("point")\n{src}'}))
    assert not any(s.symbol.endswith("-method`().") for s in idx.documents[0].symbols)


def test_s7_method_generic_export_and_formals(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'area <- new_generic("area", "shape")\n'
                "method(area, class_pt) <- function(shape, ...) 0\n"
                "print_pt <- function(x, digits = 2) x\n"
                "method(print, class_pt) <- print_pt\n"
                'class_pt <- new_class("point")\n'
            )
        }
    )
    (root / "NAMESPACE").write_text("export(area)\n")
    idx = build_index(root)
    infos = {s.symbol.rsplit(" ", 1)[1]: s for s in idx.documents[0].symbols}
    area = infos["`area,point-method`()."]
    assert [r.symbol for r in area.relationships] == ["scip-r cran pkg 1.0.0 area()."]
    assert EXPORTED_DOC in area.documentation
    assert EXPORTED_DOC not in infos["`print,point-method`()."].documentation
    assert _signatures(idx)["`area,point-method`()."] == "area(shape, ...)"
    assert _signatures(idx)["`print,point-method`()."] == "print(x, digits = 2)"


def test_reference_class_methods(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'Acc <- setRefClass("Account", fields = list(bal = "numeric"),\n'
                "  methods = list(dep = function(x) { bal <<- bal + x; .self$bal }))\n"
            )
        }
    )
    idx = build_index(root)
    syms = {s.symbol: s.kind for s in idx.documents[0].symbols}
    K = scip.SymbolInformation.Kind
    assert syms["scip-r cran pkg 1.0.0 Account#bal."] == K.Field
    assert syms["scip-r cran pkg 1.0.0 Account#dep()."] == K.Method
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 Account#bal."] == [
        [0, 44, 47],
        [1, 60, 63],
    ]  # def, .self$bal


def test_s4_contains_relationship(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'setClass("Shape", representation("VIRTUAL"))\n'
                'setClass("Square", contains = "Shape", representation(s = "numeric"))\n'
                'setClass("Weird", contains = c("Square", "Unknown"))\n'
            )
        }
    )
    idx = build_index(root)
    rels = {s.symbol: [r.symbol for r in s.relationships] for s in idx.documents[0].symbols}
    assert rels["scip-r cran pkg 1.0.0 Square#"] == ["scip-r cran pkg 1.0.0 Shape#"]
    assert rels["scip-r cran pkg 1.0.0 Weird#"] == ["scip-r cran pkg 1.0.0 Square#"]


def test_setmethod_named_arguments(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'setMethod(f = "show", signature = "Foo", definition = function(object) NULL)\n'
                'setClass(Class = "Foo")\n'
                'setGeneric(name = "go", def = function(x) standardGeneric("go"))\n'
            )
        }
    )
    idx = build_index(root)
    assert sorted(s.symbol for s in idx.documents[0].symbols) == [
        "scip-r cran pkg 1.0.0 Foo#",
        "scip-r cran pkg 1.0.0 `show,Foo-method`().",
        "scip-r cran pkg 1.0.0 go().",
    ]


def test_field_access_is_not_a_read_of_a_top_level_name(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "n <- 1\nf <- function(x) { x$n; x@n; x$n$n }\n"})
    idx = build_index(root)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 n."] == [[0, 0, 1]]  # definition only
    assert len(occ["local 0"]) == 4  # x, x, x, x


def test_collate_order_decides_the_winner(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function() 'a'\n", "R/b.R": "f <- function() 'b'\n"})
    (root / "DESCRIPTION").write_text("Package: pkg\nVersion: 1.0.0\nCollate: 'b.R' 'a.R'\n")
    idx = build_index(root)
    assert [d.relative_path for d in idx.documents] == ["R/b.R", "R/a.R"]
    f = next(s for d in idx.documents for s in d.symbols if s.symbol.endswith(" f()."))
    assert f.documentation[0] == "f <- function() 'a'"  # a.R is sourced last


def test_dotfiles_are_skipped(make_package: MakePackage) -> None:
    root = make_package(
        {"R/a.R": "f <- function() 1\n", "R/._a.R": "garbage(\n", "R/.hidden/x.R": "g <- 1\n"}
    )
    idx = build_index(root)
    assert [d.relative_path for d in idx.documents] == ["R/a.R"]


def test_enclosing_range_on_top_level_definitions(testpkg_index: scip.Index) -> None:
    doc = testpkg_index.documents[2]  # stats_helpers.R
    z = next(
        o for o in doc.occurrences if o.symbol.endswith(" zscore().") and o.symbol_roles & DEF
    )
    assert list(z.enclosing_range) == [1, 0, 5, 1]
    refs = [o for o in doc.occurrences if not o.symbol_roles & DEF or o.symbol.startswith("local")]
    assert all(not o.enclosing_range for o in refs)


# --- findings from indexing limma ---------------------------------------------------


def test_top_level_assign_defines_a_symbol(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                'assign("[.RGList", function(object, i, j, ...) object)\n'
                'assign(x = "helper", value = 42)\n'
                'assign("elsewhere", 1, envir = globalenv())\n'
                'f <- function() { assign("local_only", 1); helper }\n'
            )
        }
    )
    idx = build_index(root)
    doc = idx.documents[0]
    kinds = {s.symbol: s.kind for s in doc.symbols}
    K = scip.SymbolInformation.Kind
    assert kinds["scip-r cran pkg 1.0.0 `[.RGList`()."] == K.Function
    assert kinds["scip-r cran pkg 1.0.0 helper."] == K.Variable
    assert not any("elsewhere" in s or "local_only" in s for s in kinds)
    occ = symbols_at(idx, "R/a.R")
    assert occ["scip-r cran pkg 1.0.0 `[.RGList`()."] == [[0, 7, 17]]  # the string literal
    assert occ["scip-r cran pkg 1.0.0 helper."] == [[1, 11, 19], [3, 43, 49]]
    assert len(occ["scip-r . base . assign()."]) == 4  # assign itself is still a call


def test_s3_registered_alias_is_a_function(make_package: MakePackage) -> None:
    root = make_package(
        {"R/a.R": ".setdimnames <- function(x, value) x\n'dimnames<-.MAList' <- .setdimnames\n"}
    )
    (root / "NAMESPACE").write_text('S3method("dimnames<-", MAList)\n')
    idx = build_index(root)
    syms = {s.symbol: s for s in idx.documents[0].symbols}
    alias = syms["scip-r cran pkg 1.0.0 `dimnames<-.MAList`()."]
    assert alias.kind == scip.SymbolInformation.Kind.Function
    assert [r.symbol for r in alias.relationships] == ["scip-r . base . `dimnames<-`()."]


# --- parse diagnostics ---------------------------------------------------------------


def test_parse_diagnostics_reported(make_package: MakePackage) -> None:
    from scipr.parser import collect_diagnostics

    root = make_package(
        {
            "R/ok.R": "f <- function(x) x\n",
            "R/bad.R": "h <- 1\ng <- function(x) {\n  x +\n}\nk <- function( { 2\n",
        }
    )
    diags: list = []
    idx = build_index(root, diagnostics_out=diags)
    stamps = index_arguments(idx)
    assert stamps["parse_errors"] == str(len(diags)) and len(diags) >= 2
    assert stamps["parse_error_documents"] == "1"
    assert {d["file"] for d in diags} == {"R/bad.R"}
    assert {d["kind"] for d in diags} <= {"error", "missing"}
    assert diags == sorted(diags, key=lambda d: (d["line"], d["character"]))
    # the parts of a broken file before the damage are still indexed; what
    # tree-sitter swallows into its recovery region is not
    assert "scip-r cran pkg 1.0.0 h." in symbols_at(idx, "R/bad.R")
    assert all(d["line"] >= 1 for d in diags)
    # clean trees short-circuit
    from tree_sitter import Parser

    from scipr.package import R_LANGUAGE

    tree = Parser(R_LANGUAGE).parse(b"f <- function(x) x\n")
    assert collect_diagnostics(tree.root_node, "x.R") == []


def test_clean_package_has_zero_parse_error_stamps(testpkg_index: scip.Index) -> None:
    stamps = index_arguments(testpkg_index)
    assert (stamps["parse_errors"], stamps["parse_error_documents"]) == ("0", "0")


def test_size_stamps(testpkg_index: scip.Index, testpkg_dir: Path) -> None:
    stamps = index_arguments(testpkg_index)
    files = sorted((testpkg_dir / "R").glob("*.R"))
    assert stamps["source_files"] == str(len(files))
    assert stamps["source_bytes"] == str(sum(f.stat().st_size for f in files))
    assert stamps["source_lines"] == str(sum(len(f.read_text().splitlines()) for f in files))


# --- signatures (SymbolInformation.signature_documentation) ------------------


def _signatures(index: scip.Index) -> dict[str, str]:
    """descriptor -> signature text, for every symbol that has one."""
    return {
        s.symbol.split(" ", 4)[4]: s.signature_documentation.text
        for d in index.documents
        for s in d.symbols
        if s.HasField("signature_documentation")
    }


def test_signature_has_every_formal(testpkg_index: scip.Index) -> None:
    sigs = _signatures(testpkg_index)
    assert sigs["zscore()."] == "zscore(x, na.rm = TRUE)"
    assert sigs["winsorize()."] == "winsorize(x, probs = c(0.05, 0.95))"
    assert sigs["`print.zresult`()."] == "print.zresult(x, ...)"
    info = next(
        s for d in testpkg_index.documents for s in d.symbols if s.symbol.endswith(" zscore().")
    )
    assert info.signature_documentation.language == "R"


def test_signature_spans_lines_and_drops_comments(make_package: MakePackage) -> None:
    src = (
        "f <- function(x,\n"
        '              method = c("a",  # the default\n'
        '                         "b"),\n'
        '              sep = "\\n  ",\n'
        "              `odd arg` = list(\n"
        "                  a = 1\n"
        "              ),\n"
        "              ...) {\n"
        "  x\n"
        "}\n"
    )
    idx = build_index(make_package({"R/a.R": src}))
    sig = _signatures(idx)["f()."]
    # Breaks fold to one space (none next to brackets); in-line spacing,
    # string contents and backticks are kept.
    assert sig == 'f(x, method = c("a", "b"), sep = "\\n  ", `odd arg` = list(a = 1), ...)'
    # documentation[0] keeps its old first-line meaning
    assert idx.documents[0].symbols[0].documentation[0] == "f <- function(x,"


@pytest.mark.parametrize(
    ("default", "expected"),
    [
        ("{\n a <- 1\n a + 1\n}", "{a <- 1; a + 1}"),
        (
            "function() {\n a <- 1 # a comment with ;\n a + 1\n}",
            "function() {a <- 1; a + 1}",
        ),
        (
            "{\n if (TRUE) {\n a <- 1\n a + 1\n }\n 3\n}",
            "{if (TRUE) {a <- 1; a + 1}; 3}",
        ),
        ("{a <- 1;\n a + 1}", "{a <- 1; a + 1}"),
        ("{\n # nothing here\n}", "{}"),
    ],
)
def test_signature_preserves_block_statement_boundaries(
    make_package: MakePackage, default: str, expected: str
) -> None:
    src = f"f <- function(x = {default}) x\n"
    sigs = _signatures(build_index(make_package({"R/a.R": src})))
    assert sigs["f()."] == f"f(x = {expected})"


def test_signature_preserves_quoted_default_tokens(make_package: MakePackage) -> None:
    src = 'f <- function(x = `a\nb`, y = "a\nb") x\n'
    sigs = _signatures(build_index(make_package({"R/a.R": src})))
    # Quoted newlines belong to the token, not to source formatting.
    assert sigs["f()."] == 'f(x = `a\nb`, y = "a\nb")'


def test_signature_empty_formals_and_lambda(make_package: MakePackage) -> None:
    idx = build_index(make_package({"R/a.R": "f <- function() 1\ng <- \\(a, b = 2) a + b\n"}))
    sigs = _signatures(idx)
    assert sigs["f()."] == "f()"
    assert sigs["g()."] == "g(a, b = 2)"


def test_signature_backticks_non_syntactic_names(make_package: MakePackage) -> None:
    src = (
        '"%+%" <- function(e1, e2) e1\n'
        '"foo<-" <- function(x, value) x\n'
        "`my fun` <- function(a) a\n"
        "`plain` <- function(b) b\n"
    )
    sigs = _signatures(build_index(make_package({"R/a.R": src})))
    assert sigs["`%+%`()."] == "`%+%`(e1, e2)"
    assert sigs["`foo<-`()."] == "`foo<-`(x, value)"
    # the signature backticks only when the name needs it
    assert sigs["`my fun`()."] == "`my fun`(a)"
    assert sigs["plain()."] == "plain(b)"


@pytest.mark.parametrize("name", [r"`a\`b`", r"`a\\b`", r"`a\nb`"])
def test_signature_preserves_escaped_function_names(make_package: MakePackage, name: str) -> None:
    src = f"{name} <- function(x) x\n"
    sigs = _signatures(build_index(make_package({"R/a.R": src})))
    assert list(sigs.values()) == [f"{name}(x)"]


def test_signature_chained_assignment(make_package: MakePackage) -> None:
    sigs = _signatures(build_index(make_package({"R/a.R": "a <- b <- function(x, y = 1) x\n"})))
    assert sigs["a()."] == "a(x, y = 1)"
    assert sigs["b()."] == "b(x, y = 1)"


def test_signature_s4_generic_and_methods(make_package: MakePackage) -> None:
    src = (
        'setGeneric("area", function(shape, ...) standardGeneric("area"))\n'
        'setGeneric(def = function(x, scale = 1) standardGeneric("grow"), name = "grow")\n'
        'setGeneric("summary")\n'
        'setMethod("area", "Square", function(shape, ...) shape@side^2)\n'
        'setMethod("area", signature = "Circle", function(shape, digits = 2L, ...) pi)\n'
        'setMethod("grow", "Square", .grow_square)\n'
        'setMethod("grow", "Circle", stats::median)\n'
    )
    impl = ".grow_square <- function(x, scale = 1) x\n"
    idx = build_index(make_package({"R/a.R": src, "R/z.R": impl}))
    sigs = _signatures(idx)
    assert sigs["area()."] == "area(shape, ...)"
    assert sigs["grow()."] == "grow(x, scale = 1)"
    assert sigs["`area,Square-method`()."] == "area(shape, ...)"
    # named `signature =` doesn't shift the positional `definition`
    assert sigs["`area,Circle-method`()."] == "area(shape, digits = 2L, ...)"
    # definition given by name: formals of that package function, even if
    # it is defined in a later file
    assert sigs["`grow,Square-method`()."] == "grow(x, scale = 1)"
    # formals source alone can't see
    assert "summary()." not in sigs
    assert "`grow,Circle-method`()." not in sigs


def test_signature_setgeneric_use_as_default(make_package: MakePackage) -> None:
    src = 'setGeneric("nrows", useAsDefault = function(x, na.rm = FALSE) NROW(x))\n'
    sigs = _signatures(build_index(make_package({"R/a.R": src})))
    assert sigs["nrows()."] == "nrows(x, na.rm = FALSE)"


def test_signature_s7_generic(make_package: MakePackage) -> None:
    src = (
        'area <- new_generic("area", "shape")\n'
        'grow <- S7::new_generic("grow", c("x", "y"), function(x, y, scale = 1) S7_dispatch())\n'
        'size <- suppressMessages(new_generic("size", "x"))\n'
    )
    idx = build_index(make_package({"R/a.R": src}))
    assert {s.kind for s in idx.documents[0].symbols} == {scip.SymbolInformation.Kind.Function}
    assert _signatures(idx) == {
        "area().": "area(shape, ...)",
        "grow().": "grow(x, y, scale = 1)",
        "size().": "size(x, ...)",
    }


def test_signature_r6_and_reference_class_methods(make_package: MakePackage) -> None:
    src = (
        'Acc <- R6::R6Class("Acc", public = list(\n'
        "  total = 0,\n"
        "  add = function(n = 1, ...) invisible(self)\n"
        "))\n"
        'Person <- setRefClass("Person", fields = list(name = "character"),\n'
        '  methods = list(greet = function(prefix = "Hi") prefix))\n'
    )
    sigs = _signatures(build_index(make_package({"R/a.R": src})))
    assert sigs["Acc#add()."] == "add(n = 1, ...)"
    assert sigs["Person#greet()."] == 'greet(prefix = "Hi")'
    assert "Acc#total." not in sigs
    assert "Person#name." not in sigs


def test_no_signature_for_values_and_classes(make_package: MakePackage) -> None:
    src = (
        "x <- 1\n"
        "wrapped <- make_wrapper(identity)\n"
        "alias <- identity\n"
        'setClass("Shape", representation("VIRTUAL"))\n'
    )
    idx = build_index(make_package({"R/a.R": src}))
    assert _signatures(idx) == {}


def test_signature_from_partially_matched_definition(make_package: MakePackage) -> None:
    src = 'setMethod("show", "A", def = function(object, n = 2) NULL)\n'
    idx = build_index(make_package({"R/a.R": src}))
    assert list(_signatures(idx).values()) == ["show(object, n = 2)"]


# --- runtime S3 registration (#59) and namespace writes (#60) -----------------


def _diags(idx: scip.Index) -> list[tuple[str, str]]:
    return [
        (d.code, d.message)
        for doc in idx.documents
        for o in doc.occurrences
        for d in o.diagnostics
    ]


def test_runtime_s3_registration_links_method_to_generic(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/methods.R": (
                "vec_proxy.sfc_POINT <- function(x, ...) x\n"
                "print.foo <- function(x, ...) x\n"
                "my_fmt <- function(x, ...) 'f'\n"
                "summary.bar <- function(object, ...) NULL\n"
                "tbl_vars.dt <- function(x) NULL\n"
            ),
            "R/zzz.R": (
                ".onLoad <- function(libname, pkgname) {\n"
                '  s3_register("vctrs::vec_proxy", "sfc_POINT")\n'
                '  registerS3method("print", "foo", envir = asNamespace("pkg"),\n'
                "    method = print.foo)\n"
                '  .S3method("format", "foo", "my_fmt")\n'
                '  register_s3_method("dplyr", "tbl_vars", "dt")\n'
                '  vctrs::s3_register("base::summary", "bar")\n'
                "}\n"
            ),
        }
    )
    idx = build_index(root)
    rels = {
        s.symbol.split(" ")[-1]: [r.symbol for r in s.relationships if r.is_implementation]
        for doc in idx.documents
        for s in doc.symbols
    }
    assert rels["`vec_proxy.sfc_POINT`()."] == ["scip-r . vctrs . vec_proxy()."]
    assert rels["`print.foo`()."] == ["scip-r . base . print()."]
    assert rels["my_fmt()."] == ["scip-r . base . format()."]
    assert rels["`tbl_vars.dt`()."] == ["scip-r . dplyr . tbl_vars()."]
    assert rels["`summary.bar`()."] == ["scip-r . base . summary()."]
    ext = {s.symbol: s.documentation[0] for s in idx.external_symbols}
    assert "guessed" in ext["scip-r . base . print()."]  # resolve will fill it in
    assert ext["scip-r . vctrs . vec_proxy()."] == "vctrs::vec_proxy"
    # the generic string at the call site references the generic
    zzz = symbols_at(idx, "R/zzz.R")
    assert zzz["scip-r . vctrs . vec_proxy()."] == [[1, 14, 32]]
    assert sorted(_diags(idx))[0] == (
        "s3-dynamic-registration",
        "registers S3 method base::summary for class bar at runtime",
    )
    args = index_arguments(idx)
    assert args["s3_dynamic_registrations"] == "5"
    assert args["s3_dynamic_unresolved"] == "0"


def test_runtime_s3_registration_non_literal_is_flagged(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/zzz.R": (
                "s3_register <- function(generic, class, method = NULL) {\n"
                "  registerS3method(generic, class, method)\n"  # vendored helper: skipped
                "}\n"
                ".onLoad <- function(...) {\n"
                "  for (type in types) s3_register('vctrs::vec_proxy', type)\n"
                "}\n"
            )
        }
    )
    idx = build_index(root)
    assert _diags(idx) == [
        (
            "s3-dynamic-registration-unresolved",
            "registers an S3 method at runtime; generic or class is not a literal (inside a loop)",
        )
    ]
    # the diagnostic sits on the s3_register call occurrence
    occ = next(o for o in idx.documents[0].occurrences if o.diagnostics)
    assert list(occ.range) == [4, 22, 33]
    assert index_arguments(idx)["s3_dynamic_unresolved"] == "1"


def test_namespace_writes_are_write_access(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/zzz.R": (
                "patch <- function() {\n"
                '  (unlockBinding)("cbind.data.frame", baseenv())\n'
                '  assign("cbind.data.frame", function(...) NULL, envir = asNamespace("base"))\n'
                '  utils::assignInNamespace("rbind.data.frame", my_rbind, "base")\n'
                '  assign("opt", 1, envir = getNamespace("other"))\n'
                '  assign("cache", 1, envir = .cache)\n'  # not a namespace: ignored
                '  assign("own", 1, envir = asNamespace("pkg"))\n'
                "}\n"
            )
        }
    )
    idx = build_index(root)
    writes = [
        (r[0], s)
        for r, s, roles in occurrences(idx, "R/zzz.R")
        if roles & scip.SymbolRole.WriteAccess
    ]
    assert writes == [
        (1, "scip-r . base . `cbind.data.frame`()."),
        (2, "scip-r . base . `cbind.data.frame`()."),
        (3, "scip-r . base . `rbind.data.frame`()."),
        (4, "scip-r . other . opt."),
        (6, "scip-r cran pkg 1.0.0 own."),
    ]
    assert [d for d in _diags(idx)][1] == (
        "namespace-write",
        "assign() writes base::cbind.data.frame at runtime",
    )
    assert len(_diags(idx)) == 4  # the own-namespace write is not flagged
    ext = {s.symbol: s.documentation[0] for s in idx.external_symbols}
    assert "written at runtime" in ext["scip-r . base . `cbind.data.frame`()."]
    assert index_arguments(idx)["namespace_writes"] == "4"


def test_for_body_is_walked_once(make_package: MakePackage) -> None:
    root = make_package({"R/a.R": "f <- function(xs) {\n  for (x in xs) g(x)\n}\n"})
    occ = occurrences(build_index(root), "R/a.R")
    assert [r for r, _, _ in occ].count([1, 16, 17]) == 1


def test_runtime_s3_registration_review_cases(make_package: MakePackage) -> None:
    root = make_package(
        {
            "R/a.R": (
                "filter <- function(x) x\n"
                "filter.foo <- function(x, ...) x\n"
                "print.bar <- function(x, ...) x\n"
                "impl <- function(x, ...) x\n"
                "format.baz <- impl\n"
                ".onLoad <- function(...) {\n"
                '  vctrs::s3_register("dplyr::filter", "foo")\n'  # explicit pkg beats local
                '  (registerS3method)(gen = "print", "bar", print.bar)\n'  # partial + parens
                '  registerS3method("format", "baz", format.baz)\n'  # alias promoted
                "}\n"
            )
        }
    )
    idx = build_index(root)
    rels = {
        s.symbol.split(" ")[-1]: [r.symbol for r in s.relationships if r.is_implementation]
        for s in idx.documents[0].symbols
    }
    assert rels["`filter.foo`()."] == ["scip-r . dplyr . filter()."]
    assert rels["`print.bar`()."] == ["scip-r . base . print()."]
    assert rels["`format.baz`()."] == ["scip-r . base . format()."]
    # every registration's diagnostic sits on the registering call's name
    occ = idx.documents[0].occurrences
    flagged = [(list(o.range), o.symbol.split(" ")[-1]) for o in occ if o.diagnostics]
    assert flagged == [
        ([6, 9, 20], "s3_register()."),
        ([7, 3, 19], "registerS3method()."),
        ([8, 2, 18], "registerS3method()."),
    ]
