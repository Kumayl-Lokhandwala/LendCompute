"""One job per input line:

    mesh map examples/sweep/square.py --inputs examples/sweep/inputs.jsonl

Each job reads its input from $MESH_INPUT and writes $MESH_OUTPUT_DIR/result.json.
"""
import json
import os
import time

with open(os.environ["MESH_INPUT"], encoding="utf-8") as handle:
    params = json.load(handle)
time.sleep(params.get("sleep", 0))
result = {"n": params["n"], "square": params["n"] ** 2}
print(result)
with open(os.path.join(os.environ["MESH_OUTPUT_DIR"], "result.json"), "w", encoding="utf-8") as handle:
    json.dump(result, handle)
