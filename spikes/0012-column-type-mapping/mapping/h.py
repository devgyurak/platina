"""Shared probe helpers: throwaway database, dumper/oid introspection, round trips."""

import contextlib
import uuid

import psycopg
from psycopg import sql
from psycopg.adapt import PyFormat, Transformer

BASE = "postgresql://platina:platina@localhost:26432/platina"


@contextlib.contextmanager
def scratch_db(prefix):
    name = f"probe_epg_{prefix}_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(BASE, autocommit=True) as a:
        a.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield BASE.rsplit("/", 1)[0] + "/" + name
    finally:
        with psycopg.connect(BASE, autocommit=True) as a:
            a.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def sent(ctx, value):
    """What the default cursor sends for value: dumper class, oid name, format."""
    if value is None:
        return "NULL"
    tx = Transformer(ctx)
    d = tx.get_dumper(value, PyFormat.AUTO)  # Transformer.get_dumper already applies upgrade()
    try:
        tx.dump_sequence([value], [PyFormat.AUTO])
    except psycopg.Error as e:
        return f"{type(d).__name__} raises {type(e).__name__}: {e}"
    oid = tx.types[0]
    info = ctx.adapters.types.get(oid)
    fmt = "b" if tx.formats[0] == 1 else "t"
    return f"{type(d).__name__}->{info.name if info else oid}({oid}),{fmt}"


def err(e):
    return f"ERR {e.sqlstate} {type(e).__name__}: {e.diag.message_primary or e}"


def q(conn, query, params=(), binary=False):
    """Run in a savepoint, return rows or error string (never raises for DB errors)."""
    try:
        with conn.transaction():
            cur = conn.cursor(binary=binary)
            cur.execute(query, params)
            return cur.fetchall() if cur.description else cur.rowcount
    except psycopg.Error as e:
        return err(e)


def fmt_rows(rows):
    if isinstance(rows, str):
        return rows
    return "; ".join(", ".join(f"{type(v).__name__}:{v!r}" for v in r) for r in rows)


def roundtrip(conn, coltype, value, label=""):
    """CREATE TEMP TABLE t(c coltype); INSERT value; SELECT c in text and binary results."""
    conn.execute("DROP TABLE IF EXISTS rt")
    conn.execute(f"CREATE TEMP TABLE rt(c {coltype})")
    ins = q(conn, "INSERT INTO rt(c) VALUES (%s) RETURNING c::text", (value,))
    if isinstance(ins, str):
        line = f"{label:<5} {value!r:<45} -> {coltype:<18} sent={sent(conn, value):<46} {ins}"
    else:
        stored = ins[0][0]
        lt = fmt_rows(q(conn, "SELECT c FROM rt"))
        lb = fmt_rows(q(conn, "SELECT c FROM rt", binary=True))
        line = (
            f"{label:<5} {value!r:<45} -> {coltype:<18} sent={sent(conn, value):<46} "
            f"stored={stored!r} loaded[text]={lt} loaded[binary]={lb}"
        )
    print(line)
