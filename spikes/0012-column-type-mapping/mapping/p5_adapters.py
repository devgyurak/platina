"""Topic 5: per-connection / per-pool adapters (AdaptersMap copies), loaders by oid for late enums."""

import enum

import psycopg
from h import fmt_rows, q, scratch_db, sent
from psycopg import postgres
from psycopg.adapt import AdaptersMap, Dumper, Loader, PyFormat
from psycopg.types.enum import EnumInfo, register_enum
from psycopg_pool import ConnectionPool


class Color(enum.Enum):
    RED = "red"
    GREEN = "green"


class Mood(enum.StrEnum):
    HAPPY = "happy"
    SAD = "sad"


class ValueDumperUnknown(Dumper):
    oid = 0  # unknown: server infers from context

    def dump(self, obj):
        return str(obj.value).encode()


class ValueDumperText(Dumper):
    oid = postgres.types["text"].oid

    def dump(self, obj):
        return str(obj.value).encode()


class UpperLoader(Loader):
    def load(self, data):
        return bytes(data).decode().upper()


def dname(ctx, v):
    return psycopg.adapt.Transformer(ctx).get_dumper(v, PyFormat.AUTO).__class__.__name__


with scratch_db("p5") as dsn:
    with psycopg.connect(dsn, autocommit=True) as c0:
        c0.execute(
            "CREATE TYPE color AS ENUM ('red','green'); CREATE TABLE t(ct text CHECK (ct IN ('red','green')), cn color, m text)"
        )

    print("#### a. AdaptersMap copy isolates registrations")
    pool_map = AdaptersMap(psycopg.adapters)
    pool_map.register_dumper(Color, ValueDumperUnknown)
    print("  global   dumper for Color:", dname(psycopg.adapters, Color.RED))
    print("  pool_map dumper for Color:", dname(pool_map, Color.RED))
    with (
        psycopg.connect(dsn, autocommit=True, context=pool_map) as ca,
        psycopg.connect(dsn, autocommit=True) as cb,
    ):
        print(
            "  conn(context=pool_map)  :",
            dname(ca, Color.RED),
            "| conn.adapters is pool_map?",
            ca.adapters is pool_map,
        )
        print("  conn() plain            :", dname(cb, Color.RED))
        for col in ("ct", "cn"):
            print(
                f"    pool conn insert Color.RED -> {col}:",
                fmt_rows(
                    q(ca, f"INSERT INTO t({col}) VALUES (%s) RETURNING {col}::text", (Color.RED,))
                ),
            )
            print(
                f"    plain conn insert Color.RED -> {col}:",
                fmt_rows(
                    q(cb, f"INSERT INTO t({col}) VALUES (%s) RETURNING {col}::text", (Color.RED,))
                ),
            )
        ca.adapters.register_dumper(Color, ValueDumperText)
        print(
            "  after conn.adapters.register(ValueDumperText): conn",
            dname(ca, Color.RED),
            "| pool_map",
            dname(pool_map, Color.RED),
            "| global",
            dname(psycopg.adapters, Color.RED),
        )
        for col in ("ct", "cn"):
            print(
                f"    text-oid dumper Color.RED -> {col}:",
                fmt_rows(
                    q(ca, f"INSERT INTO t({col}) VALUES (%s) RETURNING {col}::text", (Color.RED,))
                ),
            )

        print("\n#### b. copy-on-write timing: register on the template AFTER a copy exists")
        pool_map.register_loader("text", UpperLoader)
        print(
            "  existing conn (copied before) loads text:",
            ca.execute("SELECT 'abc'::text").fetchone(),
        )
        with psycopg.connect(dsn, autocommit=True, context=pool_map) as cc:
            print(
                "  new conn (copied after)       loads text:",
                cc.execute("SELECT 'abc'::text").fetchone(),
            )
        print(
            "  plain conn                    loads text:",
            cb.execute("SELECT 'abc'::text").fetchone(),
        )
        psycopg.adapters.register_loader(
            "varchar", UpperLoader
        )  # global change after pool_map copy
        with (
            psycopg.connect(dsn, autocommit=True, context=pool_map) as cc,
            psycopg.connect(dsn, autocommit=True) as cd,
        ):
            print(
                "  global varchar loader changed after pool_map copy: pool conn",
                cc.execute("SELECT 'abc'::varchar").fetchone(),
                "| new plain conn",
                cd.execute("SELECT 'abc'::varchar").fetchone(),
            )
        psycopg.adapters.register_loader("varchar", psycopg.types.string.TextLoader)
        pool_map.register_loader("text", psycopg.types.string.TextLoader)

    print("\n#### c. psycopg_pool: ConnectionPool(kwargs={'context': pool_map})")
    with (
        ConnectionPool(
            dsn, kwargs={"context": pool_map, "autocommit": True}, min_size=2, open=True
        ) as pool,
        pool.connection() as pc,
    ):
        print(
            "  pooled conn dumper:",
            dname(pc, Color.RED),
            "| adapters is pool_map?",
            pc.adapters is pool_map,
        )

    print("\n#### d. native enum created AFTER pool_map and AFTER a connection opened")
    with psycopg.connect(dsn, autocommit=True, context=pool_map) as old:
        old.execute("SELECT 1")
        with psycopg.connect(dsn, autocommit=True) as ddl:
            ddl.execute(
                "CREATE TYPE mood AS ENUM ('happy','sad'); CREATE TABLE mt(m mood); INSERT INTO mt VALUES ('happy')"
            )
        print("  EnumInfo.fetch(missing type):", EnumInfo.fetch(old, "no_such_type"))
        try:
            pool_map.register_loader("mood", UpperLoader)
        except Exception as e:
            print(
                "  pool_map.register_loader('mood' by name, unknown to TypesRegistry):",
                type(e).__name__,
                e,
            )
        info = EnumInfo.fetch(old, "mood")
        print("  mood oid:", info.oid, "array oid:", info.array_oid)
        register_enum(
            info, pool_map, Mood
        )  # names HAPPY/SAD vs labels happy/sad -> default mapping
        print(
            "  old conn (copied before register) loads mood:",
            fmt_rows(q(old, "SELECT m FROM mt")),
            "| binary:",
            fmt_rows(q(old, "SELECT m FROM mt", binary=True)),
        )
        with psycopg.connect(dsn, autocommit=True, context=pool_map) as new:
            print(
                "  new conn, register_enum default mapping:", fmt_rows(q(new, "SELECT m FROM mt"))
            )
        register_enum(info, pool_map, Mood, mapping={m: m.value for m in Mood})
        with psycopg.connect(dsn, autocommit=True, context=pool_map) as new:
            print(
                "  new conn, register_enum value mapping  :",
                fmt_rows(q(new, "SELECT m FROM mt")),
                "| binary:",
                fmt_rows(q(new, "SELECT m FROM mt", binary=True)),
                "| dump Mood.SAD:",
                sent(new, Mood.SAD),
                fmt_rows(q(new, "INSERT INTO mt VALUES (%s) RETURNING m", (Mood.SAD,))),
            )
        old.adapters.register_loader(info.oid, UpperLoader)
        print(
            "  old conn after old.adapters.register_loader(oid):",
            fmt_rows(q(old, "SELECT m FROM mt LIMIT 1")),
        )
        print(
            "  Mood.SAD on pool_map-registered dumper into text col m:",
            q(
                psycopg.connect(dsn, autocommit=True, context=pool_map),
                "INSERT INTO t(m) VALUES (%s) RETURNING m",
                (Mood.SAD,),
            ),
        )

        print("\n#### e. DROP + CREATE the type again (new oid) behind a registered map")
        with psycopg.connect(dsn, autocommit=True) as ddl:
            ddl.execute(
                "DROP TABLE mt; DROP TYPE mood; CREATE TYPE mood AS ENUM ('happy','sad'); CREATE TABLE mt(m mood); INSERT INTO mt VALUES ('happy')"
            )
            print("  new mood oid:", EnumInfo.fetch(ddl, "mood").oid)
        with psycopg.connect(dsn, autocommit=True, context=pool_map) as new:
            print("  load with stale registration, text  :", fmt_rows(q(new, "SELECT m FROM mt")))
            print(
                "  load with stale registration, binary:",
                fmt_rows(q(new, "SELECT m FROM mt", binary=True)),
            )
            print(
                "  dump Mood.SAD with stale oid        :",
                sent(new, Mood.SAD),
                q(new, "INSERT INTO mt VALUES (%s) RETURNING m::text", (Mood.SAD,)),
            )

    print("\n#### f. prepared statement vs ALTER COLUMN TYPE on a live connection")
    with (
        psycopg.connect(dsn, autocommit=True) as live,
        psycopg.connect(dsn, autocommit=True) as ddl,
    ):
        ddl.execute("CREATE TABLE pv(x integer); INSERT INTO pv VALUES (1)")
        print("  prepared SELECT x:", live.execute("SELECT x FROM pv", prepare=True).fetchall())
        ddl.execute("ALTER TABLE pv ALTER COLUMN x TYPE bigint")
        for i in range(3):
            try:
                print(
                    f"  after ALTER, attempt {i + 1}:",
                    live.execute("SELECT x FROM pv", prepare=True).fetchall(),
                )
            except psycopg.Error as e:
                print(
                    f"  after ALTER, attempt {i + 1}: ERR {e.sqlstate} {type(e).__name__}: {e.diag.message_primary}"
                )
        ddl.execute("ALTER TABLE pv ALTER COLUMN x TYPE text")
        for i in range(2):
            try:
                print(
                    f"  after ALTER to text, attempt {i + 1}:",
                    live.execute("SELECT x FROM pv", prepare=True).fetchall(),
                )
            except psycopg.Error as e:
                print(
                    f"  after ALTER to text, attempt {i + 1}: ERR {e.sqlstate} {type(e).__name__}: {e.diag.message_primary}"
                )

    print(
        "\n#### g. same, but the live connection is in transaction mode (ROLLBACK after the error)"
    )
    with psycopg.connect(dsn) as live, psycopg.connect(dsn, autocommit=True) as ddl:
        ddl.execute("CREATE TABLE pw(x integer); INSERT INTO pw VALUES (1)")
        print("  prepared SELECT x:", live.execute("SELECT x FROM pw", prepare=True).fetchall())
        live.commit()
        ddl.execute("ALTER TABLE pw ALTER COLUMN x TYPE bigint")
        for i in range(3):
            try:
                print(
                    f"  attempt {i + 1}:", live.execute("SELECT x FROM pw", prepare=True).fetchall()
                )
                live.commit()
            except psycopg.Error as e:
                print(
                    f"  attempt {i + 1}: ERR {e.sqlstate} {type(e).__name__}: {e.diag.message_primary}"
                )
                live.rollback()
    print(
        "\n#### h. default prepare_threshold=5: auto-prepared statement after DDL elsewhere (autocommit)"
    )
    with (
        psycopg.connect(dsn, autocommit=True) as live,
        psycopg.connect(dsn, autocommit=True) as ddl,
    ):
        ddl.execute("CREATE TABLE px(x integer); INSERT INTO px VALUES (1)")
        for _ in range(6):
            live.execute("SELECT x FROM px WHERE x = %s", (1,)).fetchall()
        ddl.execute("ALTER TABLE px ALTER COLUMN x TYPE bigint")
        for i in range(3):
            try:
                print(
                    f"  attempt {i + 1}:",
                    live.execute("SELECT x FROM px WHERE x = %s", (1,)).fetchall(),
                )
            except psycopg.Error as e:
                print(
                    f"  attempt {i + 1}: ERR {e.sqlstate} {type(e).__name__}: {e.diag.message_primary}"
                )
