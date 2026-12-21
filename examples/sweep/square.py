"""One job per input line:

    lc map examples/sweep/square.py --inputs examples/sweep/inputs.jsonl

Each job reads its input from $LEND_INPUT and writes $LEND_OUTPUT_DIR/result.json.
"""
import json
import os
import time

with open(os.environ["LEND_INPUT"], encoding="utf-8") as handle:
    params = json.load(handle)
time.sleep(params.get("sleep", 0))
result = {"n": params["n"], "square": params["n"] ** 2}
print(result)
with open(os.path.join(os.environ["LEND_OUTPUT_DIR"], "result.json"), "w", encoding="utf-8") as handle:
    json.dump(result, handle)
