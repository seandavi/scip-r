# Parquet / DuckDB export schema

`scip-r export --format parquet` writes one file per table into a
directory; `--format duckdb` writes the same tables into one database
file. Both come from `scipr.export.index_to_arrow`, which applies fixed
Arrow schemas, so empty tables still carry typed columns and files from
different packages can be unioned safely.

All positions are 0-based, matching SCIP. Strings are UTF-8. Column
offsets are UTF-8 byte offsets from the line start (the index declares
`UTF8CodeUnitOffsetFromLineStart`).

## Shared columns: index identity

Every row of every table carries these four columns, so files from many
packages can be unioned, and a hive-partitioned dataset (`--hive`) uses
the first two as partition keys.

| column | type | meaning |
| --- | --- | --- |
| `index_package` | string | the indexed package's name (from the `package=` stamp) |
| `index_version` | string | its version |
| `index_manager` | string | `cran`, `bioconductor`, `r`, or as overridden with `--manager` |
| `resolve_run_id` | string | run id from `scip-r resolve`; null for a purely static index. Joins to the sidecar record's `run_id` |

## Shared columns: the parsed symbol

Every row that carries a `symbol` also carries it pre-parsed, so queries
need no string splitting. scip-r's symbol convention is
`scip-r cran <package> <version> <descriptor>`; see
[`scipr.symbols`](../src/scipr/symbols.py).

| column | type | meaning |
| --- | --- | --- |
| `symbol` | string | the raw SCIP symbol string |
| `is_local` | bool | `local N` symbol, only meaningful within `relative_path` |
| `scheme` | string | always `scip-r` for symbols this tool emits |
| `manager` | string | `cran`, `bioconductor`, `r` (ships with R), or `.` when unknown (external references before `resolve`) |
| `package` | string | R package name; null for locals |
| `version` | string | package version; `.` when unknown (unresolved external reference) |
| `descriptor` | string | `name().`, `name(Sig).`, `name#`, `Class#name().`, `Class#name.` or `name.` |
| `name` | string | bare name without suffix, disambiguator or owner |
| `owner` | string | owning class of an R6/RC member (`Counter` for `Counter#add().`); null otherwise |
| `disambiguator` | string | S4 signature classes joined by `,` (e.g. `Interval`, `A,B`), trailing `ANY` dropped; null otherwise |
| `is_function` | bool | descriptor ends in `).` (functions, S4 methods, member functions) |
| `is_method` | bool | S4 method (`name(Sig).`) |
| `is_member` | bool | R6/RC method or field (`Class#name`) |
| `is_class` | bool | class descriptor (`name#`): S4, reference or R6 class |

## `metadata` (one row)

| column | type | meaning |
| --- | --- | --- |
| `tool_name` | string | `scip-r` |
| `tool_version` | string | scip-r version that wrote the index |
| `tool_arguments` | list<string> | every `key=value` provenance stamp: `package`, `version`, `manager`, `source_files`, `source_lines`, `source_bytes`, `parse_errors`, `parse_error_documents`, `s3_dynamic_registrations`, `s3_dynamic_unresolved`, `namespace_writes`, `git_commit`, `git_dirty`, `source_tarball`, `source_sha256`, Bioconductor/CRAN build fields (`git_url`, `git_branch`, `git_last_commit`, `date_publication`, `repository`, ...), and after `resolve`: `resolve_run_id`, `resolver`, `r_version`, `bioc_version` |
| `project_root` | string | `file://` URI of the indexed package root (or tarball) |
| `protocol_version` | string | SCIP protocol version name |
| `text_document_encoding` | string | `UTF8` |

## `documents`

| column | type | meaning |
| --- | --- | --- |
| `relative_path` | string | path under the package root, forward slashes (`R/foo.R`) |
| `language` | string | `R` |
| `n_symbols` | int64 | rows in `symbols` for this document |
| `n_occurrences` | int64 | rows in `occurrences` for this document |

## `symbols`

One row per symbol *defined* in a document (SCIP `SymbolInformation`).

