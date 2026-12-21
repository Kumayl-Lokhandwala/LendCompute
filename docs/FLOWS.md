# Flows

Sequence diagrams for the main things that happen in MeshCompute. The components are described in
[ARCHITECTURE.md](ARCHITECTURE.md).

## 1. A friend joins and you approve them

```mermaid
sequenceDiagram
    actor Friend
    participant Agent as mesh-agent (friend's laptop)
    participant Coord as Coordinator (your machine)
    actor You

    Note over Friend,You: You shared your coordinator machine in Tailscale and sent the URL and join token privately
    Friend->>Agent: ./scripts/setup-worker.sh, then start-worker.sh
    Agent->>Coord: POST /nodes/enroll (join token, hardware)
    Coord-->>Agent: node id, node secret, pairing code
    Note over Coord: Stored as pending: only a hash of the secret is kept
    Agent->>Friend: "Waiting for admin approval. Pairing code: 4F5F-C331"
    loop every 5 s
        Agent->>Coord: heartbeat (node secret)
        Coord-->>Agent: approval = pending
    end
    Friend-->>You: reads the code aloud (call or message)
    You->>Coord: mesh dashboard: select machine, press a, type 4F5F-C331
    Note over Coord: Code compared in constant time.<br/>5 wrong codes revoke the machine.
    Coord-->>You: Approved
    Agent->>Coord: heartbeat
    Coord-->>Agent: approval = approved
    Note over Agent: Now takes jobs whenever the owner's policy allows
```

Why the code matters: the join token only lets a machine *ask* to join. The code on the friend's screen
proves that the pending machine in your list is really theirs, and not someone who got hold of the token.

## 2. A job, from `mesh run` to results

```mermaid
sequenceDiagram
    actor You
    participant CLI as mesh CLI
    participant Coord as Coordinator
    participant Agent as mesh-agent
    participant Engine as Docker / Podman

    You->>CLI: mesh run ./project -- node app.js
    CLI->>CLI: detect languages and dependencies, bundle files (skip secrets)
    CLI->>Coord: PUT /bundles/{sha256} (skipped if already uploaded)
    CLI->>Coord: POST /jobs
    Coord->>Coord: pick the machine with the most free capacity: job is scheduled
    Coord-->>CLI: job id (scheduled, or queued with a waiting reason)
    Agent->>Coord: heartbeat, then GET /nodes/{id}/jobs/next
    Coord-->>Agent: the job (now running, 30 s lease)
    Agent->>Engine: build the language image if this machine doesn't have it yet
    Agent->>Coord: GET /jobs/{id}/bundle (SHA-256 verified)
    opt dependencies, requirements or setup command
        Agent->>Engine: setup container, network on (cached per machine)
    end
    Agent->>Engine: job container, network off
    loop while running
        Agent->>Coord: POST /jobs/{id}/logs
        Agent->>Coord: heartbeat (renews the lease)
        CLI->>Coord: GET /jobs/{id}/logs (streamed to your terminal)
    end
    Agent->>Coord: POST /jobs/{id}/output (tar of $MESH_OUTPUT_DIR)
    Agent->>Coord: POST /jobs/{id}/result (exit code)
    CLI->>Coord: GET /jobs/{id}/output
    CLI->>You: mesh-results/project-1a2b3c4d/
```

`mesh map` is the same flow with one job per input. The jobs share a group id, spread across every
machine with room, and their `result.json` files are collected into `results.jsonl` in input order.

## 3. The owner comes back (preemption and resume)

```mermaid
sequenceDiagram
    actor Owner
    participant Agent as mesh-agent
    participant Job as Job container
    participant Coord as Coordinator
    participant Other as Another worker

    Owner->>Agent: touches the keyboard (or unplugs, or pauses)
    Agent->>Job: SIGTERM
    Note over Job: 30 s to save state to $MESH_CHECKPOINT_DIR, then SIGKILL
    Agent->>Coord: POST /jobs/{id}/checkpoint
    Agent->>Coord: POST /jobs/{id}/result (preempted)
    Coord->>Coord: back to queued, attempt refunded
    Other->>Coord: GET /nodes/{id}/jobs/next
    Coord-->>Other: the same job
    Other->>Coord: GET /jobs/{id}/checkpoint
    Note over Other: Restores the checkpoint and continues where it left off
```

Jobs that never write a checkpoint simply start again from the beginning on the next machine. The agent
also uploads changed checkpoints every 10 minutes (`MESH_CHECKPOINT_SYNC_SECONDS`), so a crash or a
closed lid loses at most that much work.

## 4. A laptop disappears (lease expiry)

```mermaid
sequenceDiagram
    participant Agent as mesh-agent
    participant Coord as Coordinator
    Agent->>Coord: heartbeat (renews leases)
    Note over Agent: lid closed, Wi-Fi gone, or crash
    Note over Coord: no heartbeat for 15 s: machine offline
    Note over Coord: lease (30 s) expires: job requeued with its last checkpoint
    Note over Coord: after 3 lost attempts the job fails:<br/>"Lost contact with the worker 3 times"
    Agent->>Coord: heartbeat after waking (lists running jobs)
    Coord-->>Agent: abort job ids it no longer owns
```

## 5. First job that needs a new language

```mermaid
sequenceDiagram
    participant Agent as mesh-agent
    participant Engine as Docker / Podman
    participant Hub as Docker Hub
    Note over Agent: Job asks for ["go"], image meshcompute/runner-go:0.3 is missing
    Agent->>Agent: generate the Dockerfile: FROM the base image, copy Go from golang:1-trixie
    Agent->>Engine: build -t meshcompute/runner-go:0.3 (output goes to the job's log)
    Engine->>Hub: pull golang:1-trixie
    Engine-->>Agent: built (about 30 s here, it depends on the connection)
    Note over Agent: Later Go jobs reuse the image. Jobs needing it at the same time wait for one build.
```

Machine owners control which languages their machine builds with `MESH_LANGUAGES`. The coordinator
never sends a job to a machine that doesn't offer its languages.

## 6. Stopping

```mermaid
sequenceDiagram
    actor Owner
    participant Stop as stop-worker script
    participant Agent as mesh-agent
    participant Coord as Coordinator
    Owner->>Stop: ./scripts/stop-worker.sh
    Stop->>Agent: create ~/.meshcompute/stop-requested, wait for the process to exit
    Agent->>Agent: stop taking jobs, SIGTERM running jobs (30 s to checkpoint)
    loop until every job is handed back (at most 2 minutes)
        Agent->>Coord: heartbeat: not accepting, "shutting down"
    end
    Agent->>Coord: results: preempted
    Agent-->>Stop: exited
    Stop-->>Owner: Worker stopped.
```

Ctrl+C in the worker's window does the same; a second Ctrl+C quits at once. `stop-worker --force` ends
the worker immediately and removes its job containers; the coordinator moves its jobs when their leases
expire. `stop-coordinator` shuts the coordinator down cleanly. Workers keep retrying, and finish and
report their jobs when it is back.
