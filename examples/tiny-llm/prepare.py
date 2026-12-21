"""Setup step (runs once per machine, with network): download the training text into the cache."""
import os
import pathlib
import urllib.request

URL = "https://raw.githubusercontent.com/karpathy/char-rnn/master/data/tinyshakespeare/input.txt"
cache = pathlib.Path(os.environ["LEND_CACHE_DIR"])
cache.mkdir(parents=True, exist_ok=True)
target = cache / "input.txt"
try:
    urllib.request.urlretrieve(URL, target.with_suffix(".tmp"))
    os.replace(target.with_suffix(".tmp"), target)
    print(f"downloaded {target.stat().st_size / 1e6:.1f} MB of training text")
except OSError as exc:
    print(f"download failed ({exc}); training will fall back to the bundled corpus.txt")
