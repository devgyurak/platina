"""Topic 4: Literal as text + CHECK; list[str] as text[] and jsonb."""

import json

import psycopg
from h import fmt_rows, q, roundtrip, scratch_db
from psycopg.types.json import Json, Jsonb

with scratch_db("p4") as dsn, psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
    print("#### Literal['a','b'] as text + CHECK")
    conn.execute(
        "CREATE TABLE lit(k text NOT NULL CONSTRAINT lit_k_ck CHECK (k IN ('a', 'b')), n text CHECK (n IN ('a','b')))"
    )
    for v in ("a", "c", "A", "a ", None):
        print(
            f"  k={v!r:<6}", fmt_rows(q(conn, "INSERT INTO lit(k) VALUES (%s) RETURNING k", (v,)))
        )
    print(
        "  n=None (nullable col, CHECK IN) ->",
        fmt_rows(q(conn, "INSERT INTO lit(k, n) VALUES ('a', %s) RETURNING n", (None,))),
    )
    print("  UPDATE to 'c'      ->", q(conn, "UPDATE lit SET k = %s", ("c",)))
    try:
        conn.execute("INSERT INTO lit(k) VALUES (%s)", ("c",))
    except psycopg.errors.CheckViolation as e:
        print(
            f"  diag: sqlstate={e.sqlstate} constraint={e.diag.constraint_name!r} table={e.diag.table_name!r} schema={e.diag.schema_name!r} column={e.diag.column_name!r}"
        )
    print(
        "  pg_get_constraintdef:",
        conn.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'lit_k_ck'"
        ).fetchone()[0],
    )
    print(
        "  NOT VALID + violating rows:",
        q(conn, "ALTER TABLE lit ADD CONSTRAINT lit_k2 CHECK (k IN ('b')) NOT VALID"),
        "VALIDATE ->",
        q(conn, "ALTER TABLE lit VALIDATE CONSTRAINT lit_k2"),
    )

    print("\n#### list[str] as text[]")
    LISTS = [
        ["a", "b"],
        [],
        ["b,c", '"q"', "{x}", "NULL", "", " sp ", "가"],
        ["a", None],
        [["a"], ["b"]],
        [1, 2],
    ]
    for v in LISTS:
        roundtrip(conn, "text[]", v)
    roundtrip(conn, "varchar(3)[]", ["abcd"])
    roundtrip(conn, "text[]", ("a", "b"), "tuple")
    print("  text[] = %s       :", q(conn, "SELECT %s::text[] = ARRAY['a','b']", (["a", "b"],)))
    print("  'a' = ANY(text[]) :", q(conn, "SELECT 'a' = ANY(%s)", (["a", "b"],)))
    print(
        "  array dims of '{}' :",
        q(
            conn,
            "SELECT array_ndims('{}'::text[]), cardinality('{}'::text[]), '{}'::text[] IS NULL",
        ),
    )
    print(
        "  [] into NOT NULL text[] DEFAULT '{}' ->",
        q(
            conn,
            "CREATE TEMP TABLE e(x text[] NOT NULL DEFAULT '{}'); INSERT INTO e VALUES (%s) RETURNING x"
            if False
            else "SELECT 1",
        ),
    )
    conn.execute("CREATE TEMP TABLE e(x text[] NOT NULL DEFAULT '{}')")
    print(
        "  [] into NOT NULL text[] ->",
        q(conn, "INSERT INTO e VALUES (%s) RETURNING x, x IS NULL, cardinality(x)", ([],)),
    )
    print("  [] = '{}' compare ->", q(conn, "SELECT count(*) FROM e WHERE x = %s", ([],)))
    print("  [[], []] ->", q(conn, "INSERT INTO e VALUES (%s) RETURNING x", ([[], []],)))
    print(
        "  ragged [['a'],['b','c']] ->",
        q(conn, "INSERT INTO e VALUES (%s) RETURNING x", ([["a"], ["b", "c"]],)),
    )

    print("\n#### list[str] as jsonb / json")
    for v in (
        ["a", "b"],
        Jsonb(["a", "b"]),
        Json(["a", "b"]),
        json.dumps(["a", "b"]),
        Jsonb([]),
        Jsonb(None),
        None,
        Jsonb({"k": [1, 2.5, None]}),
        Jsonb("a\u0000b"),
    ):
        roundtrip(conn, "jsonb", v)
    roundtrip(conn, "json", Jsonb(["a"]), "Jb->j")
    roundtrip(conn, "json", Json(["b", "a", "a"]), "J->j")
    print(
        "  jsonb = %s with Jsonb param :",
        q(conn, 'SELECT %s::jsonb = \'["a","b"]\'::jsonb', (Jsonb(["a", "b"]),)),
    )
    print("  jsonb ? 'a'                 :", q(conn, "SELECT %s ? 'a'", (Jsonb(["a", "b"]),)))
    print(
        "  jsonb 1.0 vs 1 equality     :",
        q(conn, "SELECT '[1.0]'::jsonb = '[1]'::jsonb, '[1.0]'::jsonb::text"),
    )
    print(
        "  jsonb Decimal/float load    :",
        fmt_rows(q(conn, "SELECT '[0.1, 1e400, 12345678901234567890]'::jsonb")),
    )
    print(
        "  jsonb duplicate keys        :",
        fmt_rows(q(conn, 'SELECT \'{"a":1,"a":2}\'::jsonb, \'{"a":1,"a":2}\'::json')),
    )
    print(
        "  jsonb key order             :",
        fmt_rows(q(conn, 'SELECT \'{"b":1,"a":2,"aa":3}\'::jsonb')),
    )
