from datetime import timedelta

import pytest

from app.config import get_settings
from app.models import BotWorker, utcnow

BASE = "/api/bots"
WORKER = {"worker_id": "vm-1"}
TASK = {"room": "email", "title": "Follow up", "instructions": "Draft a reply"}
WORKER_KEY = "test-worker-key"


@pytest.fixture(autouse=True)
def worker_key(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "worker_api_key", WORKER_KEY)
    client.headers["X-Worker-Key"] = WORKER_KEY


def register(client, worker=WORKER, **fields):
    return client.post(
        f"{BASE}/worker/heartbeat",
        json={**worker, "name": "Freight VM", "host": "freight-vm", **fields},
    )


def test_heartbeat_state_and_auth(client, db):
    assert client.get(f"{BASE}/state").json() == {
        "workers": [],
        "tasks": [],
        "logs": [],
    }
    assert client.post(f"{BASE}/worker/claim", json=WORKER).status_code == 404
    assert register(client, screenshot_b64="nope").status_code == 422
    assert register(client, screenshot_b64="/9j//9k=").json() == {"paused": False}
    view = client.get(f"{BASE}/state").json()["workers"][0]
    assert (view["id"], view["status"], view["room"], view["host"]) == (
        "vm-1",
        "online",
        "idle",
        "freight-vm",
    )
    assert view["screenshot_b64"] == "/9j//9k="
    assert view["screenshot_at"]
    compact = client.get(f"{BASE}/state?thumbnails=false").json()
    assert compact["workers"][0]["screenshot_b64"] is None
    db.get(BotWorker, "vm-1").last_heartbeat_at = utcnow() - timedelta(seconds=46)
    db.commit()
    assert client.get(f"{BASE}/state").json()["workers"][0]["status"] == "offline"
    assert db.get(BotWorker, "vm-1").status == "online"
    client.cookies.clear()
    assert client.get(f"{BASE}/state").status_code == 401
    assert client.post(f"{BASE}/tasks", json=TASK).status_code == 401


def test_task_approval_flow(client):
    register(client)
    other = {"worker_id": "vm-2"}
    register(client, other)
    assert client.post(f"{BASE}/worker/claim", json=WORKER).json() == {"task": None}
    assert (
        client.post(f"{BASE}/tasks", json={**TASK, "room": "idle"}).status_code == 422
    )
    create = client.post(f"{BASE}/tasks", json=TASK)
    assert create.status_code == 201
    task = create.json()
    assert task["status"] == "queued"
    assert task["requires_approval"] is True
    path = f"{BASE}/tasks/{task['id']}"
    update = f"{BASE}/worker/tasks/{task['id']}/update"
    assert client.post(f"{path}/approve").status_code == 409
    claimed = client.post(f"{BASE}/worker/claim", json=WORKER).json()["task"]
    assert (claimed["id"], claimed["worker_id"], claimed["status"]) == (
        task["id"],
        "vm-1",
        "running",
    )
    assert claimed["started_at"]
    worker = client.get(f"{BASE}/state").json()["workers"][0]
    assert (worker["room"], worker["status"], worker["current_task_id"]) == (
        "email",
        "working",
        task["id"],
    )
    assert client.post(update, json={**other, "status": "failed"}).status_code == 403
    assert (
        client.post(
            update,
            json={**WORKER, "status": "completed", "draft_preview": "Not approved"},
        ).status_code
        == 409
    )
    assert (
        client.post(update, json={**WORKER, "status": "awaiting_approval"}).status_code
        == 409
    )
    staged = client.post(
        update,
        json={
            **WORKER,
            "status": "awaiting_approval",
            "draft_preview": "Sample draft",
            "log_message": "Draft ready",
        },
    ).json()
    assert staged["status"] == "awaiting_approval"
    assert staged["draft_preview"] == "Sample draft"
    assert (
        client.get(f"{BASE}/state").json()["workers"][0]["status"] == "waiting_approval"
    )
    assert client.post(f"{path}/approve").json()["status"] == "approved"
    assert client.post(f"{BASE}/worker/claim", json=other).json() == {"task": None}
    client.post(f"{BASE}/tasks", json=TASK)
    assert (
        client.post(f"{BASE}/worker/claim", json=WORKER).json()["task"]["id"]
        == task["id"]
    )
    finished = client.post(
        update, json={**WORKER, "status": "completed", "result_summary": "Simulated"}
    ).json()
    assert finished["status"] == "completed"
    assert finished["result_summary"] == "Simulated"
    assert finished["completed_at"]
    assert (
        client.post(update, json={**WORKER, "status": "completed"}).status_code == 409
    )
    assert client.get(f"{BASE}/state").json()["logs"][0]["message"] == "Draft ready"


