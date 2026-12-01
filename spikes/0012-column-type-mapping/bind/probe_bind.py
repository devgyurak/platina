"""Probe: Python values bound against columns of another type (psycopg default adapters)."""

import datetime as dt
import enum
import sys
import uuid

import psycopg
from psycopg import pq, sql
from psycopg.adapt import PyFormat, Transformer

BASE = "postgresql://platina:platina@localhost:26432/platina"
DB = f"probe_dpg_{uuid.uuid4().hex[:8]}"


class IE(enum.IntEnum):
    ONE = 1


class SE(enum.StrEnum):
    NAME = "v"


class PE(enum.Enum):
    RED = 1


class PES(enum.Enum):
    V = "v"


KST = dt.timezone(dt.timedelta(hours=9))
D = dt.date(2026, 1, 2)

SETUP = """
CREATE TABLE t(n integer, b bigint, x numeric, f double precision, s text, d date, ts timestamptz);
INSERT INTO t VALUES (1, 1, 1, 1, 'v', '2026-01-02', '2026-01-02 00:00:00+00');
"""


def cases():
    c = []
    # 1. bool
    for col in ("n", "b", "x", "f"):
        c += [
            ("1 bool", f"SELECT {col} FROM t WHERE {col} = %s", (True,)),
            ("1 bool", f"UPDATE t SET {col} = %s RETURNING {col}", (True,)),
            ("1 bool", f"UPDATE t SET {col} = {col} + %s RETURNING {col}", (True,)),
            ("1 bool", f"SELECT {col} FROM t WHERE {col} = ANY(%s)", ([True],)),
        ]
    # 2. enums
    for v, col in (
        (IE.ONE, "n"),
        (SE.NAME, "s"),
        (PE.RED, "n"),
        (PE.RED, "s"),
        (PES.V, "s"),
        (SE.NAME, "n"),
        (IE.ONE, "s"),
    ):
        c += [
            ("2 enum", f"SELECT {col} FROM t WHERE {col} = %s", (v,)),
            ("2 enum", f"UPDATE t SET {col} = %s RETURNING {col}", (v,)),
            ("2 enum", f"SELECT {col} FROM t WHERE {col} = ANY(%s)", ([v],)),
        ]
    c += [("2 enum", "UPDATE t SET n = n + %s RETURNING n", (IE.ONE,))]
    # 3. datetime vs date, date vs timestamptz
    for v in (
        dt.datetime(2026, 1, 2, 15, 30),
        dt.datetime(2026, 1, 2, 0, 0),
        dt.datetime(2026, 1, 2, 15, 30, tzinfo=dt.UTC),
        dt.datetime(2026, 1, 2, 0, 0, tzinfo=dt.UTC),
        dt.datetime(2026, 1, 2, 3, 0, tzinfo=KST),
        dt.datetime(2026, 1, 1, 23, 0, tzinfo=dt.timezone(dt.timedelta(hours=-5))),
    ):
        c += [
            ("3 datetime->date", "SELECT d FROM t WHERE d = %s", (v,)),
            ("3 datetime->date", "UPDATE t SET d = %s RETURNING d", (v,)),
            ("3 datetime->date", "SELECT d FROM t WHERE d = ANY(%s)", ([v],)),
        ]
    c += [
        ("3 date->timestamptz", "SELECT ts FROM t WHERE ts = %s", (D,)),
        ("3 date->timestamptz", "UPDATE t SET ts = %s RETURNING ts", (D,)),
        ("3 date->timestamptz", "SELECT ts FROM t WHERE ts = ANY(%s)", ([D],)),
    ]
    # 4. int vs float8/numeric; float vs numeric
    for v in (1, 2**40, 2**70):
        for col in ("f", "x"):
            c += [
                ("4 int", f"SELECT {col} FROM t WHERE {col} = %s", (v,)),
                ("4 int", f"UPDATE t SET {col} = %s RETURNING {col}", (v,)),
                ("4 int", f"UPDATE t SET {col} = {col} + %s RETURNING {col}", (v,)),
                ("4 int", f"SELECT {col} FROM t WHERE {col} = ANY(%s)", ([v],)),
            ]
    for v in (1.0, 0.1, 1 / 3, 1e300):
        c += [
            ("4 float->numeric", "SELECT x FROM t WHERE x = %s", (v,)),
            ("4 float->numeric", "UPDATE t SET x = %s RETURNING x", (v,)),
            (
                "4 float->numeric",
                "UPDATE t SET x = x + %s RETURNING x, pg_typeof(x + %s)::text",
                (v, v),
            ),
            ("4 float->numeric", "SELECT x FROM t WHERE x = ANY(%s)", ([v],)),
        ]
    return c


