"""LendCompute coordinator."""
import os

# Settings from before the rename (MESH_*) still apply under their LEND_* names; LEND_* values win.
for _key, _value in list(os.environ.items()):
    if _key.startswith("MESH_"):
        os.environ.setdefault("LEND_" + _key[len("MESH_"):], _value)
