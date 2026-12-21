"""mDNS advertisement, so the phone finds the PC without being told an IP.

README §7.1 step 1: the PC advertises `_booknarrator._tcp`; typing an address
by hand is the fallback, not the normal path. A laptop's address changes every
time the router feels like it, which is exactly the sort of thing a personal
app should never ask its owner to care about.
"""

from __future__ import annotations

import socket
from contextlib import contextmanager
from typing import Iterator

SERVICE_TYPE = "_booknarrator._tcp.local."


def local_ip() -> str:
    """The address this machine has on the home network.

    Found by asking the OS which interface it would use to reach the router,
    not by resolving the hostname — on Windows that often answers with a
    virtual adapter (WSL, Docker, a VPN) that the phone cannot reach.
    No packet is actually sent; a UDP socket has no handshake.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return str(probe.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


@contextmanager
def advertise(port: int, name: str = "Book Narrator") -> Iterator[str]:
    """Advertise the sync server for as long as the block runs.

    Yields the address the phone will see, so the caller can print it as the
    manual fallback.
    """
    from zeroconf import ServiceInfo, Zeroconf

    address = local_ip()
    info = ServiceInfo(
        SERVICE_TYPE,
        f"{name}.{SERVICE_TYPE}",
        addresses=[socket.inet_aton(address)],
        port=port,
        properties={"version": "1", "api": "/api/v1"},
        server=f"{socket.gethostname()}.local.",
    )
    zc = Zeroconf()
    try:
        zc.register_service(info)
        yield address
    finally:
        try:
            zc.unregister_service(info)
        finally:
            zc.close()
