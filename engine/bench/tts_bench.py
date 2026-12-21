"""Benchmark Chatterbox full / turbo / nano against Kyutai Pocket TTS. Phase 6.

Why this exists: the first Chatterbox measurement came in at **13.0x slower
than realtime**, which puts a 23-chapter book at roughly 60 hours of
continuous CPU on a 15 W laptop part. That is not an overnight job, and the
thermal load alone is a reason not to run it. This compares the candidates on
the three things that decide the question:

* **speed** - realtime factor, warm, with model load and voice conditioning
  measured separately so they are not smeared into the per-sentence numbers
* **resources** - peak RSS of the worker process and sustained CPU, because
  16 GB is shared with Ollama and the machine has to survive the job
* **quality** - which this script cannot judge. It writes every model's
  recordings under opaque single-letter names so they can be listened to
  without knowing which is which, and prints the key only at the end.

Measured from outside the worker, by `psutil`, so a model cannot
under-report its own cost.

Run:
    uv run python bench/tts_bench.py                 # every available model
    uv run python bench/tts_bench.py --only turbo nano
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

import numpy as np
import psutil
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from passage import PASSAGE  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BENCH = Path(__file__).resolve().parent
OUT = ROOT / "engine" / "bench" / "results"


@dataclass(frozen=True)
class ModelSpec:
    key: str
    label: str
    venv: Path
    worker: str
    args: list[str] = field(default_factory=list)
    notes: str = ""
    #: Still in the running. A non-candidate is kept runnable by name, for
    #: reproducing a result, but is not part of a default run — either
    #: because it has been rejected on measured evidence or because it was
    #: never competing in the first place.
    candidate: bool = True

    @property
    def python(self) -> Path:
        return ROOT / self.venv / "Scripts" / "python.exe"

    def available(self) -> tuple[bool, str]:
        if not self.python.is_file():
            return False, f"no interpreter at {self.python.relative_to(ROOT)}"
        return True, ""


def specs() -> list[ModelSpec]:
    return [
        ModelSpec(
            key="full",
            label="Chatterbox full (500M, CFG on)",
            venv=Path("engine/.venv-chatterbox"),
            worker="worker_chatterbox.py",
            args=["--variant", "full"],
            notes="REJECTED: ~20x realtime, 90 h a book. The 13.0x in CONTEXT §29 "
            "was one short sentence WITH per-sentence re-conditioning, not comparable.",
            candidate=False,
        ),
        ModelSpec(
            key="turbo",
            label="Chatterbox Turbo (350M, no CFG)",
            venv=Path("engine/.venv-chatterbox"),
            worker="worker_chatterbox.py",
            args=["--variant", "turbo"],
            notes="REJECTED: 7.20x and 5.7 GB — 2.2x slower than Nano for MORE "
            "memory. The 350M backbone buys nothing on this hardware.",
            candidate=False,
        ),
        ModelSpec(
            key="nano",
            label="Chatterbox Nano (110M, GPT-2 small)",
            venv=Path("engine/.venv-cbmaster"),
            worker="worker_chatterbox.py",
            args=["--variant", "nano"],
            notes="needs chatterbox from git master; PyPI 0.1.7 has no nano flag",
        ),
        ModelSpec(
            key="pocket",
            label="Kyutai Pocket TTS (100M)",
            venv=Path("engine/.venv-pocket"),
            worker="worker_pocket.py",
            args=[],
            notes="gated weights: accept terms on HF and `hf auth login` first",
        ),
        # Last on purpose: it cannot clone, so it is the control rather than a
        # candidate, and keeping it last leaves the four candidates as A-D.
        ModelSpec(
            key="kokoro",
            label="Kokoro-82M (control, cannot clone)",
            venv=Path("engine/.venv"),
            worker="worker_kokoro.py",
            args=[],
            notes="NOT A CANDIDATE: the incumbent, and it cannot clone at all. It "
            "set the floor; it is not competing for the expressive slot.",
            candidate=False,
        ),
    ]


# ---- resource sampling ---------------------------------------------------


class Sampler(threading.Thread):
    """Polls a process tree's memory and CPU until told to stop.

    From outside the worker on purpose. A model that quietly spawns threads
    or a second process still shows up here.
    """

    def __init__(self, pid: int, interval: float = 0.5) -> None:
        super().__init__(daemon=True)
        self.pid = pid
        self.interval = interval
        # NOT _stop: Thread._stop is a real internal method that join() calls,
        # and shadowing it with an Event makes join() raise 'Event' object is
        # not callable.
        self._done = threading.Event()
        self.peak_rss = 0
        self.cpu_samples: list[float] = []
        #: Set by the driver around synthesis only. Model load is disk-bound,
        #: so a median taken across the whole run reports the loading, not the
        #: work, and understates a model that pins the CPU while generating.
        self.counting = threading.Event()
        #: pid -> Process, kept alive between polls. cpu_percent(None) reports
        #: usage since the LAST call *on that object*; a fresh Process from
        #: children() has no last call, so it always answers 0.0. Rebuilding
        #: the tree each poll therefore reported every child as idle.
        self._seen: dict[int, psutil.Process] = {}

    def _tree(self, root: psutil.Process) -> list[psutil.Process]:
        live = {root.pid: root}
        try:
            for child in root.children(recursive=True):
                live[child.pid] = self._seen.get(child.pid, child)
        except psutil.Error:
            pass
        for pid, proc in live.items():
            if pid not in self._seen:
                self._seen[pid] = proc
                try:
                    proc.cpu_percent(None)  # prime it; this call returns 0.0
                except psutil.Error:
                    pass
        return list(live.values())

    def run(self) -> None:
        try:
            root = psutil.Process(self.pid)
        except psutil.Error:
            return
        self._seen[root.pid] = root
        try:
            root.cpu_percent(None)  # prime
        except psutil.Error:
            return
        while not self._done.is_set():
            try:
                rss = 0
                cpu = 0.0
                for p in self._tree(root):
                    try:
                        rss += p.memory_info().rss
                        cpu += p.cpu_percent(None)
                    except psutil.Error:
                        continue
                self.peak_rss = max(self.peak_rss, rss)
                if self.counting.is_set():
                    self.cpu_samples.append(cpu)
            except psutil.Error:
                return
            self._done.wait(self.interval)

    def stop(self) -> None:
        self._done.set()
        self.join(timeout=5)


def package_temperature() -> float | None:
    """Best effort. Most consumer Windows boxes refuse to report this."""
    try:
        done = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                "(Get-CimInstance -Namespace root/WMI "
                "-ClassName MSAcpi_ThermalZoneTemperature "
                "-ErrorAction Stop).CurrentTemperature | Select-Object -First 1",
            ],
            capture_output=True, text=True, timeout=30,
        )
        raw = done.stdout.strip()
        if raw:
            return round(int(raw) / 10.0 - 273.15, 1)  # decikelvin
    except Exception:  # noqa: BLE001
        pass
    return None


# ---- the pipe ------------------------------------------------------------


class Worker:
    def __init__(self, spec: ModelSpec, log: Path) -> None:
        self.spec = spec
        self._log = log.open("wb")
        self.proc = subprocess.Popen(
            [str(spec.python), "-u", str(BENCH / spec.worker), *spec.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            cwd=str(ROOT),
        )

    def request(self, payload: dict) -> tuple[dict, bytes]:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write((json.dumps(payload) + "\n").encode())
        self.proc.stdin.flush()
        header = self.proc.stdout.readline()
        if not header:
            raise RuntimeError(
                f"{self.spec.key}: worker exited without replying "
                f"(see {self._log.name})"
            )
        reply = json.loads(header.decode())
        count = int(reply.get("bytes") or 0)
        audio = _read_exactly(self.proc.stdout, count) if count else b""
        return reply, audio

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.write(b'{"op": "quit"}\n')
                self.proc.stdin.flush()
            self.proc.wait(timeout=60)
        except Exception:  # noqa: BLE001
            self.proc.kill()
        finally:
            self._log.close()


def _read_exactly(stream, count: int) -> bytes:
    chunks, remaining = [], count
    while remaining > 0:
        block = stream.read(remaining)
        if not block:
            raise RuntimeError(f"short read: {count - remaining} of {count} bytes")
        chunks.append(block)
        remaining -= len(block)
    return b"".join(chunks)


# ---- one model -----------------------------------------------------------


def run_model(spec: ModelSpec, clip: Path | None, audio_dir: Path,
              tag: str) -> dict:
    print(f"\n=== {spec.label} ===", flush=True)
    result: dict = {
        "key": spec.key, "label": spec.label, "tag": tag,
        "notes": spec.notes, "sentences": [], "ok": False,
    }

    ok, why = spec.available()
    if not ok:
        print(f"  SKIPPED: {why}", flush=True)
        result["skipped"] = why
        return result

    log = OUT / f"{spec.key}.worker.log"
    started_wall = time.perf_counter()
    worker = Worker(spec, log)
    sampler = Sampler(worker.proc.pid)
    sampler.start()

    try:
        reply, _ = worker.request({"op": "load"})
        if not reply.get("ok"):
            print(f"  LOAD FAILED: {reply.get('error')}", flush=True)
            result["error"] = reply.get("error")
            return result
        result["load_seconds"] = round(float(reply.get("seconds", 0)), 2)
        result["sample_rate"] = int(reply.get("rate", 0))
        print(f"  loaded in {result['load_seconds']}s "
              f"at {result['sample_rate']} Hz", flush=True)

        reply, _ = worker.request(
            {"op": "voice", "clip": str(clip) if clip else None}
        )
        if not reply.get("ok"):
            print(f"  VOICE FAILED: {reply.get('error')}", flush=True)
            result["error"] = reply.get("error")
            return result
        result["voice_seconds"] = round(float(reply.get("seconds", 0)), 2)
        print(f"  voice conditioned in {result['voice_seconds']}s", flush=True)

        # CPU is counted from here on: load and conditioning are done.
        sampler.counting.set()

        for sid, probes, text in PASSAGE:
            reply, audio = worker.request({"op": "synth", "text": text})
            if not reply.get("ok"):
                print(f"  {sid}: FAILED {reply.get('error')}", flush=True)
                result["sentences"].append(
                    {"id": sid, "probes": probes, "error": reply.get("error")}
                )
                continue

            samples = np.frombuffer(audio, dtype="<f4")
            rate = int(reply.get("rate") or result["sample_rate"] or 24000)
            audio_seconds = len(samples) / rate if rate else 0.0
            wall = float(reply.get("seconds", 0))
            rtf = (wall / audio_seconds) if audio_seconds > 0 else float("inf")

            path = audio_dir / f"{tag}_{sid}.wav"
            sf.write(str(path), samples, rate)

            result["sentences"].append({
                "id": sid, "probes": probes,
                "audio_seconds": round(audio_seconds, 2),
                "wall_seconds": round(wall, 2),
                "rtf": round(rtf, 2),
                "peak_abs": round(float(np.abs(samples).max()) if len(samples) else 0, 3),
                "file": path.name,
            })
            print(f"  {sid:<14} {audio_seconds:5.2f}s audio  "
                  f"{wall:7.2f}s compute  RTF {rtf:6.2f}", flush=True)
    finally:
        sampler.stop()
        worker.close()
        result["total_wall_seconds"] = round(time.perf_counter() - started_wall, 1)
        result["peak_rss_mb"] = round(sampler.peak_rss / 1e6, 1)
        if sampler.cpu_samples:
            median = statistics.median(sampler.cpu_samples)
            result["cpu_percent_median"] = round(median, 1)
            result["cpu_percent_peak"] = round(max(sampler.cpu_samples), 1)
            # psutil counts 100% as one core, so this is the more useful
            # figure on a 12-core box: a model sitting at 2.5 cores has room
            # to go faster, and one at 11 does not.
            result["cores_busy_median"] = round(median / 100.0, 2)

    good = [s for s in result["sentences"] if "rtf" in s]
    if good:
        result["ok"] = True
        result["rtf_median"] = round(statistics.median(s["rtf"] for s in good), 2)
        result["rtf_mean"] = round(statistics.fmean(s["rtf"] for s in good), 2)
        result["audio_total_seconds"] = round(
            sum(s["audio_seconds"] for s in good), 2
        )
        result["compute_total_seconds"] = round(
            sum(s["wall_seconds"] for s in good), 2
        )
    return result


# ---- reporting -----------------------------------------------------------

#: A 23-chapter book at 12 minutes a chapter, as in CONTEXT §29.
BOOK_AUDIO_HOURS = 23 * 12 / 60


def table(results: list[dict]) -> str:
    rows = [
        "| model | RTF median | load | voice prep | peak RSS | cores busy | 12-min chapter | 23-ch book |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if not r.get("ok"):
            rows.append(
                f"| {r['label']} | — | — | — | — | — | — | "
                f"{r.get('skipped') or r.get('error', 'failed')} |"
            )
            continue
        rtf = r["rtf_median"]
        chapter_h = 12 * rtf / 60
        book_h = BOOK_AUDIO_HOURS * rtf
        chapter = (f"{chapter_h * 60:.0f} min" if chapter_h < 1
                   else f"{chapter_h:.1f} h")
        rows.append(
            f"| {r['label']} | **{rtf:.2f}x** | {r.get('load_seconds','?')}s "
            f"| {r.get('voice_seconds','?')}s | {r.get('peak_rss_mb','?')} MB "
            f"| {r.get('cores_busy_median','?')} | {chapter} | {book_h:.1f} h |"
        )
    return "\n".join(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", default=None,
                        help="model keys to run (default: all available)")
    parser.add_argument("--clip", default=None,
                        help="reference wav to clone; omit for each model's own voice")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    audio_dir = OUT / "audio"
    audio_dir.mkdir(exist_ok=True)

    clip = Path(args.clip).resolve() if args.clip else None
    if clip and not clip.is_file():
        print(f"reference clip not found: {clip}", file=sys.stderr)
        return 2

    everything = specs()
    # Tags come from a model's position in the FULL list, not in the selection,
    # so `--only pocket` is still D and cannot overwrite A's recordings. The
    # benchmark is run in stages (Pocket TTS needs its weights unlocked first)
    # and a stable letter is what makes those stages comparable.
    tag_for = {s.key: "ABCDEFGH"[i] for i, s in enumerate(everything)}

    # A default run is the models still in contention. The rejected ones stay
    # addressable by name so a result can be reproduced or challenged, but
    # re-running them every time costs an hour and settles nothing.
    chosen = [
        s for s in everything
        if (s.key in args.only if args.only else s.candidate)
    ]
    if not chosen:
        print("nothing selected", file=sys.stderr)
        return 2

    temp_before = package_temperature()
    print(f"reference clip : {clip or '(each model uses its own built-in voice)'}")
    print(f"package temp   : "
          f"{f'{temp_before} C' if temp_before else 'not reported by this machine'}")
    print(f"logical cores  : {psutil.cpu_count()}")

    fresh = {}
    for spec in chosen:
        fresh[spec.key] = run_model(spec, clip, audio_dir, tag_for[spec.key])

    temp_after = package_temperature()

    # Merge rather than overwrite: a staged run must not erase the stage
    # before it. Keys run this time replace their old entry; the rest stand.
    merged: dict[str, dict] = {}
    previous = OUT / "results.json"
    if previous.is_file():
        try:
            for r in json.loads(previous.read_text(encoding="utf-8")).get(
                "results", []
            ):
                merged[r["key"]] = r
        except (json.JSONDecodeError, KeyError):
            pass
    merged.update(fresh)
    ordered = [merged[s.key] for s in everything if s.key in merged]

    payload = {
        "clip": str(clip) if clip else None,
        "cores": psutil.cpu_count(),
        "temp_before_c": temp_before,
        "temp_after_c": temp_after,
        "results": ordered,
    }
    previous.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print("\n" + table(ordered))
    print(f"\nrecordings : {audio_dir}")
    print(f"raw results: {OUT / 'results.json'}")

    key_lines = [
        "Which model made which recording. Listen first, then read this.",
        "",
        *[f"  {r['tag']} = {r['label']}" for r in ordered if r.get("ok")],
    ]
    (OUT / "KEY.txt").write_text("\n".join(key_lines), encoding="utf-8")
    print(f"blind key  : {OUT / 'KEY.txt'} (opens the envelope)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
