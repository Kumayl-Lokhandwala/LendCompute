import hashlib
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from coordinator.app import main

JOIN = {"Authorization": "Bearer join-token"}
BUNDLE = b"fake bundle bytes"
BUNDLE_SHA = hashlib.sha256(BUNDLE).hexdigest()


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TOKEN", "test-token")
    monkeypatch.setattr(main, "JOIN_TOKEN", "join-token")
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "test.sqlite3")
    monkeypatch.setattr(main, "DATA_DIR", tmp_path / "data")
    client = TestClient(main.app)
    headers = {"Authorization": "Bearer test-token"}
    assert client.put(f"/api/v1/bundles/{BUNDLE_SHA}", content=BUNDLE, headers=headers).status_code == 200
    return client, headers


class Worker:
    """Test double for an enrolled agent."""

    def __init__(self, client, data, secret):
        self.client, self.data, self.secret = client, data, secret
        self.id = data["node_id"]
        self.headers = {"Authorization": f"Bearer {secret}"}
        self.params = {"node_id": self.id}

    def heartbeat(self, **changes):
        self.data.update(changes)
        return self.client.post(f"/api/v1/nodes/{self.id}/heartbeat", json=self.data, headers=self.headers)

    def claim(self):
        return self.client.get(f"/api/v1/nodes/{self.id}/jobs/next", headers=self.headers)

    def report(self, job_id, **body):
        return self.client.post(f"/api/v1/jobs/{job_id}/result", headers=self.headers, params=self.params, json=body)

    def get(self, job_id, what):
        return self.client.get(f"/api/v1/jobs/{job_id}/{what}", headers=self.headers, params=self.params)

    def post(self, job_id, what, content):
        return self.client.post(f"/api/v1/jobs/{job_id}/{what}", headers=self.headers, params=self.params,
                                content=content)


ALL_LANGUAGES = ["python", "node", "go", "rust", "java", "c"]


def enroll_node(client, headers, cores=4, memory=8_000_000_000, cpu=5.0, hostname="worker", approve=True, **extra):
    data = {
        "node_id": str(uuid.uuid4()), "hostname": hostname, "operating_system": "test",
        "cpu_logical_cores": cores, "total_ram_bytes": memory, "available_ram_bytes": memory,
        "cpu_utilization_percent": cpu, "architecture": "test", "container_runtime": "podman",
        "max_job_seconds": 86400, "allowed_images": ["lendcompute/runner:0.3"], "languages": ALL_LANGUAGES,
        **extra,
    }
    response = client.post("/api/v1/nodes/enroll", json=data, headers=JOIN)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["approval"] == "pending"
    if approve:
        code = {"pairing_code": body["pairing_code"]}
        response = client.post(f"/api/v1/nodes/{data['node_id']}/approve", headers=headers, json=code)
        assert response.status_code == 200, response.text
    worker = Worker(client, data, body["node_secret"])
    worker.heartbeat(accepting_jobs=True)
    return worker


