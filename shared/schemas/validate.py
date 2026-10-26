"""Check every schema is itself valid, and that each example validates against it."""
import json, sys
from pathlib import Path
from jsonschema import Draft202012Validator

here = Path(__file__).parent
pairs = [("manifest","manifest"),("chapter","chapter"),("timings","timings"),
         ("figures","figures"),("progress","progress")]
fail = 0
for schema_name, ex_name in pairs:
    s = json.loads((here/f"{schema_name}.schema.json").read_text(encoding="utf-8"))
    try:
        Draft202012Validator.check_schema(s)
    except Exception as e:
        print(f"  SCHEMA INVALID  {schema_name}: {e}"); fail += 1; continue
    doc = json.loads((here/"examples"/f"{ex_name}.example.json").read_text(encoding="utf-8"))
    errs = sorted(Draft202012Validator(s).iter_errors(doc), key=lambda e: e.path)
    if errs:
        fail += 1
        print(f"  FAIL  {schema_name}  ({len(errs)} error(s))")
        for e in errs[:4]:
            print(f"        at /{'/'.join(map(str,e.path))}: {e.message[:110]}")
    else:
        print(f"  ok    {schema_name}.schema.json  <- {ex_name}.example.json")
sys.exit(1 if fail else 0)
