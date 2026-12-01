"""后台下载任务队列：支持并发安装、实时进度/速度与任务状态查询。"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Task:
    id: str
    kind: str
    title: str
    status: str = "queued"          # queued / running / success / error / canceled
    stage: str = "准备中"
    percent: float = 0.0
    done: int = 0
    total: int = 0
    speed: float = 0.0              # 单位/秒（unit=item 时是文件数，bytes 时是字节）
    unit: str = "item"              # item | bytes
    current: str = ""
    error: str = ""
    created: float = field(default_factory=time.time)
    started: float = 0.0
    finished: float = 0.0
    logs: list[str] = field(default_factory=list)
    result: dict = field(default_factory=dict)
    _last_done: int = 0
    _last_time: float = 0.0
    _floor: float = 0.0             # 进入新阶段时的已完成百分比，用来把多阶段串成一条只增的进度

    def as_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title,
            "status": self.status, "stage": self.stage,
            "percent": round(self.percent, 1),
            "done": self.done, "total": self.total,
            "speed": round(self.speed, 1),
            "unit": self.unit,
            "current": self.current, "error": self.error,
            "created": self.created, "started": self.started,
            "finished": self.finished,
            "elapsed": round((self.finished or time.time()) - self.started, 1)
            if self.started else 0,
            "logs": self.logs[-40:],
            "result": self.result,
        }


class TaskManager:
    def __init__(self, max_parallel: int = 2):
        self.tasks: list[Task] = []
        self.max_parallel = max_parallel
        self._running = 0
        self._lock = threading.Lock()
        self._pending: list[tuple[Task, Callable]] = []

    def submit(self, kind: str, title: str, fn: Callable[[Callable], dict]) -> str:
        task = Task(id=uuid.uuid4().hex, kind=kind, title=title)
        with self._lock:
            self.tasks.insert(0, task)
            self._pending.append((task, fn))
        self._pump()
        return task.id

    def _pump(self) -> None:
        with self._lock:
            while self._running < self.max_parallel and self._pending:
                task, fn = self._pending.pop(0)
                self._running += 1
                task.status = "running"
                task.started = time.time()
                task._last_time = task.started
                threading.Thread(target=self._run, args=(task, fn), daemon=True).start()

    def _run(self, task: Task, fn: Callable) -> None:
        def emit(ev: dict) -> None:
            kind = ev.get("kind")
            if kind == "log":
                msg = ev.get("message", "")
                level = ev.get("level", "info")
                with self._lock:
                    task.logs.append(f"[{level}] {msg}" if level != "info" else msg)
                    task.current = msg
                return
            if kind == "progress":
                with self._lock:
                    stage = ev.get("stage", "")
                    if stage != task.stage:
                        # 新阶段从上一阶段的进度接着走，别再回 0
                        if task.stage:
                            task._floor = max(task._floor, min(task.percent, 96.0))
                        task.stage = stage
                        task._last_done = 0
                        task._last_time = time.time()
                    unit = ev.get("unit")
                    if unit:
                        task.unit = unit
                    task.done = int(ev.get("done", 0))
                    task.total = int(ev.get("total", 0))
                    pct = ev.get("percent")
                    if pct is None and task.total:
                        pct = task.done / task.total * 100
                    raw = max(0.0, float(pct or 0))
                    span = max(0.0, 100.0 - task._floor)
                    task.percent = min(99.9, task._floor + raw * span / 100.0)
                    now = time.time()
                    dt = now - task._last_time
                    if dt >= 0.7:
                        delta = task.done - task._last_done
                        task.speed = max(0.0, delta / dt)
                        task._last_done = task.done
                        task._last_time = now
                return
            if kind == "result":
                with self._lock:
                    task.result.update(ev.get("data") or {})
                return
            if kind in ("done", "error", "exit"):
                return

        try:
            result = fn(emit) or {}
            with self._lock:
                task.result.update(result if isinstance(result, dict) else {})
                task.status = "success"
                task.percent = 100.0
                task.stage = "完成"
                task.finished = time.time()
                task.speed = 0.0
                task.logs.append("✔ 任务完成")
        except Exception as e:  # noqa: BLE001
            with self._lock:
                task.status = "error"
                task.error = str(e)
                task.finished = time.time()
                task.speed = 0.0
                task.logs.append(f"✘ 失败：{e}")
        finally:
            with self._lock:
                self._running -= 1
            self._pump()

    def list(self) -> list[dict]:
        with self._lock:
            return [t.as_dict() for t in self.tasks[:80]]

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            return next((t for t in self.tasks if t.id == task_id), None)

    def find_active(self, kind: str, title: str) -> Task | None:
        """同一件事已经在排队/在跑，就别再开一个（并发写同一批文件会互相踩）。"""
        with self._lock:
            return next(
                (t for t in self.tasks
                 if t.kind == kind and t.title == title
                 and t.status in ("queued", "running")),
                None,
            )

    def clear_finished(self) -> int:
        with self._lock:
            before = len(self.tasks)
            self.tasks = [t for t in self.tasks if t.status in ("queued", "running")]
            return before - len(self.tasks)

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            t = next((x for x in self.tasks if x.id == task_id), None)
            if not t or t.status not in ("queued", "running"):
                return False
            t.status = "canceled"
            t.finished = time.time()
            return True


manager = TaskManager()
