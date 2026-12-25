"""Shell: what a worker does after the commits (design sections 4.10 and 8.4): the consumers of the
append-only event log, and the jobs of ``then`` and ``@process``.
"""

from platina.outbox.consumers import Jobs, Lane, Waiting, follow, keep_up, work_off

__all__ = ["Jobs", "Lane", "Waiting", "follow", "keep_up", "work_off"]
