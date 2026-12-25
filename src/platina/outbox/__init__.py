"""Shell: the consumers of the append-only event log (design sections 4.10 and 8.4): those of the
async projections; the dispatchers of ``then`` and ``@process`` come with #32.
"""

from platina.outbox.consumers import Waiting, keep_up

__all__ = ["Waiting", "keep_up"]
