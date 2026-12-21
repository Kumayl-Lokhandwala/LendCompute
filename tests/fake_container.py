"""Stand-in for `docker run` / `podman run` in tests: runs the command on the host with /job/* paths
mapped to the bind-mount sources. Used only by tests/test_agent.py."""
import os
import signal
import subprocess
import sys
from pathlib import Path

args = sys.argv[1:]
assert args[0] == "run", args
mounts: dict[str, str] = {}
env: dict[str, str] = {}
name = workdir = None
i = 1
while i < len(args):
    arg = args[i]
    if arg == "--mount":
        fields = dict(part.split("=", 1) if "=" in part else (part, "1") for part in args[i + 1].split(","))
        mounts[fields["target"]] = fields["source"]
        i += 2
    elif arg == "-e":
        key, value = args[i + 1].split("=", 1)
        env[key] = value
        i += 2
    elif arg == "--tmpfs":
        i += 2
    elif arg.startswith("-"):
        if arg.startswith("--name="):
            name = arg.split("=", 1)[1]
        elif arg.startswith("--workdir="):
            workdir = arg.split("=", 1)[1]
        i += 1
    else:
        break
image, argv = args[i], args[i + 1:]


def host(value: str) -> str:
    for target in sorted(mounts, key=len, reverse=True):
        value = value.replace(target, mounts[target])
    return value


with Path(os.environ["FAKE_CONTAINER_DIR"], "commands.log").open("a") as log:
    log.write(" ".join(args).replace("\n", "\\n") + "\n")  # one line per command
child = subprocess.Popen([host(a) for a in argv], cwd=host(workdir or "/"),
                         env={**os.environ, **{k: host(v) for k, v in env.items()}})
Path(os.environ["FAKE_CONTAINER_DIR"], f"{name}.pid").write_text(str(os.getpid()))
signal.signal(signal.SIGTERM, lambda *_: child.send_signal(signal.SIGTERM))
sys.exit(child.wait())
