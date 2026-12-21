"""LendCompute command line tool and Python SDK."""
from lc_agent.legacy import adopt_old_settings

adopt_old_settings()  # MESH_* settings from before the rename still apply

from .client import LendClient, LendError
from .sdk import JobHandle, LendCompute, LendJobError

__all__ = ["JobHandle", "LendClient", "LendCompute", "LendError", "LendJobError"]
