# ADR-0019: What a query promises, and what `platina gen` writes

- Status: Proposed
- Date: 2026-12-25
- Related: design sections 3.3, 4.3, 4.6, 4.9, 8.5, 10.9; issue #24 (also #26, #34, #52, #83);
  spike 0001; ADR-0001, ADR-0004, ADR-0014

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- The code `platina gen` writes is committed to every user's repository. Where it goes, what its
  functions look like and when it counts as out of date cannot be changed cheaply.
- A `.sql` file and a t-string are not checked by the type checkers. What their rows are is known only
  to PostgreSQL, and PostgreSQL does not know everything: `Describe` gives the type, the table and the
  column a result comes from, and never whether it can be `NULL`.
- The app imports the generated modules, and `platina gen` needs the app's entities.
- CI often has no database (design 8.5).

## Decision

### Queries
1. A `Query[Dto]` is built by `select(...)`, `raw(...)` or a generated function, and run by
   `app.query` or a reader of `app.read(...)`. `query_sync` and `read_sync` are the sync forms.
2. **Every query runs in a `READ ONLY` transaction and is not retried.** `raw("... FOR UPDATE")` or a
   function that writes fails in PostgreSQL. A query of its own is READ COMMITTED, one round trip.
3. **The columns are compared with the DTO at every run**: names, types (by PostgreSQL's type, also
   when no row came back) and `NULL` in a field that does not take it. A misfit is a `UsageError`.
4. **A value of `raw` is cast to the column type of its class** (`{uid}` becomes `%s::uuid`), so the
   statement does not depend on what PostgreSQL guesses. `None` and an empty list have no class and
   stay as they are.
5. **`select` covers joins along declared relations, `where`, `group_by`, `order_by`, `limit` and
   `count`**, and each entity once. Anything else is SQL. What it can check it checks when the
   description is complete, that is when a `@query` method returns it or it is run: an entity that is not joined, a type, a field that would be `NULL` because of an outer
   join, a column that is not grouped.
6. After a failed query the block of `app.read` is over, because PostgreSQL runs nothing more in its
   transaction; a query whose rows do not fit leaves it usable. A statement that gives no columns
   (`COMMIT`) is no query and ends the block too. `timeout=` of `read` is one budget for the whole
   block, and with `consistency="serializable"` it also limits the wait for the safe snapshot.

### `platina gen`
7. **`<package>/queries/*.sql` becomes `<package>/generated/sql.py`**, one module per package. A query
   begins with `-- name: order_stats` and gives a class `OrderStatsRow` and a function
   `order_stats(*, since: datetime) -> Query[OrderStatsRow]`, whose body is `raw(...)`: decisions 2
   to 4 hold for it too, so a database that has changed is noticed.
8. **What PostgreSQL does not say, the file says, and the default is the careful one.** A result is
   `T | None` unless `-- not null: day, orders` names it (checked at every run); a parameter takes
   no `None` unless `-- optional: status` names it.
9. A result that is a column of an entity gets the class the entity gives it: `Id[Order]`, an enum.
   A type outside the type mapping, a native enum too, is an error that says to cast it. A parameter
   may be an enum: it takes a `str`.
10. **The tables come from the migrations**: a new database on the server of `--dsn`, dropped again.
    Platina's own tables are made in it first, since a project may apply them apart from its migrations.
    Migrations that do not make what the entities declare are an error: the module would be made from
    the old tables and count as up to date. A project without `migrations`, or `--existing`, describes
    on the database as it is. Nothing in it is read or changed. The tables that the queries name are
    compared with the entities here too, by the names and types of their columns.
11. **`platina gen --check` needs no database.** The module's head has a digest of the SQL, of what is
    declared of the tables it names, and of the generator's version, and a second one of its own text,
    so an edit by hand or a bad merge is noticed too.
12. While `platina gen` and `platina migrate` import the app, `generated.sql` is a placeholder whose
    names can be called with anything, so neither needs the module it helps to make, and a query kept
    as a constant does not stop them. A `generated/sql.py` that somebody else wrote is imported as it
    is. The module that is there is not used even when it still works: it can be older than the code
    that calls it, or name an entity that is gone, and then neither command could run.

## Consequences
- `--check` does not see a change of a table or a column that no entity declares, nor, with
  `--existing`, that an `integer` column became the `bigint` that is declared (`sum(...)` of it has
  another type then). The check at run time does.
- A table counts as named when its name is a word anywhere in the files, so a change of an entity
  sometimes asks for a run that changes only the digest.
- `platina gen` needs a role that may create a database, or `--existing`. One that is killed (not
  interrupted) leaves its database, `platina_gen_<hex>`, to be dropped by hand.
- While `platina gen` and `platina migrate` import the app, a module may name a generated class and keep
  what a generated function returns, but not look into either (`dataclasses.fields(OrderStatsRow)`
  at the top of a module). The error says so.
- An app that lists a module and not its package has the queries of that one package.
- In a slice, `:` before a name begins a parameter: write `a[low : high]`, not `a[low:high]`.
- A parameter or a column whose name is a Python keyword or begins with `_` is refused: name it with
  `AS`.
- `-- not null:` is a claim, and a wrong one fails in production, at the first `NULL`.

## Alternatives considered
- **Infer `NOT NULL` from the table's constraint**: wrong behind an outer join, which `Describe` does
  not show. sqlc parses the SQL for this and still has overrides.
- **`:name!` and `:name?` marks in the SQL** (as in PgTyped): the text is then no SQL that an editor
  or `psql` reads.
- **One module per `.sql` file**: more imports, and two files could give the same class name.
- **Commit the described schema and check against it**: sees every table, and is one more large file
  that has to be kept up to date.
