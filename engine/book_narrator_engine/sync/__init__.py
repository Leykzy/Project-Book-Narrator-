"""LAN sync server — component E in README §2.

The phone's only entry point into the PC. See server.py for the three rules it
enforces before anything else happens.
"""

from .server import PairingWindow, build, create_app
from .store import BookSummary, SyncStore

__all__ = ["BookSummary", "PairingWindow", "SyncStore", "build", "create_app"]
