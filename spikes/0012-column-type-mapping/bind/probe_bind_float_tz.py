"""Follow-ups: float vs numeric equality, int8 vs float8 precision, TimeZone dependence, prepare=True, plans."""

import datetime as dt
import uuid

import psycopg
from psycopg import sql
from psycopg.adapt import PyFormat, Transformer

BASE = "postgresql://platina:platina@localhost:26432/platina"
DB = f"probe_dpg2_{uuid.uuid4().hex[:8]}"
KST = dt.timezone(dt.timedelta(hours=9))


def run(conn, cur_cls, setup, q, params, prepare=None):
    with conn.transaction(force_rollback=True):
        conn.execute(setup)
        cur = cur_cls(conn)
        try:
            if prepare is None:
                cur.execute(q, params)
            else:
                cur.execute(q, params, prepare=prepare)
            return f"OK {cur.fetchall()}"
        except psycopg.Error as e:
            return f"ERR {e.sqlstate} {e.diag.message_primary}"


def both(conn, label, setup, q, params):
    print(f"\n[{label}] setup={setup!r}\n  {q} params={params!r}")
    print("  server-side:", run(conn, psycopg.Cursor, setup, q, params))
    print("  server prepare=True:", run(conn, psycopg.Cursor, setup, q, params, prepare=True))
    print("  client-side:", run(conn, psycopg.ClientCursor, setup, q, params))


def main():
    with psycopg.connect(BASE, autocommit=True) as a:
        a.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB)))
    try:
        dsn = BASE.rsplit("/", 1)[0] + "/" + DB
        with psycopg.connect(dsn) as conn:
            tx = Transformer(conn)
            for v in (
                dt.datetime(2026, 1, 2, 15, 30),
                dt.datetime(2026, 1, 2, 15, 30, tzinfo=dt.UTC),
                dt.date(2026, 1, 2),
            ):
                d = tx.get_dumper(v, PyFormat.AUTO)
                print("dumper for", repr(v), "->", type(d).__name__, d.oid)
            conn.commit()
            T = "CREATE TEMP TABLE t(n integer, b bigint, x numeric, f double precision, s text, d date, ts timestamptz);"
            # A. float vs numeric equality
            both(
                conn,
                "A float=numeric",
                T + "INSERT INTO t(x) VALUES ('0.1')",
                "SELECT x FROM t WHERE x = %s",
                (0.1,),
            )
            both(
                conn,
                "A float=numeric",
                T + "INSERT INTO t(x) VALUES ('0.10000000000000001')",
                "SELECT x FROM t WHERE x = %s",
                (0.1,),
            )
            both(
                conn,
                "A float=numeric",
                T + "INSERT INTO t(x) VALUES (1.0/3)",
                "SELECT x FROM t WHERE x = %s",
                (1 / 3,),
            )
            # B. int8 vs float8 precision
            both(
                conn,
                "B int=float8",
                T + "INSERT INTO t(f) VALUES (9007199254740992)",
                "SELECT f FROM t WHERE f = %s",
                (2**53 + 1,),
            )
            both(
                conn,
                "B int=numeric",
                T + "INSERT INTO t(x) VALUES (9007199254740992)",
                "SELECT x FROM t WHERE x = %s",
                (2**53 + 1,),
            )
            both(
                conn,
                "B int SET float8",
                T + "INSERT INTO t(f) VALUES (0)",
                "UPDATE t SET f = %s RETURNING f::numeric",
                (2**53 + 1,),
            )
            # C. TimeZone dependence
            for tz in ("UTC", "Asia/Seoul", "America/New_York"):
                both(
                    conn,
                    f"C TimeZone={tz}",
                    T + f"SET LOCAL TimeZone = '{tz}'; INSERT INTO t(d) VALUES ('2026-01-01')",
                    "UPDATE t SET d = %s RETURNING d",
                    (dt.datetime(2026, 1, 2, 3, 0, tzinfo=KST),),
                )
                both(
                    conn,
                    f"C TimeZone={tz}",
                    T + f"SET LOCAL TimeZone = '{tz}'; INSERT INTO t(ts) VALUES ('2026-01-01')",
                    "UPDATE t SET ts = %s RETURNING ts::text",
                    (dt.date(2026, 1, 2),),
                )
                both(
                    conn,
                    f"C TimeZone={tz}",
                    T + f"SET LOCAL TimeZone = '{tz}'; INSERT INTO t(d) VALUES ('2026-01-02')",
                    "SELECT d FROM t WHERE d = %s",
                    (dt.datetime(2026, 1, 2, 9, 0, tzinfo=KST),),
                )
            # D. integer overflow (assignment) for completeness
            both(
                conn,
                "D int8 SET integer",
                T + "INSERT INTO t(n) VALUES (1)",
                "UPDATE t SET n = %s RETURNING n",
                (2**40,),
            )
            both(
                conn,
                "D int8 = integer",
                T + "INSERT INTO t(n) VALUES (1)",
                "SELECT n FROM t WHERE n = %s",
                (2**40,),
            )
            # E. plans: which operator / casts, index usability
            P = (
                "CREATE TEMP TABLE t(n integer, x numeric, f double precision, d date, ts timestamptz);"
                "CREATE INDEX ON t(n); CREATE INDEX ON t(x); CREATE INDEX ON t(f); CREATE INDEX ON t(d); CREATE INDEX ON t(ts);"
                "SET LOCAL enable_seqscan = off;"
            )
            for q, p in (
                ("EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE n = %s", (1,)),
                ("EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE n = ANY(%s)", ([1],)),
                ("EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE x = %s", (1,)),
                ("EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE x = %s", (0.1,)),
                ("EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE x = ANY(%s)", ([0.1],)),
                ("EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE f = %s", (1,)),
                ("EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE f = %s", (2**70,)),
                (
                    "EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE d = %s",
                    (dt.datetime(2026, 1, 2),),
                ),
                (
                    "EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE d = %s",
                    (dt.datetime(2026, 1, 2, tzinfo=dt.UTC),),
                ),
                (
                    "EXPLAIN (VERBOSE, COSTS OFF) SELECT * FROM t WHERE ts = %s",
                    (dt.date(2026, 1, 2),),
                ),
                (
                    "EXPLAIN (VERBOSE, COSTS OFF) UPDATE t SET d = %s, x = %s, f = %s",
                    (dt.datetime(2026, 1, 2, tzinfo=dt.UTC), 0.1, 2**70),
                ),
            ):
                for cls in (psycopg.Cursor, psycopg.ClientCursor):
                    with conn.transaction(force_rollback=True):
                        conn.execute(P)
                        cur = cls(conn)
                        cur.execute(q, p)
                        plan = " / ".join(r[0].strip() for r in cur.fetchall())
                    print(f"\n[E {cls.__name__}] {q[29:]} {p!r}\n  {plan}")
    finally:
        with psycopg.connect(BASE, autocommit=True) as a:
            a.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(DB)))


main()
