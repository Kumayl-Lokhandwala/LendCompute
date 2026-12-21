# MeshCompute documentation

MeshCompute lets a few trusted friends lend their idle laptops' CPUs. One person, the **admin**, runs a
small **coordinator** and sends jobs in any language. Each friend runs a **worker** that takes jobs only
while they're away, runs them in a locked-down container with no network, and hands them back the moment
they return. Everything travels over a private, encrypted Tailscale network, with no open ports.

## Start here

| I want to… | Read |
|---|---|
| Set it up (admin or friend) | [SETUP.md](SETUP.md) |
| Send jobs: `mesh run`, `mesh map`, the Python SDK, the dashboard | [USAGE.md](USAGE.md) |
| See what it's good for, with copyable patterns | [USE_CASES.md](USE_CASES.md) |
| Fix a problem | [TROUBLESHOOTING.md](TROUBLESHOOTING.md) |

## Reference

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, data, scheduling, leases, job and machine states, API, the worker's sandbox, images, dependencies, design decisions |
| [FLOWS.md](FLOWS.md) | Sequence diagrams: joining and approval, a job end to end, preemption and resume, lost laptops, first-use image builds, stopping |
| [SECURITY.md](SECURITY.md) | Trust model, every layer of protection, known limits, a hardening checklist, what to do if a token leaks |
| [CONFIGURATION.md](CONFIGURATION.md) | Every setting for workers, the coordinator and the CLI; `mesh.toml`; variables inside a job |
| [REMOTE_ACCESS_PLAN.md](REMOTE_ACCESS_PLAN.md) | The original threat analysis, connection options considered, and the security roadmap |

## In 60 seconds

```sh
# Admin, once
./scripts/setup-coordinator.sh && ./scripts/start-coordinator.sh
# share the machine in Tailscale; send each friend the URL and join token privately

# Each friend
./scripts/setup-worker.sh && ./scripts/start-worker.sh     # reads out a pairing code

# Admin
uv run mesh dashboard                                      # approve each machine with its code
uv run mesh run examples/hello/hello.py                    # send a job
```

```mermaid
flowchart LR
    you["You: mesh run / map / SDK"] --> coord["Coordinator<br/>(your machine)"]
    w1["Friend's laptop<br/>worker"] -- "pulls jobs<br/>(outbound only)" --> coord
    w2["Friend's laptop<br/>worker"] -- "pulls jobs" --> coord
    coord -. "logs, outputs, checkpoints" .-> you
```

## Words used in these docs

| Term | Meaning |
|---|---|
| Admin | The person who runs the coordinator and sends jobs |
| Coordinator | The server on the admin's machine that queues jobs and tracks machines |
| Worker, agent, machine, node | A friend's computer running `mesh-agent`, lending compute |
| Owner | The person a worker machine belongs to |
| Job | One command run in a container on one worker, with a time limit, cores and memory |
| Bundle | The project files uploaded for a job |
| Setup step | The cached step, with network access, that installs dependencies before a job runs |
| Checkpoint | Files a job saves so it can continue on another machine after being stopped |
| Preemption | Stopping a job because the owner came back; it resumes elsewhere |
| Pairing code | The code shown on a friend's screen, typed in by the admin to approve that machine |
