"""Processing queue and the engine's own API — components B and C.

The desktop app talks only to this; the phone talks only to sync/. Keeping
them apart is what lets the engine run with no UI open and the phone see a
small, token-protected surface instead of the whole machine.
"""

from .api import Broadcaster, create_app
from .runner import Cancelled, JobRunner, Pipeline, Report, StageResult
from .store import Job, JobStore, Stage, Status
from .watcher import Accepted, WatchFolder

__all__ = [
    "Accepted",
    "Broadcaster",
    "Cancelled",
    "Job",
    "JobRunner",
    "JobStore",
    "Pipeline",
    "Report",
    "Stage",
    "StageResult",
    "WatchFolder",
    "Status",
    "create_app",
]
