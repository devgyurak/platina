"""Topic 3: Enum / IntEnum / StrEnum into text+CHECK vs native enum, register_enum."""

import enum

import psycopg
from h import fmt_rows, q, scratch_db, sent
from psycopg.types.enum import EnumInfo, register_enum


class Color(enum.Enum):
    RED = "red"
    GREEN = "green"


class Pri(enum.IntEnum):
    LOW = 1
    HIGH = 2


class Status(enum.StrEnum):
    ACTIVE = enum.auto()
    DONE = enum.auto()


class Same(enum.Enum):  # name == value
    a = "a"
    b = "b"


MEMBERS = [Color.RED, Pri.LOW, Status.ACTIVE, Same.a]

DDL = """
CREATE TYPE color AS ENUM ('red', 'green');
CREATE TYPE color_n AS ENUM ('RED', 'GREEN');
CREATE TYPE pri AS ENUM ('LOW', 'HIGH');
CREATE TYPE status AS ENUM ('active', 'done');
CREATE TYPE sz AS ENUM ('small', 'medium', 'large');
CREATE TABLE t(
  c_txt_val text CHECK (c_txt_val IN ('red', 'green')),
  c_txt_name text CONSTRAINT c_txt_name_ck CHECK (c_txt_name IN ('RED', 'GREEN')),
  p_txt text CHECK (p_txt IN ('1', '2')),
  p_int integer CHECK (p_int IN (1, 2)),
  s_txt text CHECK (s_txt IN ('active', 'done')),
  c_nat color, c_nat_n color_n, p_nat pri, s_nat status
);
"""

COLS = {
    Color: ["c_txt_val", "c_txt_name", "c_nat", "c_nat_n"],
    Pri: ["p_txt", "p_int", "p_nat"],
    Status: ["s_txt", "s_nat"],
    Same: ["c_txt_val"],
}


def matrix(conn, title):
    print(f"\n#### {title}")
    for m in MEMBERS:
        print(f"  {m!r:<28} sent={sent(conn, m)}")
        for col in COLS[type(m)]:
            r = q(conn, f"INSERT INTO t({col}) VALUES (%s) RETURNING {col}::text, {col}", (m,))
            q(
                conn,
                f"SELECT {col} FROM (SELECT %s::text AS x) s, LATERAL (SELECT {col} FROM t WHERE {col} IS NOT NULL LIMIT 1) z",
                ("x",),
                binary=True,
            )
            print(f"      -> {col:<11} {fmt_rows(r):<70}")
        conn.execute("DELETE FROM t")


