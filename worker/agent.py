import argparse
import base64
import logging
import os
import re
import socket
import time
from io import BytesIO

import httpx
from PIL import Image, ImageDraw, ImageFont

ROOMS = {"email": "Email Room", "truckstop": "TruckStop Room", "kof": "KOF Room"}
POLL_SECONDS = 3


def thumbnail(room: str, action: str) -> str:
    image = Image.new("RGB", (640, 360), "#101a2e")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (26, 26, 614, 334), 24, fill="#192841", outline="#405574", width=2
    )
    for y, line, size, color in (
        (68, "FREIGHT BOT / SIMULATION", 18, "#89c4fa"),
        (122, room, 36, "#edf6ff"),
        (193, action, 22, "#becee3"),
        (278, "No live browser, mailbox, or load board", 16, "#89a0be"),
    ):
        draw.text((58, y), line, fill=color, font=ImageFont.load_default(size=size))
    with BytesIO() as buffer:
        image.save(buffer, format="JPEG", quality=80)
        return base64.b64encode(buffer.getvalue()).decode("ascii")


class DryRunWorker:
    def __init__(
        self, client: httpx.Client, worker_id: str, name: str, vnc_url: str | None
    ):
        self.client = client
        self.worker_id = worker_id
        self.name = name
        self.host = socket.gethostname()
        self.vnc_url = vnc_url
        self.task = None
        self.room = "Idle Lounge"
        self.action = "Ready for a simulated task"
        self.paused = False

    def post(self, path: str, **fields):
        response = self.client.post(path, json={"worker_id": self.worker_id, **fields})
        response.raise_for_status()
        return response.json()

    def heartbeat(self, action: str) -> bool:
        return self.post(
            "heartbeat",
            name=self.name,
            host=self.host,
            current_action=action,
            vnc_url=self.vnc_url,
            screenshot_b64=thumbnail(self.room, action),
        )["paused"]

    def step(self):
        self.paused = self.heartbeat("Paused by broker" if self.paused else self.action)
        if self.paused:
            return
        if self.task is None:
            self.task = self.post("claim")["task"]
            if self.task is None:
                self.room = "Worker Standby"
                self.action = "Waiting for work or approval"
                return
            self.room = ROOMS[self.task["room"]]
            self.action = f"Simulating task #{self.task['id']}"
            return

        task = self.task
        if task["requires_approval"] and not task["draft_preview"]:
            fields = {
                "status": "awaiting_approval",
                "draft_preview": (
                    f"Simulation only — {task['title']}\n\n"
                    f"Requested: {task['instructions'][:500]}\n\n"
                    "No real email, posting, or external draft was created."
                ),
                "log_message": f"Simulated draft staged for task #{task['id']}.",
            }
            action = f"Draft staged for task #{task['id']}"
        else:
            fields = {
                "status": "completed",
                "result_summary": "Simulation completed; no external action was taken.",
                "log_message": f"Simulation completed for task #{task['id']}.",
            }
            action = f"Simulation completed for task #{task['id']}"
        try:
            self.post(f"tasks/{task['id']}/update", **fields)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 409:
                raise
            logging.warning("Task %s no longer accepts this update", task["id"])
            action = f"Task #{task['id']} no longer available"
        self.task = None
        self.action = action
        if fields["status"] == "completed":
            self.room = "Worker Standby"


def main():
    parser = argparse.ArgumentParser(description="Freight Bot Rooms simulation worker")
    parser.add_argument("--dry-run", action="store_true", required=True)
    args = parser.parse_args()
    base_url = os.environ.get("FREIGHT_API_URL", "http://localhost:8000").rstrip("/")
    worker_id = os.environ.get("FREIGHT_WORKER_ID", socket.gethostname())
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}", worker_id):
        parser.error("FREIGHT_WORKER_ID must be a URL-safe ID of 1–120 characters")
    key = os.environ.get("WORKER_API_KEY")
    url = httpx.URL(base_url)
    if (
        key
        and url.scheme != "https"
        and url.host not in {"localhost", "127.0.0.1", "::1"}
    ):
        parser.error("Use HTTPS when sending a worker key to a remote server")
    name = os.environ.get("FREIGHT_WORKER_NAME", worker_id)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with httpx.Client(
        base_url=f"{base_url}/api/bots/worker/",
        headers={"X-Worker-Key": key} if key else {},
        timeout=10,
    ) as client:
        worker = DryRunWorker(
            client, worker_id, name, os.environ.get("FREIGHT_VNC_URL") or None
        )
        logging.info("Worker %s started (dry_run=%s)", worker_id, args.dry_run)
        while True:
            try:
                worker.step()
            except httpx.HTTPStatusError as exc:
                logging.warning("Bot API returned HTTP %s", exc.response.status_code)
            except httpx.RequestError as exc:
                logging.warning("Could not reach Bot API: %s", type(exc).__name__)
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
