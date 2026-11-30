"""Topic 2 follow-up: aware value into timestamp as literal vs typed parameter; ClientCursor rendering; now() in a tx."""

import datetime as dt
import time

import psycopg
from h import scratch_db

KST = dt.timezone(dt.timedelta(hours=9))
with scratch_db("p2b") as dsn, psycopg.connect(dsn, autocommit=True) as conn:
    conn.execute("SET TimeZone = 'UTC'; CREATE TABLE t(ts timestamp, tz timestamptz)")
    v = dt.datetime(2026, 1, 2, 15, 30, tzinfo=KST)
    print(
        "literal '2026-01-02 15:30+09' into timestamp:",
        conn.execute(
            "INSERT INTO t(ts) VALUES ('2026-01-02 15:30+09') RETURNING ts::text"
        ).fetchone(),
    )
    print(
        "typed param (server-side) into timestamp    :",
        conn.execute("INSERT INTO t(ts) VALUES (%s) RETURNING ts::text", (v,)).fetchone(),
    )
    cc = psycopg.ClientCursor(conn)
    print(
        "ClientCursor mogrify                         :",
        cc.mogrify("INSERT INTO t(ts) VALUES (%s)", (v,)),
    )
    cc.execute("INSERT INTO t(ts) VALUES (%s) RETURNING ts::text", (v,))
    print("ClientCursor into timestamp                  :", cc.fetchone())
    print(
        "ClientCursor mogrify naive                   :",
        cc.mogrify("%s", (dt.datetime(2026, 1, 2, 15, 30),)),
    )
    with conn.transaction():
        a = conn.execute("SELECT now(), clock_timestamp(), statement_timestamp()").fetchone()
        time.sleep(0.05)
        b = conn.execute("SELECT now(), clock_timestamp(), statement_timestamp()").fetchone()
    print(
        "now() stable within tx:",
        a[0] == b[0],
        "| clock_timestamp advances:",
        b[1] > a[1],
        "| statement_timestamp advances:",
        b[2] > a[2],
    )