def submit(client, headers, name="demo", cores=1, memory=1024, **extra):
    body = {"name": name, "required_cpu_cores": cores, "required_memory_bytes": memory,
            "bundle_sha256": BUNDLE_SHA, "command": ["python", "main.py"], **extra}
    response = client.post("/api/v1/jobs", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def get_job(client, headers, job_id):
    return client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()


def expire_lease(job_id):
    past = (main.now() - timedelta(seconds=1)).isoformat()
    with main.connection() as db:
        db.execute("UPDATE jobs SET lease_expires_at=? WHERE job_id=?", (past, job_id))


def go_silent(worker):
    """Simulate a laptop that was closed: no heartbeats for longer than the offline window."""
    past = (main.now() - timedelta(seconds=main.LEASE_SECONDS + 1)).isoformat()
    with main.connection() as db:
        db.execute("UPDATE nodes SET last_heartbeat=? WHERE node_id=?", (past, worker.id))


def test_health():
    assert TestClient(main.app).get("/health").json()["status"] == "ok"


def test_html_dashboard_is_gone():
    assert TestClient(main.app).get("/").status_code == 404


# ---------------------------------------------------------------- bundles and job validation

def test_bundle_upload_is_verified_and_deduplicated(api):
    client, headers = api
    assert client.head(f"/api/v1/bundles/{BUNDLE_SHA}", headers=headers).status_code == 200
    other = hashlib.sha256(b"other").hexdigest()
    assert client.head(f"/api/v1/bundles/{other}", headers=headers).status_code == 404
    assert client.put(f"/api/v1/bundles/{other}", content=b"not other", headers=headers).status_code == 400
    assert client.put(f"/api/v1/bundles/{BUNDLE_SHA}", content=BUNDLE).status_code == 401


def test_bundle_size_limit(api, monkeypatch):
    client, headers = api
    monkeypatch.setattr(main, "MAX_BUNDLE_BYTES", 10)
    data = b"x" * 11
    response = client.put(f"/api/v1/bundles/{hashlib.sha256(data).hexdigest()}", content=data, headers=headers)
    assert response.status_code == 413


def test_job_requires_uploaded_bundle(api):
    client, headers = api
    response = client.post("/api/v1/jobs", headers=headers, json={
        "name": "x", "bundle_sha256": "0" * 64, "command": ["true"]})
    assert response.status_code == 422


@pytest.mark.parametrize("bad", [
    {"requirements": "../etc/passwd"}, {"requirements": "/abs/requirements.txt"},
    {"env": {"PATH": "/evil"}}, {"env": {"LEND_OUTPUT_DIR": "/"}}, {"env": {"LD_PRELOAD": "x.so"}},
    {"image": "bad image name"}, {"command": []}, {"timeout_seconds": 8 * 86400},
])
def test_job_request_validation(api, bad):
    client, headers = api
    body = {"name": "x", "bundle_sha256": BUNDLE_SHA, "command": ["python", "main.py"], **bad}
    assert client.post("/api/v1/jobs", headers=headers, json=body).status_code == 422


# ---------------------------------------------------------------- scheduling

def test_job_schedules_to_lowest_cpu_eligible_node(api):
    client, headers = api
    enroll_node(client, headers, cores=8, memory=12_000, cpu=80, hostname="busy")
    idle = enroll_node(client, headers, cores=4, memory=4_000, cpu=10, hostname="idle")
    job = submit(client, headers, cores=2, memory=2_000)
    assert job["status"] == "scheduled"
    assert job["node_id"] == idle.id
    assert job["node_hostname"] == "idle"


def test_job_queues_when_no_node_has_resources(api):
    client, headers = api
    job = submit(client, headers, name="large", cores=100)
    assert job["status"] == "queued"
    assert job["node_id"] is None


def test_capabilities_gate_scheduling(api):
    client, headers = api
    no_runtime = enroll_node(client, headers, hostname="no-runtime", container_runtime=None)
    short = enroll_node(client, headers, hostname="short-jobs", max_job_seconds=600)
    job = submit(client, headers, timeout_seconds=3600)
    assert job["status"] == "queued"
    setup_job = submit(client, headers, name="needs-setup", requirements="requirements.txt", timeout_seconds=60)
    assert setup_job["status"] == "queued", "short-jobs does not allow setup steps"
    image_job = submit(client, headers, name="node-image", image="node:22-slim", timeout_seconds=60)
    assert image_job["status"] == "queued"
    short.heartbeat(allow_setup=True, allowed_images=["lendcompute/runner:0.3", "node:22-slim"], languages=ALL_LANGUAGES)
    assert get_job(client, headers, setup_job["job_id"])["node_id"] == short.id
    assert no_runtime.claim().json() is None


def test_queued_job_is_assigned_when_a_node_joins(api):
    client, headers = api
    job = submit(client, headers)
    worker = enroll_node(client, headers)
    assert get_job(client, headers, job["job_id"])["node_id"] == worker.id
    assert worker.claim().json()["job_id"] == job["job_id"]


def test_machine_runs_as_many_jobs_as_fit_and_queue_drains(api):
    client, headers = api
    worker = enroll_node(client, headers, cores=8, memory=8_000, shared_cpu_cores=4, shared_memory_bytes=4_000)
    jobs = [submit(client, headers, name=f"j{i}", cores=1, memory=1_000) for i in range(5)]
    assert [job["status"] for job in jobs] == ["scheduled"] * 4 + ["queued"]
    claimed = [worker.claim().json()["job_id"] for _ in range(4)]
    assert worker.claim().json() is None
    assert worker.heartbeat(current_job_ids=claimed).json()["abort_job_ids"] == []
    worker.report(claimed[0], exit_code=0)
    assert get_job(client, headers, jobs[4]["job_id"])["status"] == "scheduled"


def test_memory_reservations_limit_packing(api):
    client, headers = api
    enroll_node(client, headers, cores=8, memory=8_000, shared_memory_bytes=3_000)
    assert submit(client, headers, cores=1, memory=2_000)["status"] == "scheduled"
    assert submit(client, headers, cores=1, memory=2_000)["status"] == "queued"
    assert submit(client, headers, cores=1, memory=1_000)["status"] == "scheduled"


def test_jobs_spread_to_the_emptiest_machine(api):
    client, headers = api
    a = enroll_node(client, headers, hostname="a", cores=4, cpu=1)
    b = enroll_node(client, headers, hostname="b", cores=4, cpu=50)
    placed = [submit(client, headers, name=f"j{i}")["node_id"] for i in range(4)]
    assert sorted(placed) == sorted([a.id, a.id, b.id, b.id])


def test_owner_share_caps_limit_scheduling(api):
    client, headers = api
    enroll_node(client, headers, cores=16, memory=64_000, shared_cpu_cores=2, shared_memory_bytes=1_000)
    assert submit(client, headers, cores=4, memory=500)["status"] == "queued"
    assert submit(client, headers, cores=1, memory=5_000)["status"] == "queued"
    assert submit(client, headers, cores=2, memory=1_000)["status"] == "scheduled"


def test_node_not_accepting_jobs_is_skipped_and_its_assignment_returned(api):
    client, headers = api
    laptop = enroll_node(client, headers, hostname="laptop")
    job = submit(client, headers)
    assert job["node_id"] == laptop.id
    laptop.heartbeat(accepting_jobs=False, availability_reason="owner active")
    assert get_job(client, headers, job["job_id"])["status"] == "queued"
    desktop = enroll_node(client, headers, hostname="desktop")
    assert get_job(client, headers, job["job_id"])["node_id"] == desktop.id


def test_group_listing_in_index_order(api):
    client, headers = api
    group = str(uuid.uuid4())
    for index in (2, 0, 1):
        submit(client, headers, name=f"item{index}", group_id=group, group_index=index, input={"i": index})
    listed = client.get("/api/v1/jobs", headers=headers, params={"group_id": group}).json()
    assert [job["group_index"] for job in listed] == [0, 1, 2]


# ---------------------------------------------------------------- job files, logs and results

def test_full_job_lifecycle_with_files_and_logs(api):
    client, headers = api
    worker = enroll_node(client, headers)
    job = submit(client, headers, input={"lr": 0.1}, env={"EPOCHS": "3"})
    claimed = worker.claim().json()
    assert claimed["input"] == {"lr": 0.1} and claimed["env"] == {"EPOCHS": "3"}
    assert "input" not in get_job(client, headers, job["job_id"])
    assert worker.get(job["job_id"], "bundle").content == BUNDLE
    assert worker.post(job["job_id"], "logs", b"epoch 1 loss 2.0\n").status_code == 204
    logs = client.get(f"/api/v1/jobs/{job['job_id']}/logs", headers=headers)
    assert "attempt 1 on worker" in logs.text and "epoch 1 loss 2.0" in logs.text
    assert logs.headers["X-Job-Status"] == "running"
    tail = client.get(f"/api/v1/jobs/{job['job_id']}/logs", headers=headers,
                      params={"offset": int(logs.headers["X-Log-Size"]) - 6})
    assert tail.text == logs.text[-6:]
    assert worker.post(job["job_id"], "output", b"output-archive").status_code == 200
    done = worker.report(job["job_id"], exit_code=0, result="loss 0.1").json()
    assert done["status"] == "completed" and done["output_size"] == len(b"output-archive")
    assert client.get(f"/api/v1/jobs/{job['job_id']}/output", headers=headers).content == b"output-archive"
    # After completion the node can no longer touch the job's files.
    assert worker.get(job["job_id"], "bundle").status_code == 409


def test_nonzero_exit_marks_failed(api):
    client, headers = api
    worker = enroll_node(client, headers)
    job = submit(client, headers)
    worker.claim()
    done = worker.report(job["job_id"], exit_code=3, result="Traceback", error="exited with code 3").json()
    assert done["status"] == "failed" and done["exit_code"] == 3


def test_job_files_are_private_to_the_assigned_node(api):
    client, headers = api
    alice = enroll_node(client, headers, hostname="alice", cpu=1)
    bob = enroll_node(client, headers, hostname="bob", cpu=50)
    job = submit(client, headers)
    alice.claim()
    assert bob.get(job["job_id"], "bundle").status_code == 409
    assert bob.post(job["job_id"], "logs", b"spoof").status_code == 409
    assert client.get(f"/api/v1/jobs/{job['job_id']}/output").status_code == 401


def test_checkpoint_follows_the_job_to_the_next_machine(api):
    client, headers = api
    first = enroll_node(client, headers, hostname="first", cpu=1)
    job = submit(client, headers)
    first.claim()
    assert first.post(job["job_id"], "checkpoint", b"step-500-weights").status_code == 200
    first.heartbeat(accepting_jobs=False, current_job_ids=[job["job_id"]])
    assert first.report(job["job_id"], preempted=True).json()["status"] == "queued"
    second = enroll_node(client, headers, hostname="second", cpu=2)
    claimed = second.claim().json()
    assert claimed["job_id"] == job["job_id"]
    assert claimed["checkpoint_sha256"] == hashlib.sha256(b"step-500-weights").hexdigest()
    assert second.get(job["job_id"], "checkpoint").content == b"step-500-weights"
    assert client.get(f"/api/v1/jobs/{job['job_id']}/checkpoint", headers=headers).content == b"step-500-weights"
    assert "stopped on the worker" in client.get(f"/api/v1/jobs/{job['job_id']}/logs", headers=headers).text


def test_log_size_cap(api, monkeypatch):
    client, headers = api
    monkeypatch.setattr(main, "MAX_LOG_BYTES", 200)
    worker = enroll_node(client, headers)
    job = submit(client, headers)
    worker.claim()
    for _ in range(5):
        worker.post(job["job_id"], "logs", b"x" * 100)
    text = client.get(f"/api/v1/jobs/{job['job_id']}/logs", headers=headers).text
    assert "log limit reached" in text and len(text) < 300


# ---------------------------------------------------------------- recovery (leases)

def test_heartbeats_renew_lease_while_job_runs(api):
    client, headers = api
    worker = enroll_node(client, headers)
    job = submit(client, headers)
    worker.claim()
    expire_lease(job["job_id"])
    assert worker.heartbeat(current_job_ids=[job["job_id"]]).json()["abort_job_ids"] == []
    assert get_job(client, headers, job["job_id"])["status"] == "running"


def test_expired_lease_moves_job_to_another_node(api):
    client, headers = api
    lost = enroll_node(client, headers, cpu=1, hostname="lost")
    job = submit(client, headers)
    assert lost.claim().json()["job_id"] == job["job_id"]
    go_silent(lost)
    expire_lease(job["job_id"])
    healthy = enroll_node(client, headers, cpu=50, hostname="healthy")
    recovered = get_job(client, headers, job["job_id"])
    assert (recovered["status"], recovered["node_id"], recovered["attempts"]) == ("scheduled", healthy.id, 1)
    assert lost.report(job["job_id"], exit_code=0).status_code == 409
    assert lost.heartbeat(current_job_ids=[job["job_id"]]).json()["abort_job_ids"] == [job["job_id"]]


def test_job_fails_after_max_attempts(api):
    client, headers = api
    worker = enroll_node(client, headers)
    job = submit(client, headers)
    for _ in range(main.MAX_ATTEMPTS):
        assert worker.claim().json()["job_id"] == job["job_id"]
        expire_lease(job["job_id"])
        client.get("/api/v1/jobs", headers=headers)
    final = get_job(client, headers, job["job_id"])
    assert final["status"] == "failed" and "Lost contact" in final["error"]


def test_agent_restart_requeues_job_it_no_longer_runs(api):
    client, headers = api
    worker = enroll_node(client, headers)
    job = submit(client, headers)
    worker.claim()
    worker.heartbeat(current_job_ids=[])
    assert get_job(client, headers, job["job_id"])["status"] == "scheduled"
    assert worker.claim().json()["attempts"] == 2


def test_cancel_running_job_aborts_it_on_the_worker(api):
    client, headers = api
    worker = enroll_node(client, headers)
    job = submit(client, headers)
    worker.claim()
    assert client.post(f"/api/v1/jobs/{job['job_id']}/cancel", headers=headers).json()["status"] == "cancelled"
    assert worker.heartbeat(current_job_ids=[job["job_id"]]).json()["abort_job_ids"] == [job["job_id"]]
    assert worker.report(job["job_id"], exit_code=0).status_code == 409
    assert client.post(f"/api/v1/jobs/{job['job_id']}/cancel", headers=headers).status_code == 409


# ---------------------------------------------------------------- approval, credentials, audit

def test_join_token_grants_no_admin_access(api):
    client, _ = api
    assert client.get("/api/v1/nodes", headers=JOIN).status_code == 401
    assert client.post("/api/v1/jobs", headers=JOIN, json={
        "name": "x", "bundle_sha256": BUNDLE_SHA, "command": ["true"]}).status_code == 401
    assert client.head(f"/api/v1/bundles/{BUNDLE_SHA}", headers=JOIN).status_code == 401


def test_enrollment_closed_without_join_token(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(main, "JOIN_TOKEN", "")
    data = {"node_id": str(uuid.uuid4()), "hostname": "x", "operating_system": "t", "cpu_logical_cores": 1,
            "total_ram_bytes": 1, "available_ram_bytes": 1, "cpu_utilization_percent": 0, "architecture": "t"}
    assert client.post("/api/v1/nodes/enroll", json=data, headers=JOIN).status_code == 503


def test_pending_node_receives_no_work_until_approved(api):
    client, headers = api
    worker = enroll_node(client, headers, approve=False)
    job = submit(client, headers)
    assert job["status"] == "queued"
    assert worker.heartbeat().json()["approval"] == "pending"
    assert worker.claim().status_code == 403
    listed = client.get(f"/api/v1/nodes/{worker.id}", headers=headers).json()
    assert "secret_hash" not in listed
    client.post(f"/api/v1/nodes/{worker.id}/approve", headers=headers,
                json={"pairing_code": main.pairing_code_for(worker.secret).lower()})
    assert worker.claim().json()["job_id"] == job["job_id"]


def test_api_never_reveals_pairing_code_and_checks_it_server_side(api):
    client, headers = api
    worker = enroll_node(client, headers, approve=False)
    code = main.pairing_code_for(worker.secret)
    for path in ("/api/v1/nodes", f"/api/v1/nodes/{worker.id}", "/api/v1/audit"):
        assert code not in client.get(path, headers=headers).text
    url = f"/api/v1/nodes/{worker.id}/approve"
    assert client.post(url, headers=headers).status_code == 422
    assert client.post(url, headers=headers, json={"pairing_code": "0000-0000"}).status_code == 403
    assert client.get(f"/api/v1/nodes/{worker.id}", headers=headers).json()["approval"] == "pending"
    assert client.post(url, headers=JOIN, json={"pairing_code": code}).status_code == 401
    assert client.post(url, headers=headers, json={"pairing_code": code.replace("-", " ")}).status_code == 200
    assert client.post(url, headers=headers, json={"pairing_code": code}).status_code == 409


def test_repeated_wrong_pairing_codes_reject_the_enrollment(api):
    client, headers = api
    worker = enroll_node(client, headers, approve=False)
    url = f"/api/v1/nodes/{worker.id}/approve"
    for _ in range(main.MAX_PAIRING_FAILURES):
        assert client.post(url, headers=headers, json={"pairing_code": "ZZZZ-ZZZZ"}).status_code == 403
    assert client.get(f"/api/v1/nodes/{worker.id}", headers=headers).json()["approval"] == "revoked"
    good = {"pairing_code": main.pairing_code_for(worker.secret)}
    assert client.post(url, headers=headers, json=good).status_code == 409


def test_stale_pending_enrollments_expire(api):
    client, headers = api
    worker = enroll_node(client, headers, approve=False)
    old = (main.now() - main.PENDING_EXPIRY - timedelta(minutes=1)).isoformat()
    with main.connection() as db:
        db.execute("UPDATE nodes SET enrolled_at=? WHERE node_id=?", (old, worker.id))
    assert client.get("/api/v1/nodes", headers=headers).json() == []


def test_node_credentials_are_per_node(api):
    client, headers = api
    alice = enroll_node(client, headers, hostname="alice")
    bob = enroll_node(client, headers, hostname="bob")
    job = submit(client, headers)
    target, other = (alice, bob) if job["node_id"] == alice.id else (bob, alice)
    assert client.get(f"/api/v1/nodes/{target.id}/jobs/next", headers=other.headers).status_code == 401
    assert client.get(f"/api/v1/nodes/{target.id}/jobs/next", headers=headers).status_code == 401


def test_revoked_node_is_locked_out_and_its_job_requeued(api):
    client, headers = api
    worker = enroll_node(client, headers)
    job = submit(client, headers)
    worker.claim()
    assert client.post(f"/api/v1/nodes/{worker.id}/revoke", headers=headers).json()["approval"] == "revoked"
    assert worker.heartbeat().status_code == 403
    assert worker.report(job["job_id"], exit_code=0).status_code == 403
    assert get_job(client, headers, job["job_id"])["status"] == "queued"


def test_audit_log_records_security_events(api):
    client, headers = api
    worker = enroll_node(client, headers)
    submit(client, headers)
    client.get("/api/v1/nodes", headers={"Authorization": "Bearer wrong"})
    client.post(f"/api/v1/nodes/{worker.id}/revoke", headers=headers)
    actions = [entry["action"] for entry in client.get("/api/v1/audit", headers=headers).json()]
    for expected in ("enroll", "approve", "submit", "auth_failed", "revoke"):
        assert expected in actions


def test_queued_jobs_explain_why_they_are_waiting(api):
    client, headers = api
    job = submit(client, headers, cores=1)
    assert get_job(client, headers, job["job_id"])["waiting_reason"] == "no approved machines yet"
    enroll_node(client, headers, hostname="edith", cores=12, memory=16 * 1024**3, max_job_seconds=3 * 3600,
                allow_setup=False)
    long_job = submit(client, headers, timeout_seconds=6 * 3600)
    reason = get_job(client, headers, long_job["job_id"])["waiting_reason"]
    assert "edith: accepts jobs up to 3h, job asks for 6h" in reason
    setup_job = submit(client, headers, requirements="requirements.txt")
    assert "LEND_ALLOW_SETUP" in get_job(client, headers, setup_job["job_id"])["waiting_reason"]
    listed = {j["job_id"]: j for j in client.get("/api/v1/jobs", headers=headers).json()}
    assert listed[long_job["job_id"]]["waiting_reason"] == reason


def test_waiting_reason_reports_temporary_unavailability(api):
    client, headers = api
    worker = enroll_node(client, headers, hostname="box", cores=4)
    worker.heartbeat(accepting_jobs=False, availability_reason="CPU busy (34%)")
    job = submit(client, headers)
    assert get_job(client, headers, job["job_id"])["waiting_reason"] == "box: not sharing right now: CPU busy (34%)"
    assert submit(client, headers, cores=2) is not None
    worker.heartbeat(accepting_jobs=True)
    assert get_job(client, headers, job["job_id"])["status"] == "scheduled"
    assert get_job(client, headers, job["job_id"])["waiting_reason"] is None


def test_jobs_go_only_to_machines_offering_their_languages(api):
    client, headers = api
    python_only = enroll_node(client, headers, hostname="py-box", languages=["python"])
    job = submit(client, headers, name="bench", command=["node", "bench.js"], languages=["node"])
    assert job["status"] == "queued" and job["languages"] == ["node"]
    assert "doesn't offer node" in job["waiting_reason"]
    assert python_only.claim().json() is None
    polyglot = enroll_node(client, headers, hostname="all-langs")
    assert get_job(client, headers, job["job_id"])["node_id"] == polyglot.id
    assert polyglot.claim().json()["languages"] == ["node"]


def test_old_workers_without_languages_get_only_language_free_jobs(api):
    client, headers = api
    old = enroll_node(client, headers, hostname="old-agent", languages=[])
    plain = submit(client, headers, name="shell", command=["sh", "-c", "echo hi"])
    assert get_job(client, headers, plain["job_id"])["node_id"] == old.id
    needs_python = submit(client, headers, name="py", languages=["python"])
    assert "update its LendCompute" in get_job(client, headers, needs_python["job_id"])["waiting_reason"]


def test_job_languages_are_validated_and_normalised(api):
    client, headers = api
    body = {"name": "x", "bundle_sha256": BUNDLE_SHA, "command": ["true"]}
    bad = client.post("/api/v1/jobs", headers=headers, json={**body, "languages": ["cobol"]})
    assert bad.status_code == 422 and "unknown language" in bad.text
    both = client.post("/api/v1/jobs", headers=headers, json={**body, "languages": ["node"], "image": "node:22"})
    assert both.status_code == 422 and "either image or languages" in both.text
    ordered = submit(client, headers, name="mix", languages=["c", "python"])
    assert ordered["languages"] == ["python", "c"]
    with_requirements = submit(client, headers, name="req", languages=["node"], requirements="requirements.txt")
    assert with_requirements["languages"] == ["python", "node"], "pip needs Python"


def test_dependency_installs_need_setup_permission_and_their_language(api):
    client, headers = api
    no_setup = enroll_node(client, headers, hostname="no-setup")
    job = submit(client, headers, name="npm-app", command=["python", "x.py"], languages=["python"], install=["node"])
    assert job["install"] == ["node"] and job["languages"] == ["python", "node"]
    assert "LEND_ALLOW_SETUP" in job["waiting_reason"]
    assert no_setup.claim().json() is None
    allows = enroll_node(client, headers, hostname="allows-setup", allow_setup=True)
    assert get_job(client, headers, job["job_id"])["node_id"] == allows.id
    bad = client.post("/api/v1/jobs", headers=headers, json={"name": "x", "bundle_sha256": BUNDLE_SHA,
                                                            "command": ["true"], "install": ["maven"]})
    assert bad.status_code == 422
