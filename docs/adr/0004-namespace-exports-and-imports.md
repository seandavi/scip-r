# ADR 0004: Record NAMESPACE exports and imports as typed records in one stamp

- Status: proposed
- Date: 2026-12-31
- Deciders: Sean Davis

## Context

The index knows the names a package's own R code defines or uses. It uses
`NAMESPACE` to mark those as exported, to link S3 methods and to resolve
`importFrom()` names, then discards it. So `scip-r diff` misses changes and
reports others that did not happen
([#76](https://github.com/seandavi/scip-r/issues/76)):

| Case | What happened | What the index or diff says today |
| --- | --- | --- |
| `rvest` 1.0.5 to 1.1.0 | `%>%`, re-exported from magrittr, is no longer exported | only that magrittr's `%>%` is no longer *referenced* |
| `DelayedArray` 0.39.8 to 0.41.2 | the aliases `extract_array`, `is_sparse` and `write_block` are gone, but `exportMethods()` still exports the names | three exported symbols `removed`, labelled `breaking` |
| `dreamlet` 1.13.0 | imports `colsum` from `DelayedArray` and never uses it; it cannot install once `colsum` is gone | nothing |

This record settles how the index stores what the file says. No code
changes with it.

### What the format has to hold

The `NAMESPACE` files of 2,123 of the 2,125 packages in Bioconductor's
devel software repository (read from the `bioc` GitHub mirror on 2026-12-31;
two had none there):

| In the file | Packages |
| --- | --- |
| `import()` of a whole package / of more than one | 1,416 / 1,081 |
| `importClassesFrom()` / `importMethodsFrom()` | 365 / 267 |
| `exportPattern()` / with a POSIX class such as `[[:alpha:]]` | 136 / 63 |
| `import(pkg, except = ...)` | 59 |
| directives inside `if` | 6 |
| `importClassFrom()`, another spelling R accepts | 4 |
| `exportClassPattern()` | 3 |
| a renamed import or export (`local = name`) | 0 |

None had a syntax error, an unknown directive or a computed name.

What R 4.6.2 does with the unusual ones, checked by installing small
packages:

- `importFrom(pkg, local = name)` binds `local`. `export(ext = int)`
  exports **`int`**: R parses the new name and then drops it.
- When two `importFrom()` directives bring in the same name, the last wins.
- `exportMethods(f)` also exports the generic `f`, even one that is only
  imported, unless `f` is a primitive such as `length`.
- Only the branch of an `if` whose condition holds counts. The condition is
  arbitrary R code, evaluated on the machine that installs the package.

## Decision

**Store typed records in one versioned stamp, and derive everything else
from it.** Do not add a `NAMESPACE` document now. One can be added later
without changing the stamp.

### The stamp

One entry in `metadata.tool_info.arguments`: `namespace=` followed by
compact JSON. Laid out for reading:

```json
{
  "schema_version": 1,
  "exports": [
    {"kind": "name", "name": "html_table"},
    {"kind": "method", "name": "extract_array"},
    {"kind": "class", "name": "DelayedArray"},
    {"kind": "pattern", "name": "^[[:alpha:]]+"},
    {"kind": "class_pattern", "name": "^Delayed"},
    {"kind": "name", "name": "win_only",
     "when": [{"test": "tools:::.OStype() == \"windows\"", "is": true}]}
  ],
  "imports": [
    {"kind": "package", "package": "stats", "except": ["filter", "lag"]},
    {"kind": "name", "package": "magrittr", "name": "%>%"},
    {"kind": "name", "package": "dplyr", "name": "filter", "local": "dfilter"},
    {"kind": "method", "package": "BiocGenerics", "name": "residuals"},
    {"kind": "class", "package": "limma", "name": "EList"}
  ]
}
```

The records say what the file says, in file order, with duplicates kept.
Nothing in them is inferred:

- **Aliases.** A renamed import has both `name` and `local`. A renamed
  export records the name R exports, `int` above; the dropped one goes in
  `ignored_alias`. An alias made in R code
  (`extract_array <- S4Arrays::extract_array`) is a symbol in the index
  already, not a `NAMESPACE` record.
- **Patterns** are stored as written. They are matched on reading, against
  the names the index defines, so a name created at load time is not found.
- **Exclusions** are a list in `except`. R evaluates that argument, so
  anything other than names, strings or `c()` of them is kept as text in
  `except_text`, and what it excludes is unknown.
- **`if`.** Directives in both branches are recorded. `when` lists the
  enclosing conditions, outermost first, with `"is": false` for an `else`
  branch. Conditions are never evaluated.
- **Anything unreadable** (a syntax error, an unknown directive, a computed
  name) sets `"complete": false`. What is missing is then unknown, not
  absent.
- **No `NAMESPACE` file** gives `{"schema_version": 1, "file": false}`.

`S3method()` and `useDynLib()` are left out: they export no name, and S3
methods already have relationships in the index.

New optional fields do not change `schema_version`; a new meaning does. A
reader that meets a higher version treats the stamp as missing and warns.

### The tables

`scip-r export` gains `namespace_exports` and `namespace_imports`, one row
per record, with the usual four identity columns and the fields above.
Exports get three derived columns:

| column | meaning |
| --- | --- |
| `defined` | the index has a definition of this name |
| `imported_from` | the package named by the last explicit import of it, else null |
| `import_candidates` | when neither applies: the packages imported whole that do not exclude the name |

**An unknown origin stays unknown**, even with a single candidate. The name
may also be defined in a way the indexer does not see: `DelayedArray` exports
the class `integer_OR_NULL`, which it makes with `setClassUnion()`. The R
pass of [ADR 0001](0001-r-based-resolution.md) can look the origin up, and
filling it in there is a natural follow-up.

The `metadata` table gains `namespace_schema`, null when the index has no
stamp, so an empty table can be told from missing data.

### `scip-r diff` and `scip-r label`

When both indexes have a complete stamp:

- A name is exported if any `name`, `method` or matching `pattern` record
  covers it. Classes are compared separately, using `class` and
  `class_pattern` records, or `pattern` ones when there is no
  `class_pattern`, as R does. For a primitive such as `length`, a `method` record means only
  that its methods are exported. The index cannot tell which names are
  primitives, so it does not try to.
- A `removed` symbol whose name is still exported gets
  `new_exported = true` (null today). If it was exported before, its label
  becomes `possibly_breaking`: the name remains, but may stand for something
  else.
- A name that starts or stops being exported and has no symbol row gets a
  row in a new scope, `export`, with change `exported` or `unexported`.
  `package` holds `imported_from`. Dropping one is `breaking`, or
  `possibly_breaking` when only `exportMethods()` listed it; adding one is
  `additive`. Rows of scope `symbol` keep their meaning, and no name is
  reported twice.
- A name exported only under a condition counts as exported, and its row
  has `conditional = true`. A change of condition alone gives no row.
- Imports give no rows. What a changed import breaks is a question about
  two packages, answered by joining the tables.

### Old indexes

An index without the stamp is unknown, never "exports nothing". If either
side lacks a complete stamp, `diff` works as it does today, adds no `export`
rows, leaves `new_exported` null on removals, and says so on stderr.
Comparing properly means indexing the old source again. `label` must accept
diff tables written before `conditional` existed. Older versions of scip-r
ignore the new stamp.

## Tested on three packages

A throwaway prototype wrote the stamp for the real sources and worked out
which rows the rules above add to today's diff or change in it. None of the
three packages uses patterns, exclusions or `if`, so those rules rest on R's
behaviour and the survey above, not on this test.

| Case | Result |
| --- | --- |
| `rvest` | One new row: `%>%`, `unexported`, from magrittr. The other 12 dropped names already have a `removed` row. |
| `DelayedArray` | `extract_array`, `is_sparse` and `write_block` are `removed` with `new_exported = true`. No new rows: `colsum`, `read_block`, `t` and the four others that are really gone have symbol rows. R agrees: 0.41.2, installed, exports the first three names and not `colsum`, `read_block` or `t`. |
| `dreamlet` | The query below returns one row: `dreamlet` 1.13.0, `DelayedArray`, `colsum`. |

```sql
with gone as (
  select index_package as package, name from namespace_exports
  where index_package = 'DelayedArray' and index_version = '0.39.8' and kind in ('name', 'method')
  except
  select index_package, name from namespace_exports
  where index_package = 'DelayedArray' and index_version = '0.41.2' and kind in ('name', 'method')
)
select i.index_package, i.index_version, i.package, i.name
from namespace_imports i join gone using (package, name)
where i.kind in ('name', 'method');
```

Exported names the index does not define, and whether the file says where
they come from:

| Package | Not defined | Origin named | Unknown |
| --- | --- | --- | --- |
| `rvest` 1.1.0 | 2 | 2 | 0 |
| `dreamlet` 1.13.0 | 8 | 5 | 3 |
| `DelayedArray` 0.41.2 | 112 | 15 | 97 |

All the unknown ones are generics listed in `exportMethods()`, except
`integer_OR_NULL`. `DelayedArray` imports seven packages whole.

The stamp took 1.7 KB for `rvest` 1.1.0 (1% of the index), 10.4 KB for
`DelayedArray` 0.41.2 (2%) and 10.5 KB for `dreamlet` (4%).

## Alternatives considered

- **Only a `NAMESPACE` document**, with an occurrence for each name and the
  `Import` role on imports. It is what SCIP is made for, and it would give
  editors "find references" inside `NAMESPACE`. It cannot be the record:
  - SCIP has no export role, and nowhere to put a pattern, an exclusion or
    a condition. `import(pkg)` names no symbol.
  - An occurrence needs a symbol, and a symbol names its package. In
    `DelayedArray` 0.41.2, 109 of 240 export entries would be left out or
    given a guessed package.
  - Symbols say whether a name is a function (`colsum().` or `colsum.`).
    `NAMESPACE` does not, so an import that the code never uses gets a
    spelling that may not match the definition.
  - Imports would enter `external_symbols` and `occurrences`, so unused
    ones would look like references in `diff`, in call counts and in
    `api_impact.py`. `dreamlet` would go from 308 external symbols to 325.
- **Both now.** The stamp would still be the record and the document a
  partial view of it. The three cases do not need the view, no
  consumer is known to need it, and it has the last cost above. If it is wanted, it
  should be derived from the same records and leave out what has no certain
  symbol. Compatibility is not the obstacle: with such a document added to
  each package's index, the `scip` 0.10.0 commands `print`, `snapshot`,
  `stats` and `expt-convert` worked, and `lint` found no new kind of problem.
  Sourcegraph and editors were not tried.
- **One stamp per directive or per kind** (`export=a,b,c`). `index_arguments()`
  returns a dict, so repeated keys overwrite each other, and conditions and
  exclusions would need a syntax of their own.
- **A sidecar file, or tables filled at export time from the source.** The
  index would no longer be enough for `diff`, which reads two indexes and
  nothing else.

## Consequences

- `diff` and `label` can see re-exports, and the three cases come out right.
- Other SCIP tools do not see the records, since `tool_info.arguments` means
  nothing to them. That is the price of not having a document.
- The stamp is much longer than the others. It appears in the
  `tool_arguments` column, and the resolver's sidecar JSON copies all stamps
  (`source`), so the implementation should leave it out there.
- The JSON becomes a public format, to be documented in
  [parquet-schema.md](../parquet-schema.md) with the tables.
- `parse_namespace()` has gaps that the implementation has to close: it
  skips directives inside `if`, ignores `importMethodsFrom()`,
  `importClassesFrom()`, `exportClassPattern()` and `except`, drops
  `export(ext = int)` and renamed imports, and lets the *first*
  `importFrom()` of a name win.
- Patterns are matched with Python's `re`, which has no POSIX classes:
  `exportPattern("^[[:alpha:]]+")` does not match `foo` today, so those
  symbols are marked as not exported. 63 of the packages above use such a
  class. This needs fixing whatever becomes of this record, and can change
  `exported` for them.

## Open questions

- Would [bioc-package-builder](https://github.com/seandavi/bioc-package-builder)
  switch to these tables? They hold what its `api_impact.py` reads from
  `NAMESPACE` (exports, whole imports and named imports), plus the
  exclusions it ignores. This has not been decided.
- Does the author of `diff` and `label` see a problem with the `export`
  scope or the new labels? They have not been asked.