def dumper_info(conn, params):
    tx = Transformer(conn)
    out = []
    for p in params:
        d = tx.get_dumper(p, PyFormat.AUTO)
        d = d.upgrade(p, PyFormat.AUTO)
        out.append(
            f"{type(d).__name__}(oid={d.oid},{'bin' if d.format == pq.Format.BINARY else 'txt'})"
        )
    return "; ".join(out)


def server_param_types(conn, query, params):
    """What the server resolves each $n to, given the oids psycopg sends (PQprepare + PQdescribePrepared)."""
    from psycopg._queries import PostgresQuery

    pq_ = PostgresQuery(Transformer(conn))
    pq_.convert(query, params)
    pq_.dump(params)
    sent = list(
        zip(
            pq_.types,
            ["bin" if f == pq.Format.BINARY else "txt" for f in pq_.formats],
            [bytes(x) if x is not None else None for x in pq_.params],
            strict=False,
        )
    )
    pgc = conn.pgconn
    name = b"probe_describe"
    r = pgc.prepare(name, pq_.query, list(pq_.types))
    if r.status != pq.ExecStatus.COMMAND_OK:
        return sent, f"prepare error {r.error_field(pq.DiagnosticField.SQLSTATE).decode()}"
    d = pgc.describe_prepared(name)
    got = [d.param_type(i) for i in range(d.nparams)]
    pgc.exec_(b"DEALLOCATE probe_describe")
    return sent, got


def run(conn, cur_cls, query, params):
    with conn.transaction(force_rollback=True):
        with conn.cursor() as c0:
            c0.execute(SETUP.replace("CREATE TABLE t", "CREATE TEMP TABLE t"))
        cur = cur_cls(conn)
        try:
            cur.execute(query, params)
            rows = cur.fetchall()
            return f"OK {rows}"
        except psycopg.Error as e:
            return f"ERR {e.sqlstate} {e.diag.message_primary}" + (
                f" | HINT {e.diag.message_hint}" if e.diag.message_hint else ""
            )


def main():
    with psycopg.connect(BASE, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB)))
    try:
        dsn = BASE.rsplit("/", 1)[0] + "/" + DB
        with psycopg.connect(dsn) as conn, psycopg.connect(dsn, autocommit=True) as desc:
            desc.execute(SETUP)
            print(
                "psycopg",
                psycopg.__version__,
                "impl",
                pq.__impl__,
                "libpq",
                pq.version(),
                "python",
                sys.version.split()[0],
            )
            print(
                "server",
                conn.info.server_version,
                conn.execute("SHOW TimeZone").fetchone()[0],
                "DateStyle",
                conn.execute("SHOW DateStyle").fetchone()[0],
            )
            conn.commit()
            for group, q, params in cases():
                try:
                    dinfo = dumper_info(conn, params)
                except Exception as e:
                    dinfo = f"NO DUMPER: {type(e).__name__}: {e}"
                try:
                    sent, got = server_param_types(desc, q, params)
                except Exception as e:
                    sent, got = None, f"{type(e).__name__}: {e}"
                srv = run(conn, psycopg.Cursor, q, params)
                cli = run(conn, psycopg.ClientCursor, q, params)
                try:
                    mog = psycopg.ClientCursor(conn).mogrify(q, params)
                except Exception as e:
                    mog = f"{type(e).__name__}: {e}"
                print(f"\n[{group}] {q}  params={params!r}")
                print(f"  dumper : {dinfo}")
                print(f"  sent oids={sent} server resolved={got}")
                print(f"  server-side: {srv}")
                print(f"  client-side: {cli}")
                print(f"  mogrify    : {mog}")
    finally:
        with psycopg.connect(BASE, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(DB)))


main()
