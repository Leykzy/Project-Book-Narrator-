"""Is there room to load a model? Phase 6.

A real end-to-end run of Art of War died at stage 5 with this, after stages
1-4 had already finished:

    PocketUnavailable: load failed: [enforce fail at alloc_cpu.cpp:117] data.
    DefaultCPUAllocator: not enough memory: you tried to allocate 16777216 bytes.

Nothing in that sentence tells you that Brave, VS Code and Windows
Compatibility Telemetry were between them holding 15 of 16 GB, which is the
only thing worth knowing. 16 MB is the allocation that happened to fail, not
the amount that was needed, so the number is actively misleading.

Two things here, then: ask BEFORE paying for a model load, and translate the
allocator's complaint into the one afterwards if it still happens.
"""

from __future__ import annotations

#: Measured peak RSS of the worker process tree, in MB, from CONTEXT §30.
PEAK_RSS_MB = {"pocket": 1544, "nano": 4232}

#: Headroom over the measured peak before we call it safe. Peak RSS is the
#: high-water mark of a run that completed; a machine sitting exactly on it
#: will thrash rather than fail outright, which is worse.
HEADROOM_MB = 400


def available_mb() -> float | None:
    """Physical memory a new process can expect, or None if unknowable."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        return psutil.virtual_memory().available / (1024 * 1024)
    except Exception:  # noqa: BLE001
        return None


def hogs(limit: int = 4) -> list[tuple[str, float]]:
    """The biggest memory consumers, aggregated by process name.

    Aggregated because the answer is almost always a browser with thirty
    renderer processes, and a list of thirty rows hides that.
    """
    try:
        import psutil
    except ImportError:
        return []
    totals: dict[str, float] = {}
    try:
        for proc in psutil.process_iter(["name", "memory_info"]):
            try:
                name = proc.info["name"]
                rss = proc.info["memory_info"].rss
            except Exception:  # noqa: BLE001
                continue
            if name:
                totals[name] = totals.get(name, 0.0) + rss / (1024 * 1024)
    except Exception:  # noqa: BLE001
        return []
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    # MemCompression is Windows compressing pages because memory is already
    # short. Reporting it as a cause would send someone chasing a symptom.
    ranked = [(n, mb) for n, mb in ranked if n != "MemCompression"]
    return ranked[:limit]


def shortfall(engine: str) -> str | None:
    """A message to show instead of loading, or None if there is room.

    Deliberately not an exception: an engine that cannot measure memory, or
    one on a machine with plenty, must behave exactly as before.
    """
    needed = PEAK_RSS_MB.get(engine)
    if needed is None:
        return None
    free = available_mb()
    if free is None or free >= needed + HEADROOM_MB:
        return None

    lines = [
        f"Not enough free memory to load {engine}: it peaks at about "
        f"{needed / 1024:.1f} GB and only {free / 1024:.1f} GB is free.",
    ]
    biggest = hogs()
    if biggest:
        listed = ", ".join(f"{name} {mb / 1024:.1f} GB" for name, mb in biggest)
        lines.append(f"Using the most right now: {listed}.")
    lines.append(
        "Close what you can and run the job again — a paused job resumes "
        "from the chapter it reached, so nothing already recorded is lost."
    )
    return " ".join(lines)


def looks_like_oom(message: str) -> bool:
    """Is this failure actually the machine running out of memory?

    PyTorch says it several ways depending on which allocator gave up, and
    none of them contain the words a person would search for.
    """
    text = (message or "").lower()
    return any(
        marker in text
        for marker in (
            "not enough memory",
            "defaultcpuallocator",
            "alloc_cpu",
            "cannot allocate memory",
            "bad_alloc",
            "out of memory",
            "memoryerror",
        )
    )


def looks_like_commit_limit(message: str) -> bool:
    """Windows ERROR_COMMITMENT_LIMIT — a different thing from being out of RAM.

    "The paging file is too small for this operation to complete. (os error
    1455)" means the COMMIT limit was hit: physical memory plus page file.
    It can fire with gigabytes of RAM still free, because a system-managed
    page file grows lazily and torch asks for a large reservation all at
    once. Telling someone to close a browser does not fix that one, so it
    gets its own message.
    """
    text = (message or "").lower()
    return "1455" in text or "paging file is too small" in text


def commit_note() -> str:
    """What the page file is doing, when it is the page file's fault.

    Via PowerShell, not `wmic`: wmic is deprecated and is gone from current
    Windows 11, where it fails silently and leaves the message numberless.
    """
    import sys

    if not sys.platform.startswith("win"):
        return ""
    try:
        import subprocess

        script = (
            "$o = Get-CimInstance Win32_OperatingSystem; "
            "'{0} {1}' -f $o.TotalVirtualMemorySize, $o.FreeVirtualMemory"
        )
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=20,
        )
        total_kb, free_kb = (float(x) for x in out.stdout.split())
        total = total_kb / (1024 * 1024)
        free = free_kb / (1024 * 1024)
        if total > 0:
            return f" The commit limit is {total:.0f} GB with {free:.1f} GB free."
    except Exception:  # noqa: BLE001
        pass
    return ""


def explain(engine: str, message: str) -> str:
    """Rewrite a load failure as something worth reading."""
    if looks_like_commit_limit(message):
        return (
            f"Windows refused {engine} the memory it reserves at startup: the "
            f"page file is too small (os error 1455)." + commit_note() + " "
            f"This is the COMMIT limit, not free RAM, so it can happen with "
            f"gigabytes still free — a system-managed page file grows lazily "
            f"and {engine} asks for its reservation all at once. Either close "
            f"some large applications and retry, or set a fixed page file of "
            f"at least 16 GB in System > About > Advanced system settings > "
            f"Performance > Advanced > Virtual memory."
        )
    if not looks_like_oom(message):
        return message
    detail = shortfall(engine)
    if detail:
        return detail
    free = available_mb()
    room = f" Only {free / 1024:.1f} GB was free." if free is not None else ""
    return (
        f"{engine} ran out of memory while loading.{room} Close what you can "
        f"and run the job again — a paused job resumes from the chapter it "
        f"reached, so nothing already recorded is lost."
    )
