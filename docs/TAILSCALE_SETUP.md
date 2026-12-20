# Setting up MeshCompute with Tailscale

This connects you (the **admin**, who runs the coordinator and submits work) with friends (the
**workers**, who lend idle compute). Plan on about 15 minutes for you and 10 for each friend.

## How it fits together

```
 friend's laptop                         your machine
┌────────────────────┐   WireGuard    ┌──────────────────────────────────────────┐
│ mesh-agent         │───(Tailscale)─▶│ tailscale serve  https://you.tail.ts.net │
│  └ Docker/Podman   │  outbound only │      │ (HTTPS, real certificate)         │
│     └ job (no net) │                │      ▼                                   │
└────────────────────┘                │ coordinator on 127.0.0.1:8000            │
                                      │ mesh CLI / mesh dashboard (admin)        │
                                      └──────────────────────────────────────────┘
```

- Friends reach **only your coordinator machine**. Tailscale "share" exposes one machine, not your
  tailnet. They can't see your other devices or each other, and you can't reach their machines.
- Agents only make outbound connections, so nobody opens ports or touches their router.
- The coordinator listens on `127.0.0.1` only. `tailscale serve` is the single way in, over HTTPS.
- Cost: Tailscale's free Personal plan (non-commercial; see https://tailscale.com/pricing).

## Part 1: you (the admin), once

1. **Install Tailscale** (https://tailscale.com/download) on the machine that will run the coordinator,
   and sign in.
2. In the Tailscale admin console, open **DNS** and turn on **MagicDNS** and **HTTPS Certificates**.
   `tailscale serve` needs these to give you an `https://…ts.net` address.
3. **Install uv** (https://docs.astral.sh/uv/getting-started/installation/), then:
   ```sh
   git clone <your repo> MeshCompute && cd MeshCompute
   ./scripts/setup-coordinator.sh          # Windows: scripts\setup-coordinator.ps1
   ```
   This:
   - generates a strong admin token and join token and saves them to `.env` and
     `~/.meshcompute/cli.env` (both owner-only);
   - binds the coordinator to `127.0.0.1`;
   - runs `tailscale serve --bg http://127.0.0.1:8000` (it asks first);
   - prints your coordinator URL and join token.

   On Linux, if `tailscale serve` says you lack permission, run `sudo tailscale set --operator=$USER`
   once and re-run setup.
4. **Start the coordinator** and leave it running:
   ```sh
   ./scripts/start-coordinator.sh          # = uv run --env-file .env python -m coordinator.app
   ```
5. **Share the coordinator machine** with each friend: https://login.tailscale.com/admin/machines → your
   machine → **⋯** → **Share…** → invite their email. They accept the invite with their own (free)
   Tailscale account.
6. **Recommended: limit shared users to HTTPS only.** In **Access controls**, keep your own rules and add
   a grant so friends can reach port 443 of the shared machine and nothing else:
   ```json
   "grants": [
     {"src": ["autogroup:member"], "dst": ["*"],  "ip": ["*"]},
     {"src": ["autogroup:shared"], "dst": ["*"],  "ip": ["443"]}
   ]
   ```
   (If your policy still has the default `"acls": [{"action": "accept", "src": ["*"], "dst": ["*:*"]}]`,
   replace it with the grants above: `"*"` includes shared users.)
7. **Send each friend, privately** (a DM or call, not the repo or a group chat):
   - the coordinator URL, `https://<machine>.<tailnet>.ts.net`
   - the join token

## Part 2: each friend

1. Install **Tailscale**, sign in, and **accept the share invite**.
2. Install **Docker** (Docker Desktop, or OrbStack on macOS) **or Podman** (Podman Desktop), and start it.
   Either works: MeshCompute uses whichever is running. On Windows both need WSL 2.
3. Install **uv** (https://docs.astral.sh/uv/getting-started/installation/), then:
   ```sh
   git clone <the repo> MeshCompute && cd MeshCompute
   ./scripts/setup-worker.sh               # Windows: scripts\setup-worker.ps1
   ```
   This finds Docker or Podman (and offers to start the Podman VM), builds the small base runner image (language images are built when a job first needs them),
   checks Tailscale, verifies it can reach the coordinator over HTTPS, asks for the join token, and asks
   the sharing questions:
   - how many cores and how much RAM to share;
   - how many idle minutes before sharing starts;
   - whether to share only when plugged in;
   - the longest job to accept;
   - whether jobs may run a setup step that installs packages (off by default).
4. Start sharing:
   ```sh
   ./scripts/start-worker.sh               # = uv run --env-file .env mesh-agent run
   ```
   The first start prints a **pairing code** such as `4F5F-C331`. Read it to the admin.
5. Controls for the owner, at any time:
   ```sh
   uv run mesh-agent pause      # stop now: running jobs checkpoint and move to another machine
   uv run mesh-agent resume
   uv run --env-file .env mesh-agent status
   ```

## Part 3: you approve each machine

```sh
uv run mesh dashboard        # Machines tab → select the pending machine → press a → type the pairing code
# or: uv run mesh approve <node-id-prefix> --pairing-code 4F5F-C331
```
Approve only if the code matches what your friend reads to you. That proves the machine in your list is
theirs and not someone who got hold of the join token.

When everyone has joined, **close enrollment**: delete `MESH_JOIN_TOKEN` from `.env` and restart the
coordinator. Run `uv run mesh setup coordinator --rotate-join-token` when you want to invite more people.

## Checking that it's secure

| What | How to verify |
|---|---|
| Coordinator not on your LAN or the internet | `curl http://<your-LAN-IP>:8000/health` from another device fails; only the `ts.net` URL works |
| Friends can't reach your other devices | Node sharing exposes one machine. With the grant above, only port 443 |
| Tokens never travel unencrypted | HTTPS via `tailscale serve`, inside WireGuard. Agents and the CLI refuse plain `http://` to public addresses |
| Each machine has its own revocable credential | `mesh revoke <id>`: it is locked out at its next request |
| Jobs can't attack anyone | Job containers run with `--network=none`, read-only root, all capabilities dropped, a non-root user, and CPU/RAM/PID/disk/time limits |
| Who did what | `mesh audit`, or the dashboard's Security log tab: enrollments, approvals, submissions, failed logins |

Run `uv run mesh doctor` on any machine to check runtime, image, Tailscale, coordinator and credentials.

## Troubleshooting

- **`tailscale serve` fails with a certificate error:** enable MagicDNS and HTTPS Certificates (Part 1, step 2).
- **Worker says "refusing to use plain HTTP":** use the `https://…ts.net` URL, not an IP address.
- **Worker says "cannot reach":** the friend hasn't accepted the share, Tailscale is disconnected, or the
  coordinator isn't running.
- **Machine shows "runner image not built":** run `./scripts/setup-worker.sh` again (`--rebuild` forces it).
- **Machine shows "cannot measure user idle time":** this happens on Linux without X11 (`xprintidle`). Set
  `MESH_IDLE_SECONDS=0` for always-on machines.
- **Stop publishing:** `tailscale serve off`.
