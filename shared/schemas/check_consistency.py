"""Cross-file invariants. JSON Schema validates one document at a time; these are
the rules that span documents, and they are the ones the live highlight depends on."""
import json, sys
from pathlib import Path
here = Path(__file__).parent

def load(n): return json.loads((here/"examples"/f"{n}.example.json").read_text(encoding="utf-8"))
ch, tm, fg = load("chapter"), load("timings"), load("figures")

# Collect every speakable id the chapter declares, in reading order.
speakable, kind_of = [], {}
for b in ch["blocks"]:
    t = b["type"]
    if t == "heading":
        speakable.append(b["id"]); kind_of[b["id"]] = "heading"
    elif t == "paragraph":
        for s in b["sentences"]: speakable.append(s["id"]); kind_of[s["id"]] = "sentence"
    elif t == "footnote":
        for s in b["sentences"]: speakable.append(s["id"]); kind_of[s["id"]] = "footnote"
    elif t == "table":
        for r in b["rows"]: speakable.append(r["id"]); kind_of[r["id"]] = "table_row"
    elif t == "figure":
        speakable.append(b["figure_id"]); kind_of[b["figure_id"]] = "figure"

timed = [e["sid"] for e in tm]
fail = []

missing = [s for s in speakable if s not in timed]
orphan  = [s for s in timed if s not in kind_of]
if missing: fail.append(f"declared but never spoken: {missing}")
if orphan:  fail.append(f"in timings but not in chapter: {orphan}")

for e in tm:
    if e["sid"] in kind_of and e["kind"] != kind_of[e["sid"]]:
        fail.append(f"{e['sid']}: timings says '{e['kind']}', chapter implies '{kind_of[e['sid']]}'")
    if e["end_ms"] <= e["start_ms"]:
        fail.append(f"{e['sid']}: end_ms not after start_ms")

for a, b in zip(tm, tm[1:]):
    if b["start_ms"] < a["end_ms"]:
        fail.append(f"{a['sid']} and {b['sid']} overlap - breaks binary search")

fig_ids = {f["id"] for f in fg["figures"]}
for b in ch["blocks"]:
    if b["type"] == "figure" and b["figure_id"] not in fig_ids:
        fail.append(f"{b['figure_id']} placed in chapter but absent from figures.json")

for s in (x for b in ch["blocks"] if b["type"]=="paragraph" for x in b["sentences"]):
    for n in s.get("notes", []):
        if not any(b["id"]==n and b["type"]=="footnote" for b in ch["blocks"]):
            fail.append(f"{s['id']} references note {n}, which is not a footnote block")

print(f"  {len(speakable)} speakable units declared, {len(timed)} timed")
print(f"  reading order : {' '.join(speakable)}")
print(f"  playback order: {' '.join(timed)}")
print()
if fail:
    for f in fail: print(f"  FAIL  {f}")
    sys.exit(1)
print("  all cross-file invariants hold")
