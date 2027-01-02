# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Function signatures: functions, S4 generics and methods, and R6 /
  reference-class methods carry their full formals in SCIP
  `SymbolInformation.signature_documentation` (`language = "R"`, text like
  `f(x, method = c("a", "b"), ...)`), however many lines the definition
  spans; comments inside defaults are dropped. A `setMethod` whose
  definition names a function from the same package borrows its formals.
  Exported as a new `signature` column in the `symbols` and
  `external_symbols` tables. `documentation[0]` keeps its first-line
  meaning. Rationale: [ADR 0002](docs/adr/0002-static-function-signatures.md).
- `scip-r diff OLD NEW` (#28): compares two indexes of one package and
  reports, one row per change, symbols added, removed, exported or
  unexported, signature changes, and references to other packages'
  symbols added, removed or with a changed version. Symbols are matched
  on their parsed descriptor; a null signature counts as unknown, not
  changed. Output as a markdown summary (default), JSON, or Parquet with
  the same index columns as the export tables. Python API in `scipr.diff`.
- `scip-r label DIFF` (#28): reads a diff table and labels each change to
  a symbol `breaking`, `possibly_breaking`, `additive`, `cosmetic` or
  `internal`, with the reason. Signatures are compared argument by
  argument, so an argument with a default added at the end is additive
  and one inserted before an existing positional argument is possibly
  breaking. Python API in `scipr.labels`.
- S7 classes and generics (#74). `class_ggplot <- S7::new_class("ggplot", ...)`
  defines `ggplot#`, exported when `class_ggplot` is; its `properties` are
  fields (`ggplot#data.`), and a `parent` defined in the package is linked
  as for R6 `inherit`. A variable assigned `new_generic(...)` is a
  function, with the formals of `fun` or else the dispatch arguments and
  `...`.
- S7 methods (#74): `method(print, class_ggplot) <- function(x, ...)` is
  `` `print,ggplot-method`(). ``, named as S4 methods are. A class held by
  a package variable is named by its class, in any file; any other is kept
  as written without `pkg::`, and `new_S3_class("by")` is `S3<by>`, as S7
  prints it. Multiple dispatch (`list(...)`), chained assignments and
  methods in a top-level `local()` or `suppressMessages()` are indexed; a
  method for a union of classes is not. A method given by name borrows
  that function's formals, and `scip-r label` treats a removed S7 method
  like a removed S4 one.

### Changed

- Symbol strings now follow SCIP's descriptor grammar (#71), so each R
  name has one spelling however the source quoted it. A name with
  anything other than ASCII letters, digits and `_+-$` is in backticks,
  and an S4 method is named as R documents it: `print.demo().` becomes
  `` `print.demo`(). ``, `f<-().` becomes `` `f<-`(). `` and `area(A,B).`
  becomes `` `area,A,B-method`(). ``. The `name` column is always the
  plain R name (`print.demo`, `f<-`, `area`); `disambiguator` is still
  `A,B`. Indexes made by earlier versions should be rebuilt; `scip-r diff`
  still matches an old index against a new one. New in `scipr.symbols`:
  `escape_name` and `ParsedSymbol.canonical_descriptor`.

### Fixed

- Names written in backticks now match NAMESPACE: `` `%||%` <- function``
  is flagged exported by `export("%||%")`, and `` export(`f<-`) ``,
  `` exportMethods(`[`) `` and `` importFrom(pkg, `f`) `` match quoted or
  backticked definitions alike.
- R6 members in `private = list(...)` are no longer flagged exported;
  `public` and `active` members still follow their class.
- A call written `` `f<-`(x, v) `` now finds the package's own `"f<-"`
  definition instead of a guessed `base` symbol, and `scip-r resolve`
  resolves backticked calls such as `` `names<-`(x, v) ``, which it used
  to leave unresolved (#71). `pkg::"f"` is the same symbol as `pkg::f`.
- `f(x) <- v` is recorded as a call to `` `f<-` `` instead of `f`, resolved
  like any other call, and in a nested target such as `names(x)[1] <- v`,
  `names` refers to both `names` and `` `names<-` `` (#82). A call through
  a string, `"f<-"(x, v)`, is recorded too. Rebuild older indexes before
  comparing: `scip-r diff` against one reports these references as
  dependency changes.
- Strings in NAMESPACE are read as R reads them, escapes included, so
  `exportPattern("\\.foo$")` matches names ending in `.foo`.
- A class, generic or method defined inside `suppressMessages`,
  `suppressWarnings` or `invisible` is indexed, as in callr's
  `r_session <- suppressMessages(R6::R6Class(...))` (#72). Other wrappers,
  `local` included, are still not looked through.

## [0.3.0] - 2026-12-05

### Added

- Runtime S3 registration (#59): `registerS3method()`, `.S3method()`,
  `s3_register()` and `register_s3_method()` calls with literal arguments
  link the method to its generic like NAMESPACE `S3method`, and the
  generic string references the generic symbol. Each call site carries a
  `s3-dynamic-registration` diagnostic, or
  `s3-dynamic-registration-unresolved` (noting when it sits in a loop)
  when the generic or class is not a literal.
- Namespace writes (#60): `assign(envir = asNamespace()/getNamespace()/
  baseenv())`, `assignInNamespace()` and `unlockBinding()` with a literal
  name are `WriteAccess` occurrences on the target symbol; writes into
  another package's namespace carry a `namespace-write` warning
  diagnostic. Calls through a parenthesized callee (`(unlockBinding)(...)`)
  are recognized.
- New `tool_info.arguments` stamps: `s3_dynamic_registrations`,
  `s3_dynamic_unresolved`, `namespace_writes`.
- Parse diagnostics: every index stamps `parse_errors` and
  `parse_error_documents` (tree-sitter error and missing nodes) into
  `tool_info.arguments`; `build_index(diagnostics_out=...)` returns the
  positions; `scip-r index --stats` warns when a package has any;
  `scip-r batch` writes `diagnostics.json` per affected package.
- `scip-r batch` records per-phase timings, file/line/byte counts and
  worker peak RSS per package, and writes `batch-meta.json` (versions,
  platform, workers, wall time).
- `benchmarks/sweep.py`: the tier-1 robustness sweep over a whole
  CRAN-style repository (fetch, run, report), with results for the
  Bioconductor software set in `benchmarks/RESULTS.md`.
- `examples/limma/`: an end-to-end call-graph example on Bioconductor's
  limma (networkx and igraph scripts, rendered graphs, metrics).
- Top-level `assign("name", value)` defines `name`; names registered as
  S3 methods in NAMESPACE are functions even when aliased to a value
  (`"dimnames<-.MAList" <- .setdimnames`). Both found by indexing limma.
- The resolver resolves every name scip-r asks about (including
  operators such as `[`) and reports versions and managers for installed
  dependencies referenced with `pkg::` even when loading did not pull
  them in.
- `scip-r index` accepts a source tarball (`.tar.gz`); the digest is
  stamped as provenance. `--manager` overrides the manager inferred from
  DESCRIPTION (`biocViews` gives `bioconductor`, `Priority: base` gives
  `r`, default `cran`).
- `scip-r batch`: index (and optionally resolve and export) many
  packages with `--jobs`, per-package output directories, isolated
  failures and a `summary.jsonl`.
- `scip-r resolve --installed NAME` resolves against an installed
  package via `loadNamespace()` instead of compiling a checkout.
- `scip-r export --format parquet --hive` writes a hive-partitioned
  dataset (`<table>/index_package=…/index_version=…/`).
- NAMESPACE is parsed statically: exported symbols carry `@export` (and
  an `exported` column), `importFrom` names resolve to their package
  without R, `S3method` registrations link methods to generics.
- R6 and reference-class members become `Class#name().` / `Class#name.`
  symbols; `self$x` / `private$x` resolve inside their methods. S4
  `contains` and R6 `inherit` become class-hierarchy relationships;
  `setMethod` named arguments are parsed and signatures drop trailing
  `ANY` so they match R's method tables.
- Every definition occurrence carries `enclosing_range`; the export
  derives a `caller` column from it. `pkg:::name` references are marked
  (`internal_access`). Every exported row carries `index_package`,
  `index_version`, `index_manager`, `resolve_run_id`.
- Provenance stamps in `tool_info.arguments`: `package`, `version`,
  `manager`, `git_commit`, `git_dirty`, `source_tarball`,
  `source_sha256`, Bioconductor/CRAN build fields; the resolver adds
  `bioc_version` and records package managers (resolution schema 2).
  The sidecar record gains a `source` block.
- `scip-r resolve`: an optional second pass that loads the package in a
  real R session (`pkgload`) and replaces guessed call targets with
  namespace-resolved packages and installed versions, links S3 and S4
  methods to their generics with `is_implementation` relationships, and
  writes a sidecar metadata record (R version, platform, loaded
  namespaces) keyed by a `run_id` that is also stamped into the index and
  exposed as `metadata.resolve_run_id` on export. See `docs/resolve.md`
  and ADR 0001.
- The static pass emits class, generic and S4 method symbols for
  `setClass`, `setRefClass`, `R6Class`, `setGeneric` and `setMethod`
  calls (`Name#`, `generic().`, `generic(Sig).`), and links a method to a
  generic defined in the same package.
- Guessed positions (`--emit-positions`) carry `name` and `enclosing`.
- Export tables gain `tool_arguments`, `resolve_run_id` (metadata) and
  `disambiguator`, `is_method`, `is_class` (parsed symbol columns).
- Docs: `docs/parquet-schema.md`, `docs/python-api.md`, `docs/resolve.md`,
  `docs/security.md`, `docs/adr/0001-r-based-resolution.md`, and an
  architecture diagram in the README.
- `actions/resolve/` composite action (index + resolve with R in CI); an
  R job in CI runs the resolver end to end on the fixture package.
- `scip-r` is now a typer application with subcommands: `index`, `stats`,
  `print`, and `export`; `--version`/`-V`.
- `scip-r export --format parquet|duckdb` converts an index into flat
  tables (`metadata`, `documents`, `symbols`, `external_symbols`,
  `occurrences`, `relationships`), with the symbol string pre-parsed into
  `package`/`version`/`name`/`is_function`/`is_local` columns. Requires the
  optional `export` extra (`pip install "scip-r[export]"`).
- Public Python API: `scipr.build_index`, `load_index`, `write_index`,
  `summarize`, `parse_symbol`; `scipr.export.index_to_rows` needs no
  optional dependencies.
- Test suite (pytest) with a golden index for the fixture package; CI on
  Linux and macOS for Python 3.10 to 3.13; ruff, mypy, pre-commit.
- LICENSE (MIT), THIRD_PARTY_NOTICES (tree-sitter-r, SCIP proto, and
  friends), CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, issue and PR
  templates, Dependabot, release workflow.

### Changed

- Source moved to a `src/` layout; build backend is hatchling; version is
  single-sourced from `scipr.__init__`.
- `for`-loop variables inside functions are now emitted as locals.
- Parameter default expressions resolve names in the function's own scope
  (previously the enclosing scope), matching R's lazy evaluation.
- `metadata.tool_info.version` records the installed scip-r version
  instead of a hard-coded string.
- Document `relative_path` always uses forward slashes.
- External symbols seen only from source now use `.` for the manager
  (`scip-r . stats . sd().`) instead of asserting `cran`; the resolver
  fills in `cran`, `bioconductor` or `r`.
- Minimum Python is 3.10; `protobuf` is pinned to `>=7.35.1,<8` to match
  the generated bindings.
- The example package and its index live under `tests/fixtures/`. The
  fixture now has a NAMESPACE, an S3 method, an S4 class/generic/method
  and an R6 class.

### Fixed

- The body of a `for` loop was indexed twice, duplicating every
  occurrence inside it.
- Documents now declare `UTF8CodeUnitOffsetFromLineStart`, matching the
  byte columns tree-sitter reports (#11).
- `x$field` / `x@slot` no longer emit a reference to a top-level symbol
  that happens to share the field's name.
- `Collate` order is honoured when deciding which duplicate definition
  wins (#14). Dotfiles (including macOS `._*` files in tarballs) are
  skipped, as R does.
- Named-argument labels (`f(na.rm = na.rm)`) were indexed as variable
  reads of `na.rm`, producing a spurious reference occurrence at the label
  position whenever the label matched an in-scope name. Only the value is
  walked now. The fixture golden index was regenerated (45 to 42
  occurrences).
- `pkg::name` used as a value rather than called (`sapply(x, stats::median)`)
  was silently dropped; it is now a non-call external reference with a
  `name.` descriptor and `UnspecifiedKind`.
- Chained top-level assignment (`a <- b <- 1`) lost the inner name; every
  name in the chain is now defined.
- Right assignment (`1 -> x`, `->>`) and string-literal targets
  (`"%+%" <- function(a, b) ...`, `"foo<-" <- function(x, value) ...`) are
  now recognised as definitions.
- `index -o`, `--emit-positions` and `export -o` create missing parent
  directories instead of failing with a traceback.

### Removed

- The untested languageserver-based resolver (`ls_index.R` and the
  `.github-action/` composite action). `scip-r resolve` replaces it; see
  ADR 0001 for why LSP was the wrong mechanism.
- The prebuilt Linux `tree-sitter-r` wheel is no longer tracked in the
  repository; install `tree-sitter-r` from its git tag instead (see README).

## [0.1.0] - 2026-09-12

Initial prototype: two-pass tree-sitter indexer, argparse CLI, untested
languageserver resolver script.

[Unreleased]: https://github.com/seandavi/scip-r/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/seandavi/scip-r/compare/v0.1.0...v0.3.0
[0.1.0]: https://github.com/seandavi/scip-r/releases/tag/v0.1.0
