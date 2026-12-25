"""Where the client's time of a `transfer` goes: CPU time by package (throwaway)."""

import cProfile
import pstats
import time
from collections import Counter

from bench import SERVER, transferring

import platina
from platina import App, Pool
from tests.support.database import fresh_database
from tests.support.market import fill_market

OURS = f"{next(iter(platina.__path__))}/"

with fresh_database(SERVER) as dsn:
    fill_market(dsn)
    app = App(dsn=dsn, modules=["tests.market"], pool=Pool(max_size=1))
    app.seal()
    for n in range(20):
        app.run_sync(transferring(n))
    profile = cProfile.Profile(time.thread_time)
    profile.enable()
    for n in range(300):
        app.run_sync(transferring(n))
    profile.disable()
    app.close()
stats = pstats.Stats(profile)
where = Counter()
for (file, _line, name), (_, _, own, _, _) in stats.stats.items():
    if file.startswith(OURS):
        parts = file.removeprefix(OURS).split("/")
        where["platina." + ".".join(parts[:2] if len(parts) > 1 else parts)] += own
    elif "psycopg" in file or "psycopg" in name:
        where["psycopg"] += own
    else:
        where["Python and its library"] += own
total = sum(where.values())
for name, own in where.most_common(12):
    print(f"{name:32} {own / total:6.1%}")
stats.sort_stats("cumulative").print_stats(38)
