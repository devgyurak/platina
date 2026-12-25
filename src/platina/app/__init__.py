"""Assembly point (ADR-0001): ``App``, its configuration, seal and the runs that hand an engine
to the runners.
"""

from platina.app.application import App
from platina.app.config import Pool, TxDefaults
from platina.app.observe import (
    ConsumerObserver,
    ConsumerReport,
    JobObserver,
    JobReport,
    Observer,
    RunReport,
)
from platina.app.reading import Reader, SyncReader
from platina.app.registry import SealedRegistry

__all__ = [
    "App",
    "ConsumerObserver",
    "ConsumerReport",
    "JobObserver",
    "JobReport",
    "Observer",
    "Pool",
    "Reader",
    "RunReport",
    "SealedRegistry",
    "SyncReader",
    "TxDefaults",
]
