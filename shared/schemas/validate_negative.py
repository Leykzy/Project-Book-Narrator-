"""A contract is only real if it rejects. Each case below MUST fail validation."""
import json, copy, sys
from pathlib import Path
from jsonschema import Draft202012Validator

here = Path(__file__).parent
S = {n: json.loads((here/f"{n}.schema.json").read_text(encoding="utf-8"))
     for n in ("manifest","chapter","timings","figures","progress")}
E = {n: json.loads((here/"examples"/f"{n}.example.json").read_text(encoding="utf-8"))
     for n in ("manifest","chapter","timings","figures","progress")}

def mut(name, fn):
    d = copy.deepcopy(E[name]); fn(d); return d

cases = [
  ("manifest", "book_id not a sha256",         lambda d: d.__setitem__("book_id","abc")),
  ("manifest", "missing options block",         lambda d: d.pop("options")),
  ("manifest", "unknown voice engine",          lambda d: d["voice"].__setitem__("engine","espeak")),
  ("manifest", "typo'd extra field",            lambda d: d.__setitem__("titel","oops")),
  ("manifest", "chapter id wrong shape",        lambda d: d["chapters"][0].__setitem__("id","chapter1")),
  ("chapter",  "unknown block type",            lambda d: d["blocks"].append({"type":"sidebar","id":"b9"})),
  ("chapter",  "sentence id wrong namespace",   lambda d: d["blocks"][1]["sentences"][0].__setitem__("id","b1")),
  ("chapter",  "table row missing spoken text", lambda d: d["blocks"][2]["rows"][0].pop("text")),
  ("chapter",  "footnote without marker",       lambda d: d["blocks"][4].pop("marker")),
  ("chapter",  "bbox with 3 numbers",           lambda d: d["blocks"][1]["sentences"][0].__setitem__("bbox",[1,2,3])),
  ("timings",  "missing kind",                  lambda d: d[0].pop("kind")),
  ("timings",  "sid in no known namespace",     lambda d: d[1].__setitem__("sid","x42")),
  ("timings",  "negative start_ms",             lambda d: d[1].__setitem__("start_ms",-5)),
  ("figures",  "bad status value",              lambda d: d["figures"][0].__setitem__("status","maybe")),
  ("progress", "missing updated_at",            lambda d: d.pop("updated_at")),
  ("progress", "sid is a free string",          lambda d: d.__setitem__("sid","chapter three")),
  ("progress", "chapter_id as a number",        lambda d: d.__setitem__("chapter_id",3)),
  ("progress", "chapter_id without the stem",   lambda d: d.__setitem__("chapter_id","012")),
  ("progress", "speed as a string",             lambda d: d.__setitem__("speed","1.5x")),
  ("progress", "speed past the top of the range",lambda d: d.__setitem__("speed",4)),
  ("progress", "speed below the bottom",        lambda d: d.__setitem__("speed",0.1)),
  # Optional fields are ABSENT when unset, never null: the schema types them
  # and forbids additional properties, so null is not a legal "no value".
  ("progress", "speed sent as null",            lambda d: d.__setitem__("speed",None)),
]

bad = 0
for name, label, fn in cases:
    errs = list(Draft202012Validator(S[name]).iter_errors(mut(name, fn)))
    if errs:
        print(f"  rejected  {name:<9} {label}")
    else:
        print(f"  !! ACCEPTED (should have rejected)  {name:<9} {label}"); bad += 1
print()
print(f"{len(cases)-bad}/{len(cases)} bad documents correctly rejected")
sys.exit(1 if bad else 0)
