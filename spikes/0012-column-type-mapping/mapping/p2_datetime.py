"""Topic 2: datetime into timestamp / timestamptz under session TimeZone UTC and Asia/Seoul."""

import datetime as dt
import logging
from zoneinfo import ZoneInfo

import psycopg
from h import fmt_rows, q, roundtrip, scratch_db, sent

logging.basicConfig(level=logging.WARNING)
KST = dt.timezone(dt.timedelta(hours=9), "KST")
NY = ZoneInfo("America/New_York")
NAIVE = dt.datetime(2026, 1, 2, 15, 30, 0, 123456)
VALUES = [
    NAIVE,
    NAIVE.replace(tzinfo=dt.UTC),
    NAIVE.replace(tzinfo=KST),
    NAIVE.replace(tzinfo=ZoneInfo("Asia/Seoul")),
    NAIVE.replace(tzinfo=NY),
]

with scratch_db("p2") as dsn, psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
    print("default TimeZone of server:", conn.execute("SHOW TimeZone").fetchone()[0])
    for tzname in ("UTC", "Asia/Seoul"):
        conn.execute(f"SET TimeZone = '{tzname}'")
        print(f"\n######## session TimeZone = {tzname}")
        for col in ("timestamp", "timestamptz"):
            for v in VALUES:
                roundtrip(conn, col, v)

        print("\n-- comparisons (row: ts='2026-01-02 15:30:00', tz='2026-01-02 15:30:00+00')")
        conn.execute("DROP TABLE IF EXISTS c")
        conn.execute("CREATE TEMP TABLE c(ts timestamp, tz timestamptz)")
        conn.execute("INSERT INTO c VALUES ('2026-01-02 15:30:00', '2026-01-02 15:30:00+00')")
        n = dt.datetime(2026, 1, 2, 15, 30)
        for label, where, p in [
            ("tz = naive 15:30", "tz = %s", n),
            ("tz = aware 15:30Z", "tz = %s", n.replace(tzinfo=dt.UTC)),
            ("tz = aware 00:30+09 next day", "tz = %s", dt.datetime(2026, 1, 3, 0, 30, tzinfo=KST)),
            ("ts = naive 15:30", "ts = %s", n),
            ("ts = aware 15:30Z", "ts = %s", n.replace(tzinfo=dt.UTC)),
            ("ts = aware 00:30+09 next day", "ts = %s", dt.datetime(2026, 1, 3, 0, 30, tzinfo=KST)),
            ("tz > naive 15:29", "tz > %s", dt.datetime(2026, 1, 2, 15, 29)),
            ("ts > aware 15:29Z", "ts > %s", dt.datetime(2026, 1, 2, 15, 29, tzinfo=dt.UTC)),
        ]:
            print(
                f"  {label:<32} sent={sent(conn, p):<40} matches={q(conn, f'SELECT count(*) FROM c WHERE {where}', (p,))[0][0]}"
            )

        print("\n-- now() defaults")
        conn.execute("DROP TABLE IF EXISTS d")
        conn.execute("""CREATE TEMP TABLE d(ts_now timestamp DEFAULT now(), tz_now timestamptz DEFAULT now(),
                         ts_local timestamp DEFAULT localtimestamp, ts_utc timestamp DEFAULT (now() AT TIME ZONE 'UTC'),
                         ts0 timestamp(0) DEFAULT now(), x int)""")
        py_utc = dt.datetime.now(dt.UTC)
        rows = q(
            conn,
            "INSERT INTO d(x) VALUES (1) RETURNING ts_now, tz_now, ts_local, ts_utc, ts0, ts_now::text, tz_now::text",
        )
        print("  python utc now     :", py_utc)
        for name, v in zip(
            ["ts_now", "tz_now", "ts_local", "ts_utc", "ts0", "ts_now::text", "tz_now::text"],
            rows[0],
            strict=False,
        ):
            print(f"  {name:<18} : {v!r}")

    conn.execute("SET TimeZone = 'UTC'")
    print("\n######## microsecond precision (TimeZone UTC)")
    for col in ("timestamp", "timestamp(0)", "timestamp(3)", "timestamptz(3)", "timestamptz"):
        for v in (
            dt.datetime(2026, 1, 2, 3, 4, 5, 123456),
            dt.datetime(2026, 1, 2, 3, 4, 5, 500000),
            dt.datetime(2026, 12, 31, 23, 59, 59, 999999),
            dt.datetime(2026, 1, 2, 3, 4, 5, 1234, tzinfo=dt.UTC),
        ):
            roundtrip(conn, col, v)

    print("\n######## extremes and loads that fail")
    for tzname in ("UTC", "Asia/Seoul", "America/New_York"):
        conn.execute(f"SET TimeZone = '{tzname}'")
        for lit, typ in (
            ("0001-01-01 00:30:00+00", "timestamptz"),
            ("9999-12-31 23:30:00+00", "timestamptz"),
            ("infinity", "timestamptz"),
            ("-infinity", "timestamp"),
            ("10000-01-01", "timestamp"),
        ):
            print(
                f"  TZ={tzname:<17} load '{lit}'::{typ}: text={q(conn, f"SELECT '{lit}'::{typ}")} binary={q(conn, f"SELECT '{lit}'::{typ}", binary=True)}"
            )
    conn.execute("SET TimeZone = 'Asia/Seoul'")
    roundtrip(conn, "timestamptz", dt.datetime.max.replace(tzinfo=dt.UTC), "max")
    roundtrip(conn, "timestamptz", dt.datetime.min.replace(tzinfo=dt.UTC), "min")
    roundtrip(conn, "timestamp", dt.datetime.max, "max")

    print("\n######## DST: naive into timestamptz under America/New_York")
    conn.execute("SET TimeZone = 'America/New_York'")
    roundtrip(conn, "timestamptz", dt.datetime(2026, 11, 1, 1, 30), "ambig")
    roundtrip(conn, "timestamptz", dt.datetime(2026, 3, 8, 2, 30), "gap")
    roundtrip(conn, "timestamptz", dt.datetime(2026, 11, 1, 1, 30, fold=1, tzinfo=NY), "fold1")

    print("\n######## TimeZone names Python's zoneinfo does not know")
    for tzname in ("UTC+3", "+09:00", "KST-9", "Etc/GMT-9"):
        r = q(conn, f"SET TimeZone = '{tzname}'")
        print(
            f"  SET TimeZone '{tzname}': {r} param_status={conn.pgconn.parameter_status(b'TimeZone')}"
        )
        print(
            "    load tz text  :",
            fmt_rows(
                q(
                    conn,
                    "SELECT '2026-01-02 15:30:00+00'::timestamptz, '2026-01-02 15:30:00+00'::timestamptz::text",
                )
            ),
        )
        print(
            "    load tz binary:",
            fmt_rows(q(conn, "SELECT '2026-01-02 15:30:00+00'::timestamptz", binary=True)),
        )
        print(
            "    naive param -> tz text:",
            fmt_rows(q(conn, "SELECT %s::timestamptz::text", (dt.datetime(2026, 1, 2, 15, 30),))),
        )

    print("\n######## loader picks up SET TimeZone within one cursor?")
    conn.execute("SET TimeZone = 'UTC'")
    cur = conn.cursor()
    cur.execute("SELECT '2026-01-02 15:30:00+00'::timestamptz")
    print("  UTC  :", cur.fetchone())
    cur.execute("SET TimeZone = 'Asia/Seoul'")
    cur.execute("SELECT '2026-01-02 15:30:00+00'::timestamptz")
    print("  Seoul same cursor:", cur.fetchone())
    print(
        "  Seoul new cursor :",
        conn.execute("SELECT '2026-01-02 15:30:00+00'::timestamptz").fetchone(),
    )
    with conn.transaction():
        conn.execute("SET LOCAL TimeZone = 'America/New_York'")
        print(
            "  SET LOCAL NY in tx:",
            conn.execute("SELECT '2026-01-02 15:30:00+00'::timestamptz").fetchone(),
        )
    print(
        "  after tx         :",
        conn.execute("SELECT '2026-01-02 15:30:00+00'::timestamptz").fetchone(),
    )