with scratch_db("p3") as dsn:
    with psycopg.connect(dsn, autocommit=True) as c0:
        c0.execute(DDL)
    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
        matrix(conn, "default adapters (no register_enum)")
        conn.execute(
            "INSERT INTO t(c_nat, c_nat_n, p_nat, s_nat) VALUES ('red','RED','LOW','active')"
        )
        print(
            "\n  load native, default adapters, text  :",
            fmt_rows(q(conn, "SELECT c_nat, c_nat_n, p_nat, s_nat FROM t")),
        )
        print(
            "  load native, default adapters, binary:",
            fmt_rows(q(conn, "SELECT c_nat, c_nat_n, p_nat, s_nat FROM t", binary=True)),
        )
        print(
            "  load native[] default, text          :",
            fmt_rows(q(conn, "SELECT ARRAY[c_nat] FROM t")),
        )
        print(
            "  load native[] default, binary        :",
            fmt_rows(q(conn, "SELECT ARRAY[c_nat] FROM t", binary=True)),
        )
        print(
            "  c_nat = %s (Color.RED)               :",
            q(conn, "SELECT count(*) FROM t WHERE c_nat = %s", (Color.RED,)),
        )
        print(
            "  c_nat = %s ('red' str)               :",
            q(conn, "SELECT count(*) FROM t WHERE c_nat = %s", ("red",)),
        )
        print(
            "  c_nat = ANY(%s) ['red']              :",
            q(conn, "SELECT count(*) FROM t WHERE c_nat = ANY(%s)", (["red"],)),
        )
        print(
            "  c_nat = 'purple' literal             :",
            q(conn, "SELECT count(*) FROM t WHERE c_nat = 'purple'"),
        )
        conn.execute("DELETE FROM t")
        # CHECK diagnostics
        try:
            conn.execute("INSERT INTO t(c_txt_val) VALUES (%s)", (Color.RED,))
        except psycopg.Error as e:
            print(
                f"\n  CHECK violation: sqlstate={e.sqlstate} class={type(e).__name__} constraint={e.diag.constraint_name} table={e.diag.table_name} column={e.diag.column_name} msg={e.diag.message_primary!r} detail={e.diag.message_detail!r}"
            )
        try:
            conn.execute("INSERT INTO t(c_nat) VALUES (%s)", ("purple",))
        except psycopg.Error as e:
            print(
                f"  native bad label: sqlstate={e.sqlstate} class={type(e).__name__} constraint={e.diag.constraint_name} column={e.diag.column_name} msg={e.diag.message_primary!r}"
            )

    print("\n#### register_enum on conn.adapters (default mapping = member NAME)")
    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
        for name, _cls in (("color", Color), ("color_n", Color), ("pri", Pri), ("status", Status)):
            info = EnumInfo.fetch(conn, name)
            print(
                f"  EnumInfo {name}: oid={info.oid} array_oid={info.array_oid} labels={info.labels}"
            )
        conn.execute(
            "INSERT INTO t(c_nat, c_nat_n, p_nat, s_nat) VALUES ('red','RED','LOW','active')"
        )
        for name, cls in (("color", Color), ("pri", Pri), ("status", Status)):
            register_enum(EnumInfo.fetch(conn, name), conn, cls)
        print(
            "  global psycopg.adapters has Color dumper?",
            type(psycopg.adapters.get_dumper(Color, psycopg.adapt.PyFormat.AUTO)).__name__,
        )
        for col in ("c_nat", "p_nat", "s_nat"):
            print(
                f"  load {col} text  :",
                fmt_rows(q(conn, f"SELECT {col} FROM t")),
                "| binary:",
                fmt_rows(q(conn, f"SELECT {col} FROM t", binary=True)),
            )
        conn.execute("DELETE FROM t")
        matrix(conn, "after register_enum(color->Color, pri->Pri, status->Status) default mapping")

    print("\n#### register_enum with mapping={m: m.value} (Color->color, Status->status)")
    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
        register_enum(
            EnumInfo.fetch(conn, "color"), conn, Color, mapping={m: m.value for m in Color}
        )
        register_enum(
            EnumInfo.fetch(conn, "status"), conn, Status, mapping={m: m.value for m in Status}
        )
        register_enum(EnumInfo.fetch(conn, "pri"), conn, Pri)
        conn.execute("INSERT INTO t(c_nat, p_nat, s_nat) VALUES ('red','LOW','active')")
        for col in ("c_nat", "p_nat", "s_nat"):
            print(
                f"  load {col} text  :",
                fmt_rows(q(conn, f"SELECT {col} FROM t")),
                "| binary:",
                fmt_rows(q(conn, f"SELECT {col} FROM t", binary=True)),
            )
        print(
            "  load ARRAY[c_nat] text:",
            fmt_rows(q(conn, "SELECT ARRAY[c_nat] FROM t")),
            "binary:",
            fmt_rows(q(conn, "SELECT ARRAY[c_nat] FROM t", binary=True)),
        )
        print(
            "  c_nat = ANY(%s) [Color.RED]:",
            q(conn, "SELECT count(*) FROM t WHERE c_nat = ANY(%s)", ([Color.RED],)),
            "sent",
            sent(conn, [Color.RED]),
        )
        conn.execute("DELETE FROM t")
        matrix(conn, "after register_enum with value mapping")
        print(
            "  text col WHERE c_txt_val = %s (Color.RED, registered):",
            q(conn, "SELECT count(*) FROM t WHERE c_txt_val = %s", (Color.RED,)),
        )
        print(
            "  text col WHERE c_txt_val = %s::text                 :",
            q(conn, "SELECT count(*) FROM t WHERE c_txt_val = %s::text", (Color.RED,)),
        )

        print("\n  -- ALTER TYPE ADD VALUE after registration")
        conn.execute("ALTER TYPE color ADD VALUE 'blue'")
        conn.execute("INSERT INTO t(c_nat) VALUES ('blue')")
        print("  load new label 'blue' text  :", q(conn, "SELECT c_nat FROM t"))
        print("  load new label 'blue' binary:", q(conn, "SELECT c_nat FROM t", binary=True))
        conn.execute("DELETE FROM t")
        with conn.transaction():
            conn.execute("ALTER TYPE color ADD VALUE 'cyan'")
            print(
                "  ADD VALUE then use in same tx:",
                q(conn, "INSERT INTO t(c_nat) VALUES ('cyan') RETURNING c_nat::text"),
            )

    print("\n#### ordering: native enum vs text")
    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
        conn.execute(
            "CREATE TABLE o(n sz, t text); INSERT INTO o VALUES ('small','small'),('large','large'),('medium','medium')"
        )
        print("  ORDER BY native:", [r[0] for r in conn.execute("SELECT n FROM o ORDER BY n")])
        print("  ORDER BY text  :", [r[0] for r in conn.execute("SELECT t FROM o ORDER BY t")])
        print(
            "  native > 'medium':",
            [r[0] for r in conn.execute("SELECT n FROM o WHERE n > 'medium'")],
        )
        print(
            "  text   > 'medium':",
            [r[0] for r in conn.execute("SELECT t FROM o WHERE t > 'medium'")],
        )
        print(
            "  max/min native :",
            conn.execute("SELECT min(n)::text, max(n)::text FROM o").fetchone(),
        )
        print("  enum_range     :", conn.execute("SELECT enum_range(NULL::sz)::text").fetchone())
