# ADR-0017: Names of constraints and indexes, and what the migration tool compares

- Status: Proposed
- Date: 2026-12-25
- Related: design sections 6, 8.5, 9.3, 9.6, 10.9; issue #25 (also #26, #70, #71); spike 0004
  (Verdict, choices 1, 2 and 4); ADR-0009, ADR-0014

The bar for this document: the maintainer reads it and is convinced. Keep it short.

## Context
- `platina migrate` creates the first constraint and index in a user's database. Its name cannot
  change later without a migration in every such database, so the rule is needed before that.
- Alembic compares a `CHECK` by its name only, and only with `alembic.ext.checkconstraint_byname`
  (1.19.2 or later). A condition that changes under its name is not seen (spike 0004, items 2, 4).
- Index names are unique in a schema, not in a table, and PostgreSQL cuts a name after 63 bytes.
- Alembic proposes to drop a table that the `MetaData` lacks. ADR-0014 lets an entity whose module
  was not listed be silently absent, so this would drop a table that is in use.
- Two tables may refer to each other (`User.default_address_id`, `Address.user_id`). Alembic then
  creates one of them with a key to a table that does not exist yet.

## Decision
1. **Names** join their parts with two underscores: `pk__orders`, `uq__users__email`,
   `fk__items__order_id`, `ix__orders__user_id__created_at_desc`, and for a check its columns and a
   hash, `ck__orders__total_amount__d82cdf3e`. A longer name than 63 bytes is cut and ends in a hash
   of the whole. Two equal names are a `UsageError`: PostgreSQL refuses two tables or indexes of one
   name, and the error of a run names its constraint without the table.
2. **The hash is over the SQL text that Platina writes for the condition**, not over SQLAlchemy's,
   so upgrading a dependency renames nothing. The text comes from the compiler that runs use cases,
   with the values written as literals; tests pin it. A changed condition is a new name, and so a
   dropped and a created constraint.
3. **A table that no entity declares is never dropped.** It is named in the output and left alone.
   Dropping one is a line the user writes.
4. **Foreign keys are added after all tables of a migration.**
5. **`version_column(trigger=True)`** asks for the trigger of design section 6. It bumps the version
   of an `UPDATE` that did not, so Platina's own writes are not counted twice; the column gets
   `DEFAULT 1`. Every table has a function of its own, so nothing depends on another table's
   migration. It sees writes to its own table only: another program that changes a child row does
   not bump the root.
6. **The drift check compares catalogs** (spike choice 1 e): the declared tables are created in a
   scratch schema inside a transaction that is rolled back, and PostgreSQL's description of both
   sides is compared, without names. For a database that another tool migrates
   (`migrated=False`) it asks only whether what the entities declare is there, and reports a
   required column that no entity knows and a declared one that the database computes, since no
   insert can succeed then. Not compared: collations, exclusion constraints, row-level security, the
   options of an identity sequence, an index that is there twice, triggers of other names, and with
   `migrated=False` a default other than the declared one. Two
   spellings of a default that PostgreSQL keeps apart (`CURRENT_TIMESTAMP`, `now()`) are reported.
7. **`platina migrate`** (`new`, `up`, `down`, `status`) brings its own Alembic environment and
   reads `[tool.platina]` in `pyproject.toml` (`app`, `migrations`). A project with an environment
   of its own passes `autogenerate_options(entities)` to `context.configure`.
8. **No `CHECK` for the values of an enum.** A new member would then need a migration before the
   first program that writes it, and an unknown value is refused when it is loaded. Who wants one
   declares `Check(lambda: Order.status.in_(*OrderStatus))`.
9. **`enum_as="native"` stays refused.** Alembic neither creates the type of an added column nor
   sees a new member; that belongs with the other gaps of #70.

## Consequences
- Autogenerate finds the changes of a declaration, the primary key included, with two exceptions.
  It sees a rename as a drop and an add (#70). It skips a column whose type in the database
  SQLAlchemy does not know (`xid8`); the drift check reports that one. `platina migrate new` says
  that Alembic finds no difference, not that there is none. The way back from dropping such a
  column cannot run as it is written.
- Read the file before applying it: a type that changes converts the stored values, which can round
  them, and `new` names such a column. A primary key that moves while foreign keys refer to the old
  one or to the new one is refused by PostgreSQL until their lines are put in order, and one that
  was an identity until its line says `DROP IDENTITY`.
- A renamed column changes the names that contain it, so a hand-written rename renames them too.
- The drift check needs the right to create a schema. It keeps no lock on the user's tables, but it
  reads their indexes under `ACCESS SHARE`, so it waits for DDL that is in flight on one.
- `alembic` and `sqlalchemy` are the extra `platina[migrate]`; nothing at run time imports them.

## Alternatives considered
- `ix_orders_user_id` with one underscore - familiar, but table `a` with column `b_c` and table
  `a_b` with column `c` get one name.
- Readable check names and our own comparison of conditions (choice 1 b) - PostgreSQL rewrites what
  it stores, so it needs rules that follow PostgreSQL's.
- The hash in a comment on the constraint (choice 1 d) - hand-written DDL loses it without a sign.
- `alembic_utils` for the trigger - a trigger on a new table needs two migrations.

## History
- 2026-12-25 - created.
- 2026-12-25 - after the review: autogenerate finds a moved primary key; what the drift check does
  not compare is listed.