def test_claim_returns_same_running_task_on_retry(client):
    register(client)
    first_id = client.post(f"{BASE}/tasks", json=TASK).json()["id"]
    second_id = client.post(f"{BASE}/tasks", json=TASK).json()["id"]
    claim_path = f"{BASE}/worker/claim"
    first_claim = client.post(claim_path, json=WORKER).json()["task"]
    assert first_claim["id"] == first_id
    assert first_claim["status"] == "running"
    assert first_claim["worker_id"] == WORKER["worker_id"]
    assert client.post(claim_path, json=WORKER).json() == {"task": first_claim}

    worker_path = f"{BASE}/workers/{WORKER['worker_id']}"
    assert client.post(f"{worker_path}/pause").json() == {"paused": True}
    assert client.post(claim_path, json=WORKER).json() == {"task": None}
    assert client.post(f"{worker_path}/resume").json() == {"paused": False}
    assert client.post(claim_path, json=WORKER).json() == {"task": first_claim}
    tasks = {task["id"]: task for task in client.get(f"{BASE}/state").json()["tasks"]}
    assert tasks[second_id]["status"] == "queued"


def test_pause_resume_reject_and_log(client):
    register(client)
    path = f"{BASE}/workers/vm-1"
    assert client.post(f"{path}/pause").json() == {"paused": True}
    assert register(client).json() == {"paused": True}
    task = client.post(f"{BASE}/tasks", json=TASK).json()
    assert client.post(f"{BASE}/worker/claim", json=WORKER).json() == {"task": None}
    assert (
        client.post(f"{BASE}/tasks/{task['id']}/reject").json()["status"] == "cancelled"
    )
    assert client.post(f"{path}/resume").json() == {"paused": False}
    task = client.post(f"{BASE}/tasks", json=TASK).json()
    assert (
        client.post(f"{BASE}/worker/claim", json=WORKER).json()["task"]["id"]
        == task["id"]
    )
    client.post(
        f"{BASE}/worker/tasks/{task['id']}/update",
        json={
            **WORKER,
            "status": "awaiting_approval",
            "draft_preview": "Mock draft",
        },
    )
    assert client.post(f"{BASE}/tasks/{task['id']}/reject").json()["completed_at"]
    register(client)
    assert client.get(f"{BASE}/state").json()["workers"][0]["room"] == "idle"
    log = client.post(f"{BASE}/worker/logs", json={**WORKER, "message": "Worker ready"})
    assert log.status_code == 201
    assert log.json()["worker_id"] == "vm-1"


def test_worker_key(client, monkeypatch):
    settings = get_settings()
    heartbeat = f"{BASE}/worker/heartbeat"
    payload = {**WORKER, "name": "VM"}
    monkeypatch.setattr(settings, "env", "development")
    for unset in (None, ""):
        monkeypatch.setattr(settings, "worker_api_key", unset)
        response = client.post(heartbeat, json=payload)
        assert response.status_code == 503
        assert response.json() == {"detail": "Worker API key not configured"}
    monkeypatch.setattr(settings, "worker_api_key", WORKER_KEY)
    del client.headers["X-Worker-Key"]
    assert client.post(heartbeat, json=payload).status_code == 401
    assert (
        client.post(
            heartbeat, json=payload, headers={"X-Worker-Key": "wrong"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            heartbeat, json=payload, headers={"X-Worker-Key": WORKER_KEY}
        ).status_code
        == 200
    )