| column | type | meaning |
| --- | --- | --- |
| `relative_path` | string | defining document |
| `kind` | string | `Function`, `Method`, `Class`, `Field`, `Variable`, … (SCIP kind name) |
| `display_name` | string | unused by scip-r (null) |
| `documentation` | list<string> | first line of the definition (`f <- function(x, y) {`), then `@export` if NAMESPACE exports it |
| `signature` | string | full call signature with every formal and its default, on one line: `f(x, n = 1L, ...)` (SCIP `signature_documentation`). Set for functions, S4 generics and methods, and R6/RC methods whose definition is a literal `function(...)` (or, for `setMethod`, a function defined in the package); null otherwise |
| `enclosing_symbol` | string | unused by scip-r (null) |
| `exported` | bool | `@export` present: the symbol is exported by NAMESPACE (`export`, `exportPattern`, `exportClasses`, `exportMethods`, or the class's generator) |
| parsed symbol columns | | see above |

## `external_symbols`

Symbols referenced but defined elsewhere. Same columns as `symbols` with
`relative_path` null, plus:

| column | type | meaning |
| --- | --- | --- |
| `guessed` | bool | true when the static pass only guessed the target (documentation says so). Always false after `scip-r resolve` succeeds for that name |

`documentation` records provenance: `pkg::name`, optionally followed by
`(unresolved call target; guessed …)`, `(imported via NAMESPACE
importFrom)`, `(generic of an S3 method registered in NAMESPACE; package
guessed)`, `(resolved by R namespace lookup via imports|base|search|namespace)`
or `(version from the installed package)`.

## `occurrences`

One row per reference or definition site.

| column | type | meaning |
| --- | --- | --- |
| `relative_path` | string | document |
| `start_line`, `start_char` | int64 | 0-based start |
| `end_line`, `end_char` | int64 | 0-based end (exclusive char) |
| `symbol_roles` | int64 | SCIP role bitmask |
| `is_definition` | bool | `symbol_roles & Definition` |
| `syntax_kind` | string | unused by scip-r (`UnspecifiedSyntaxKind`) |
| `caller` | string | symbol of the innermost top-level definition (function, S4 method, class, R6 member) whose `enclosing_range` contains this occurrence; null at top level and for a definition's own occurrence. `GROUP BY caller, symbol` is the call graph |
| `internal_access` | bool | the reference was written `pkg:::name` (reaching into internals) |
| parsed symbol columns | | see above |

## `relationships`

One row per SCIP `Relationship`. scip-r uses `is_implementation` to link
S3 and S4 methods to their generic and classes to their superclasses (S4
`contains`, R6 `inherit`).

| column | type | meaning |
| --- | --- | --- |
| `relative_path` | string | document of the owning symbol; null for external symbols |
| `symbol` | string | the method or subclass |
| `related_symbol` | string | the generic or superclass |
| `is_reference`, `is_implementation`, `is_type_definition`, `is_definition` | bool | SCIP relationship flags |

## Sidecar metadata record (`scip-r resolve`)

`scip-r resolve` writes `<output>.meta.json` next to the resolved index.
It is not a table, but it joins to the tables above on two keys:

- `run_id` equals `metadata.resolve_run_id`;
- `index.sha256` is the SHA-256 of the resolved `.scip` file.

Top-level fields: `schema_version` (2), `run_id`, `scip_r_version`,
`resolver{name,version}`, `package{name,version,manager,path,load_mode}`,
`source{package,version,manager,git_commit,git_dirty,source_tarball,source_sha256,git_url,…}`
(the static pass's stamps),
`environment{timestamp_utc,duration_seconds,r_version,r_version_string,platform,os{sysname,release,machine},locale,bioc_version,r_home,packages{name:{version,manager}}}`,
`summary{names_resolved,names_unresolved,s3_methods,s4_methods,classes,merge{…}}`,
`index{path,sha256}`.

For ecosystem-scale runs, load these records into a `runs` table keyed by
`run_id` and join to any table on `resolve_run_id` to slice results by R
version, Bioconductor release or platform.

## `scip-r diff`

`scip-r diff OLD NEW --format parquet|json` writes one table, one row per
change between two indexes of the same package. Symbols are matched on
`descriptor`, because the symbol string embeds the package version.

| column | type | meaning |
| --- | --- | --- |
| index columns | | of the **new** index, so a diff partitions with the release it describes |
| `old_index_version` | string | `index_version` of the old index |
| `old_resolve_run_id` | string | `resolve_run_id` of the old index |
| `scope` | string | `symbol` (defined in the package) or `dependency` (another package's symbol it references) |
| `change` | string | `added`, `removed`, `exported`, `unexported`, `signature_changed` (symbol scope); `added`, `removed`, `version_changed` (dependency scope) |
| `relative_path` | string | defining document on the new side, or the old side for removals; null for dependencies |
| `old_symbol`, `new_symbol` | string | the raw symbol on each side; null where absent |
| `old_signature`, `new_signature` | string | `signature` on each side (symbol scope) |
| `old_exported`, `new_exported` | bool | `exported` on each side (symbol scope) |
| `guessed` | bool | the package of a dependency is the static pass's guess (`base`), as in `external_symbols.guessed`; null for symbols |
| parsed symbol columns | | of `new_symbol`, or `old_symbol` for removals |

A signature that is null on either side is unknown, not changed, and
yields no row. `f().` and `f.` are the same binding: when the indexer can
no longer tell that `f` is a function (`f <- make_f()`), the signature
becomes unknown rather than the symbol being removed. Backticks are
ignored, so `` `%||%` `` and `"%||%"` name the same symbol. A symbol defined
more than once is taken from its last definition in collation order.
References from the package to itself (`pkg::f` inside `pkg`) are not
dependencies.

A dependency's `version_changed` needs a known version on both sides, so
it only appears between resolved indexes. Compare indexes built the same
way, both static or both resolved: `resolve` replaces guessed `base`
references with their real package, so a static index against a resolved
one shows each of them as removed and added.

```sql
-- exported API removed or reshaped between two releases
select change, descriptor, old_signature, new_signature
from read_parquet('new.diff.parquet')
where scope = 'symbol' and (old_exported or new_exported)
  and change in ('removed', 'unexported', 'signature_changed');
```

## `scip-r label`

`scip-r label DIFF --format parquet|json` writes the diff table with two
more columns:

| column | type | meaning |
| --- | --- | --- |
| `label` | string | `breaking`, `possibly_breaking`, `additive`, `cosmetic` or `internal`; null for dependency rows and for signatures that are unknown or cannot be parsed |
| `label_reason` | string | what the label rests on, findings joined by `; ` |

A symbol is part of the API when it is exported: on the old side for a
removal, the new side for an addition, and both sides for a signature
change. Otherwise its rows are `internal`. For API symbols:

| change | label |
| --- | --- |
| `removed`, `unexported` | `breaking` |
| `added`, `exported` | `additive` |
| `signature_changed` | the most severe of the findings below |

| signature finding | label |
| --- | --- |
| argument removed | `breaking`; `possibly_breaking` when the new signature has `...` to take it |
| argument added without a default | `breaking` |
| argument added with a default, after every argument a positional call can reach | `additive` |
| argument added with a default, before one of those (`...` included) | `possibly_breaking` |
| argument added whose name and an existing argument's are prefixes of each other | `possibly_breaking` |
| argument moved into or out of positional reach, or reachable arguments reordered | `possibly_breaking` |
| default removed / changed / added | `breaking` / `possibly_breaking` / `additive` |
| none of the above (spacing, quote style, comments, order of name-only arguments) | `cosmetic` |

The rules follow R's argument matching. A positional call reaches every
argument up to and including `...`, except `value` of a replacement
function (`f<-`), which R always passes by name. Arguments after `...`
match by exact name only; those before it also match abbreviations, so a
new `adjust` can capture calls that wrote `adjust=` for `adjust.method`.
Defaults are compared as tokens, ignoring spacing and quote style, so
`10` and `1e1` count as different.

```sql
-- what a release breaks, and why
select descriptor, label, label_reason
from read_parquet('diff.labels.parquet')
where label in ('breaking', 'possibly_breaking');
```

## Hive layout for many packages

`scip-r export --format parquet --hive` (or `scip-r batch --export parquet
--hive`) writes
`<table>/index_package=<pkg>/index_version=<v>/<part>.parquet`. Read a
whole fleet with:

```sql
select * from read_parquet('out/occurrences/**/*.parquet', hive_partitioning = true);
```

## Example queries

```sql
-- callers of each package function, ignoring locals and definitions
select o.relative_path, o.name, count(*) as n
from occurrences o
where o.package = 'testpkg' and not o.is_definition and not o.is_local
group by all order by n desc;

-- which dependency functions are used, at which installed version
select package, version, name, count(*) as call_sites
from occurrences
where not is_local and not is_definition and package <> 'testpkg'
group by all order by call_sites desc;

-- implementations of a generic
select r.symbol as method, r.related_symbol as generic
from relationships r where r.is_implementation;

-- what is still only a guess after resolution?
select name from external_symbols where guessed;

-- call graph: which package function calls which symbol
select caller, symbol, count(*) as n
from occurrences where caller is not null and not is_definition
group by all order by caller, n desc;

-- who reaches into another package's internals with :::
select index_package, package, name from occurrences where internal_access;

-- API surface: exported vs internal functions
select exported, count(*) from symbols where is_function group by 1;
```
