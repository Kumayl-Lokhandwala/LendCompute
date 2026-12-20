# Taking MeshCompute beyond the LAN: a security plan

*Written December 2026. Check the vendors' current pricing pages before relying on the plan details below.*

## Status (December 2026)

| Phase | State |
|---|---|
| 1. Tailscale network setup | **Done, scripted:** `mesh setup coordinator` binds to 127.0.0.1 and runs `tailscale serve`. Step-by-step guide: [TAILSCALE_SETUP.md](TAILSCALE_SETUP.md) |
| 2. Transport hardening | **Done:** agents and the CLI refuse plain HTTP to public addresses; the coordinator binds to 127.0.0.1 by default and warns otherwise; audit log (`mesh audit`); pending enrollments expire after 24 h; a cap of 20 pending machines. Not done: per-IP rate limiting. Behind `tailscale serve`, every request comes from 127.0.0.1, and tokens are 256-bit random, so brute force is not practical. |
| 3. Friends submit jobs, with approval | Not started (only the admin submits) |
| 4. Signed jobs | Not started |
| 5. Sandbox hardening | Partly done: per-job disk limit, image allowlist set by each owner, setup step with network only by owner opt-in. gVisor and digest pinning remain. |

## 1. What we are protecting against

The goal: friends lend idle machines, and nobody, whether a stranger on the internet or a compromised friend, can turn the network into a tool for attacks.

| # | Threat | Today | After this plan |
|---|---|---|---|
| T1 | A stranger reaches the coordinator and submits jobs, which become code running on every friend's laptop | Only the admin token can submit. Fine on a LAN, unsafe on the open internet over HTTP. | The coordinator is never publicly reachable, uses TLS, and jobs are signed (phase 4). |
| T2 | A network attacker on café Wi-Fi sniffs tokens | Plain HTTP | Encrypted tunnel (WireGuard) plus HTTPS |
| T3 | An attacker with the join token sneaks a machine into the pool, or floods enrollment | Done: pairing-code approval, per-node secrets, a cap of 20 pending nodes | Plus: the join token works only inside the private network |
| T4 | A job abuses a friend's machine: DDoS, spam, scanning, or reaching the home network | Done: `--network=none`, read-only root, no capabilities, non-root user, PID/CPU/RAM/time limits | Plus a hardened runtime (gVisor), image pinned by digest, disk quota |
| T5 | A job tries to escape the container | Containers are not a hard boundary | gVisor on Linux. On macOS and Windows, Podman already runs jobs inside a VM, which is an extra wall. |
| T6 | A friend's account or laptop is compromised, and the attacker uses it to push work | Friends cannot submit at all | Per-user tokens, admin approval of their jobs, per-node allowlists, audit log |
| T7 | The coordinator itself is compromised, so whoever holds it controls every agent | Total compromise | Agents run only jobs signed by keys their owner pinned locally (phase 4) |
| T8 | A worker lies about results or reads job code | It can do both | Accepted for a friends' network. Optional: run each job on 2 nodes and compare results. |

The main defence against "hackers using my system for malicious activities" is already in place: jobs have no network access. A job can burn CPU, which caps and idle rules limit, but it cannot send traffic anywhere. **Never add a "let jobs use the network" option without the phase 3 approval gate.**

## 2. Why this is easier than it looks

Agents only make outbound requests to the coordinator. They never listen on a port. So:

- Only **one** machine, the coordinator, needs to be reachable.
- Friends' laptops never open any inbound port, and no one needs a public IP, port forwarding, or router changes.
- You don't need a full mesh VPN between friends. Friends only need to reach the coordinator, and should be unable to reach each other or your other devices.

## 3. Options for connecting friends

### Option A: Tailscale with node sharing (recommended to start)

