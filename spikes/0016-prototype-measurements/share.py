"""The use case's part of a command, timed inside ``run_sync`` (throwaway; from the reproduction).

``body`` is the user's function; ``call`` is the whole call of it, with the scope of its move marks and
the check of the invariants (from the review)."""

import functools
import time

from bench import CASES, SERVER

import platina.core.model.usecases as calling
import tests.market.usecases as market_uc
import tests.venue.usecases as venue_uc
from platina import App, Pool
from tests.support.database import fresh_database

RUNS = 1000


def at(values, share):
    return sorted(values)[int(len(values) * share)]


def timing(function, spent):
    @functools.wraps(function)
    def timed(*args, **kwargs):
        began = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            spent.append((time.perf_counter() - began) * 1e6)

    return timed


for name, usecase in (("transfer", market_uc.transfer), ("checkout", venue_uc.checkout)):
    module, fill, bound = CASES[name]
    real, real_call, body, call = usecase.__platina_function__, calling.call_step, [], []
    with fresh_database(SERVER) as dsn:
        fill(dsn)
        for on in (False, True, False, True):
            chosen = timing(real, body) if on else real
            object.__setattr__(usecase, "__platina_function__", chosen)
            calling.call_step = timing(real_call, call) if on else real_call
            wall = []
            with App(dsn=dsn, modules=[module], pool=Pool(max_size=1)) as app:
                app.seal()
                for number in range(50):
                    app.run_sync(bound(number))
                body.clear()
                call.clear()
                cpu = time.process_time()
                for number in range(RUNS):
                    began = time.perf_counter()
                    app.run_sync(bound(number))
                    wall.append((time.perf_counter() - began) * 1e6)
                cpu = (time.process_time() - cpu) * 1e6 / RUNS
            print(
                name,
                "wall p10 / p50",
                round(at(wall, 0.1)),
                round(at(wall, 0.5)),
                "cpu",
                round(cpu),
            )
            for what, spent in (("body", body), ("call", call)) if on else ():
                share = [100 * at(spent, one) / at(wall, one) for one in (0.1, 0.5)]
                print(
                    f"  {what} p50",
                    round(at(spent, 0.5)),
                    "share p10 / p50",
                    *map("{:.1f}%".format, share),
                )
    object.__setattr__(usecase, "__platina_function__", real)
    calling.call_step = real_call
