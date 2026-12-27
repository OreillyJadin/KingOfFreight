import base64
import binascii
import hmac
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
)
from sqlalchemy import case, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, defer

from app.auth import require_broker
from app.config import get_settings
from app.db import get_db
from app.models import BotLog, BotTask, BotWorker, utcnow

Room = Literal["email", "truckstop", "kof"]
WorkerId = Annotated[
    str,
    StringConstraints(
        min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$"
    ),
]
Body = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)
]
FINAL = ("completed", "failed", "cancelled")


class TaskInput(BaseModel):
    room: Room
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ]
    instructions: Body
    requires_approval: bool = True
    payload_json: str | None = Field(default=None, max_length=16000)


class WorkerInput(BaseModel):
    worker_id: WorkerId


class Heartbeat(WorkerInput):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    host: str | None = Field(default=None, max_length=255)
    current_action: str | None = Field(default=None, max_length=255)
    vnc_url: HttpUrl | None = None
    screenshot_b64: str | None = Field(default=None, max_length=180000)

    @field_validator("screenshot_b64")
    @classmethod
    def jpeg_only(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                data = base64.b64decode(value, validate=True)
            except (ValueError, binascii.Error):
                raise ValueError("Expected a base64 JPEG") from None
            if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
                raise ValueError("Expected a base64 JPEG")
        return value


class LogInput(WorkerInput):
    task_id: int | None = None
    level: Literal["info", "warning", "error"] = "info"
    message: Body


class TaskUpdate(WorkerInput):
    status: Literal["awaiting_approval", "completed", "failed"]
    draft_preview: Body | None = None
    result_summary: Body | None = None
    error_message: Body | None = None
    log_message: Body | None = None


class BotView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    created_at: datetime

    @field_validator(
        "created_at",
        "started_at",
        "completed_at",
        "last_heartbeat_at",
        "screenshot_at",
        check_fields=False,
    )
    @classmethod
    def as_utc(cls, value: datetime | None) -> datetime | None:
        return (
            value.replace(tzinfo=timezone.utc) if value and not value.tzinfo else value
        )


class TaskView(BotView):
    id: int
    room: Room
    title: str
    instructions: str
    payload_json: str | None
    status: str
    requires_approval: bool
    worker_id: str | None
    draft_preview: str | None
    result_summary: str | None
    error_message: str | None
    created_by: str | None
    started_at: datetime | None
    completed_at: datetime | None


class WorkerView(BotView):
    id: str
    name: str
    host: str | None
    room: str
    status: str
    current_task_id: int | None
    current_action: str | None
    vnc_url: str | None
    screenshot_b64: str | None
    screenshot_at: datetime | None
    last_heartbeat_at: datetime


class LogView(BotView):
    id: int
    worker_id: str | None
    task_id: int | None
    room: str
    level: str
    message: str


class BotState(BaseModel):
    workers: list[WorkerView]
    tasks: list[TaskView]
    logs: list[LogView]


def require_worker(x_worker_key: Annotated[str | None, Header()] = None) -> None:
    settings = get_settings()
    if not settings.worker_api_key:
        raise HTTPException(503, "Worker API key not configured")
    if not hmac.compare_digest(
        settings.worker_api_key.encode(), (x_worker_key or "").encode()
    ):
        raise HTTPException(401, "Invalid worker key")


router = APIRouter(prefix="/api/bots", tags=["bots"])
broker = APIRouter(dependencies=[Depends(require_broker)])
worker_api = APIRouter(prefix="/worker", dependencies=[Depends(require_worker)])
Db = Annotated[Session, Depends(get_db)]


def get_worker(db: Session, worker_id: str, *, lock: bool = False) -> BotWorker:
    query = select(BotWorker).where(BotWorker.id == worker_id)
    worker = db.scalar(query.with_for_update() if lock else query)
    if worker is None:
        raise HTTPException(404, "Worker not found; register with a heartbeat first")
    return worker


def get_task(db: Session, task_id: int, *, lock: bool = False) -> BotTask:
    query = select(BotTask).where(BotTask.id == task_id)
    task = db.scalar(query.with_for_update() if lock else query)
    if task is None:
        raise HTTPException(404, "Task not found")
    return task


def refresh_worker_state(db: Session, worker: BotWorker) -> BotTask | None:
    task = (
        db.get(BotTask, worker.current_task_id)
        if worker.current_task_id is not None
        else None
    )
    if task is None or task.worker_id != worker.id or task.status in FINAL:
        task = db.scalar(
            select(BotTask)
            .where(
                BotTask.worker_id == worker.id,
                BotTask.status.in_(("approved", "awaiting_approval")),
            )
            .order_by(BotTask.id)
            .limit(1)
        )
    worker.current_task_id = task.id if task else None
    worker.room = task.room if task else "idle"
    if worker.status != "paused":
        worker.status = (
            "online"
            if task is None
            else "working"
            if task.status == "running"
            else "waiting_approval"
        )
    return task


@broker.get("/state")
def state(db: Db, thumbnails: bool = True) -> BotState:
    cutoff = utcnow() - timedelta(seconds=45)
    query = select(BotWorker).order_by(BotWorker.name, BotWorker.id)
    if not thumbnails:
        query = query.options(defer(BotWorker.screenshot_b64, raiseload=True))
    workers = []
    for worker in db.scalars(query):
        if thumbnails:
            view = WorkerView.model_validate(worker)
        else:
            fields = WorkerView.model_fields.keys() - {"screenshot_b64"}
            view = WorkerView.model_validate(
                {
                    **{field: getattr(worker, field) for field in fields},
                    "screenshot_b64": None,
                }
            )
        if view.last_heartbeat_at < cutoff:
            view.status = "offline"
        workers.append(view)
    tasks = db.scalars(
        select(BotTask)
        .where(
            or_(
                BotTask.status.not_in(FINAL),
                BotTask.id.in_(
                    select(BotTask.id)
                    .where(BotTask.status.in_(FINAL))
                    .order_by(BotTask.id.desc())
                    .limit(50)
                ),
            )
        )
        .order_by(BotTask.id.desc())
    )
    logs = db.scalars(select(BotLog).order_by(BotLog.id.desc()).limit(50))
    return BotState(
        workers=workers,
        tasks=[TaskView.model_validate(task) for task in tasks],
        logs=[LogView.model_validate(log) for log in logs],
    )


@broker.post("/tasks", response_model=TaskView, status_code=201)
def create_task(payload: TaskInput, request: Request, db: Db) -> BotTask:
    _, username, _, operator_name = request.state.usage_identity
    task = BotTask(**payload.model_dump(), created_by=username or operator_name)
    db.add(task)
    db.commit()
    return task


@broker.post("/tasks/{task_id}/approve", response_model=TaskView)
def approve_task(task_id: int, db: Db) -> BotTask:
    task = get_task(db, task_id, lock=True)
    if task.status != "awaiting_approval":
        raise HTTPException(409, "Task is not awaiting approval")
    task.status = "approved"
    db.commit()
    return task


@broker.post("/tasks/{task_id}/reject", response_model=TaskView)
def reject_task(task_id: int, db: Db) -> BotTask:
    task = get_task(db, task_id, lock=True)
    if task.status not in ("awaiting_approval", "queued"):
        raise HTTPException(409, "Task cannot be rejected in its current state")
    task.status = "cancelled"
    task.completed_at = utcnow()
    db.commit()
    return task


@broker.post("/workers/{worker_id}/pause")
def pause_worker(worker_id: str, db: Db) -> dict[str, bool]:
    worker = get_worker(db, worker_id, lock=True)
    worker.status = "paused"
    db.commit()
    return {"paused": True}


@broker.post("/workers/{worker_id}/resume")
def resume_worker(worker_id: str, db: Db) -> dict[str, bool]:
    worker = get_worker(db, worker_id, lock=True)
    worker.status = "online"
    refresh_worker_state(db, worker)
    db.commit()
    return {"paused": False}


@worker_api.post("/heartbeat")
def heartbeat(payload: Heartbeat, db: Db) -> dict[str, bool]:
    now = utcnow()
    values = payload.model_dump(exclude={"worker_id"}, exclude_unset=True, mode="json")
    values["last_heartbeat_at"] = now
    if "screenshot_b64" in values:
        values["screenshot_at"] = now if payload.screenshot_b64 else None
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    db.execute(
        insert(BotWorker)
        .values(id=payload.worker_id, **values)
        .on_conflict_do_update(index_elements=[BotWorker.id], set_=values)
    )
    worker = get_worker(db, payload.worker_id, lock=True)
    refresh_worker_state(db, worker)
    db.commit()
    return {"paused": worker.status == "paused"}


@worker_api.post("/claim", response_model=dict[str, TaskView | None])
def claim(payload: WorkerInput, db: Db) -> dict[str, BotTask | None]:
    worker = get_worker(db, payload.worker_id, lock=True)
    current_task = refresh_worker_state(db, worker)
    if worker.status == "paused":
        db.commit()
        return {"task": None}
    if current_task is not None and current_task.status == "running":
        db.commit()
        return {"task": current_task}
    approved = (BotTask.status == "approved") & (BotTask.worker_id == worker.id)
    queued = BotTask.status == "queued"
    task = db.scalar(
        select(BotTask)
        .where(or_(approved, queued))
        .order_by(case((approved, 0), else_=1), BotTask.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if task is None:
        db.commit()
        return {"task": None}
    claimed = db.execute(
        update(BotTask)
        .where(BotTask.id == task.id, BotTask.status == task.status)
        .values(status="running", worker_id=worker.id, started_at=utcnow())
    )
    if not claimed.rowcount:
        db.commit()
        return {"task": None}
    worker.current_task_id = task.id
    worker.room = task.room
    worker.status = "working"
    db.commit()
    return {"task": task}


@worker_api.post("/tasks/{task_id}/update", response_model=TaskView)
def update_task(task_id: int, payload: TaskUpdate, db: Db) -> BotTask:
    worker = get_worker(db, payload.worker_id, lock=True)
    task = get_task(db, task_id, lock=True)
    if task.worker_id != worker.id:
        raise HTTPException(403, "Task is not assigned to this worker")
    if task.status != "running":
        raise HTTPException(409, "Task is not running")
    if payload.status == "awaiting_approval":
        if (
            not task.requires_approval
            or task.draft_preview
            or not payload.draft_preview
        ):
            raise HTTPException(409, "Task cannot enter approval without a new draft")
        task.draft_preview = payload.draft_preview
    if (
        payload.status == "completed"
        and task.requires_approval
        and not task.draft_preview
    ):
        raise HTTPException(409, "Task requires broker approval")
    task.status = payload.status
    task.result_summary = payload.result_summary
    task.error_message = payload.error_message
    if task.status in FINAL:
        task.completed_at = utcnow()
    if payload.log_message:
        db.add(
            BotLog(
                worker_id=worker.id,
                task_id=task.id,
                room=task.room,
                message=payload.log_message,
                level="error" if task.status == "failed" else "info",
            )
        )
    db.flush()
    refresh_worker_state(db, worker)
    db.commit()
    return task


@worker_api.post("/logs", response_model=LogView, status_code=201)
def append_log(payload: LogInput, db: Db) -> BotLog:
    worker = get_worker(db, payload.worker_id)
    task = get_task(db, payload.task_id) if payload.task_id is not None else None
    if task is not None and task.worker_id != worker.id:
        raise HTTPException(403, "Task is not assigned to this worker")
    log = BotLog(**payload.model_dump(), room=task.room if task else worker.room)
    db.add(log)
    db.commit()
    return log


router.include_router(broker)
router.include_router(worker_api)