- **Cost:** the Personal plan is free for non-commercial use, with 6 users and unlimited personal devices. ([pricing](https://tailscale.com/pricing), [April 2026 pricing change](https://tailscale.com/blog/pricing-v4))
- **How:** install Tailscale on the coordinator machine and **share only that one machine** with each friend's own Tailscale account (*Machines → Share*). Each friend keeps a separate tailnet and installs the Tailscale app, signed in to their own account. They can reach only the shared coordinator, not your other devices and not each other.
- **TLS:** run `tailscale serve --bg 8000` on the coordinator. It gets a real HTTPS certificate for `https://<machine>.<tailnet>.ts.net` and proxies to `127.0.0.1:8000`.
- **Run uvicorn on `--host 127.0.0.1`**, never `0.0.0.0`. Only `tailscale serve` can then reach it, and nothing on your LAN or Wi-Fi can.
- Agents use `MESH_COORDINATOR_URL=https://<machine>.<tailnet>.ts.net`.
- **Security:** WireGuard encryption, devices tied to identities, and no public exposure. You can remove a friend's share at any time, which stacks with revoking their node in MeshCompute.
- **Trade-offs:** you depend on Tailscale's hosted control plane, and it's free only for non-commercial use. Check how shared users count against the plan when you set it up.

### Option B: Headscale, the fully free and open-source version of A

- [Headscale](https://github.com/juanfont/headscale) is an open-source Tailscale control server. Friends still use the official Tailscale apps.
- **Cost:** free software, but it needs a small always-on server with a public IP. A cloud free-tier VM works, or about $4–5/month.
- **Security:** you own the control plane. Use Headscale ACLs to allow only `friend-devices → coordinator:443`. **Keep it patched**: the 0.29.x line has had security releases.
- **Trade-offs:** you have to run and update the server, and there's no node sharing, so lock things down with ACLs instead.

### Option C: NetBird, open source, hosted or self-hosted

- Hosted free tier: 5 users and 100 machines. Self-hosting is also free. ([pricing](https://netbird.io/pricing))
- Similar to Tailscale (WireGuard, identity-based access policies). Write a policy that lets friends' peers reach only the coordinator.

### Option D: Cloudflare Tunnel, if friends refuse to install a VPN app

- `cloudflared` on the coordinator makes an outbound tunnel. No ports are opened, and you get HTTPS at `mesh.yourdomain.com`. The tunnel is free, but you need a domain, roughly $10/year.
- **The coordinator becomes reachable from the internet**, so it must sit behind **Cloudflare Access**: friends log in with email or Google to use the dashboard, and agents use Access service tokens. Never expose it on bearer tokens alone.
- This has the largest attack surface of the four. Use it only together with phase 2 and phase 4.

### What not to do

- Port-forward 8000 on your router, or run uvicorn on `0.0.0.0` on a public network.
- Use plain HTTP anywhere outside your home LAN.
- Share the admin token with anyone, or commit `.env`.

**Recommendation:** start with **Option A**. If you outgrow the free plan or want no vendor dependency, move to **B** or **C**. The MeshCompute side is identical, because only `MESH_COORDINATOR_URL` changes.

## 4. Changes in MeshCompute, by phase

### Phase 1: network setup, no code changes (do this before inviting anyone)
1. Set up Option A. Run the coordinator with `--host 127.0.0.1` behind `tailscale serve`.
2. Generate fresh tokens: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
3. Send friends the join token and the coordinator URL over a private channel. Approve each machine only after the friend reads you their pairing code.
4. When everyone has joined, empty `MESH_JOIN_TOKEN` and restart the coordinator to close enrollment.

### Phase 2: transport hardening (small)
- Make the agent refuse a non-HTTPS `MESH_COORDINATOR_URL` unless the host is loopback, an RFC 1918 address or a Tailscale `100.x` address, or `MESH_ALLOW_INSECURE=1` is set.
- Make the coordinator bind to `127.0.0.1` by default, with a startup warning if it is bound to `0.0.0.0` without TLS.
- Rate-limit `/enroll` and failed authentication by client IP.
- Add an append-only `audit_log` table recording enroll, approve, revoke, submit, cancel and authentication failures, and show it in the dashboard.
- Store the node's join attempt time. Expire pending enrollments after 24 hours.

### Phase 3: friends submit jobs, with approval
For when friends should also *use* the pool, not only lend to it.
- **User accounts:** each friend gets a personal submit token, stored hashed and revocable. Every job records `submitted_by`.
- **Job approval queue:** jobs from non-admin users start as `awaiting_approval`. You see the name, resources and full source in the dashboard and click Approve or Reject. You can add per-user auto-approve once you trust someone.
- **Quotas:** set per-user limits on concurrent jobs, CPU-hours per day and maximum resources per job.
- **Per-node allowlists:** a worker's owner sets `MESH_ALLOWED_SUBMITTERS=alice,bob` and the agent refuses other submitters' jobs. The coordinator passes `submitted_by` along with the job.
- Results are visible only to the submitter and the admin.

### Phase 4: end-to-end signed jobs (defends against a compromised coordinator)
- Each submitter has an Ed25519 key pair. The CLI and dashboard sign `{job_id, operation, source_sha256, resources, submitted_by, expires_at}`.
- Each **agent's owner** pins trusted public keys locally (`~/.meshcompute/trusted_keys`). The agent checks the signature and expiry, and checks that the hash matches the source, before running anything. A job that fails any check is rejected and reported.
- After this, even full control of the coordinator or the admin token cannot run code on a friend's machine without a key that friend chose to trust.

### Phase 5: sandbox hardening
- Pin the runner image by digest (`python@sha256:...`) and have agents check it before running.
- On Linux workers, use `--runtime=runsc` (gVisor) when it's available, which gives a user-space kernel between the job and the host.
- Give `/tmp` a size quota. That's already 64 MB. Keep the output cap.
- Use rootless Podman everywhere. On macOS and Windows, keep the Podman VM small (for example 2 CPUs, 4 GB) so even an escaped job is confined to it.
- Keep Podman and Tailscale updated, and show a warning in the agent if their versions are old.

## 5. Ongoing practices
- Review the dashboard regularly. Revoke machines you don't recognise or that have been silent for months.
- Rotate the admin token if it ever leaves your machine. Rotate the join token after each round of invitations.
- Back up `meshcompute.db`. It holds node secret hashes, so keep it private.
- Treat the coordinator machine as sensitive: enable disk encryption and use a strong login password.
