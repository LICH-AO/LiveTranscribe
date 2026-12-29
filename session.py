"""Per-Start orchestration: N independent capture/VAD/ASR pipelines."""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QObject, Signal

from asr_engine import AsrEngine
from audio_sources import AudioSource, SourceCapture
from transcript import SessionWriter, TranscriptEntry


class TranscriptionSession(QObject):
    entry_added = Signal(object)
    level_changed = Signal(str, float)
    source_error = Signal(str, str)
    source_finished = Signal(str)
    state_changed = Signal(str)
    session_started = Signal(object)
    session_finished = Signal(object)

    def __init__(self, engine: AsrEngine, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.state = "idle"
        self.writer: Optional[SessionWriter] = None
        self._captures: dict[str, SourceCapture] = {}
        self._workers: list[threading.Thread] = []
        self._controller: Optional[threading.Thread] = None
        self._stop_requested = False
        self._publish_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.state in ("starting", "running", "stopping")

    def start(self, sources: list[AudioSource], model_name: str) -> None:
        with self._lifecycle_lock:
            if self.state != "idle":
                return
            if not self.engine.loaded:
                raise RuntimeError("语音模型还没有加载")
            if not sources:
                raise RuntimeError("请至少选择一个音源")
            self.state = "starting"
            self._stop_requested = False
        self.state_changed.emit(self.state)
        try:
            self.writer = SessionWriter(model_name, sources)
        except Exception as exc:
            self.state = "idle"
            self.state_changed.emit(self.state)
            raise RuntimeError(f"无法在“文档\\实时转写记录”创建本次 TXT：{exc}") from exc

        self._captures = {}
        self._workers = []
        self._controller = None
        for source in sources:
            try:
                capture = SourceCapture(
                    source,
                    on_error=self._on_capture_error,
                    on_level=self._on_capture_level,
                    on_finished=self._on_capture_finished,
                )
                capture.start()
            except Exception as exc:
                self.source_error.emit(source.id, f"启动“{source.label}”失败：{exc}")
                continue
            self._captures[source.id] = capture
            worker = threading.Thread(
                target=self._asr_worker,
                args=(source, capture),
                name=f"asr-{source.id}",
                daemon=True,
            )
            self._workers.append(worker)
            worker.start()

        self.state = "running"
        self.session_started.emit(
            {
                "path": str(self.writer.path),
                "started_at": self.writer.started_at,
                "model_name": model_name,
                "sources": [s.label for s in sources],
            }
        )
        self.state_changed.emit(self.state)
        if not self._captures:
            # Every selected source failed to start: finish the empty session.
            self.stop()

    def _on_capture_error(self, source_id: str, message: str) -> None:
        if not self._stop_requested:
            self.source_error.emit(source_id, message)

    def _on_capture_level(self, source_id: str, level: float) -> None:
        self.level_changed.emit(source_id, level)

    def _on_capture_finished(self, source_id: str) -> None:
        self.source_finished.emit(source_id)

    def _asr_worker(self, source: AudioSource, capture: SourceCapture) -> None:
        while True:
            segment = capture.segments.get()
            if segment is None:
                return
            started = time.perf_counter()
            try:
                text = self.engine.transcribe(segment)
            except Exception as exc:
                if not self._stop_requested:
                    self.source_error.emit(source.id, f"“{source.label}”识别出错：{exc}")
                continue
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if not text:
                continue
            with self._publish_lock:
                writer = self.writer
                if writer is None:
                    continue
                entry: Optional[TranscriptEntry] = writer.write(source, text, elapsed_ms)
                if entry is not None:
                    self.entry_added.emit(entry)

    def stop(self) -> None:
        with self._lifecycle_lock:
            if self.state not in ("running", "starting"):
                return
            self.state = "stopping"
            self._stop_requested = True
            controller = threading.Thread(
                target=self._stop_all,
                name="session-stop",
                daemon=True,
            )
            self._controller = controller
        self.state_changed.emit(self.state)
        controller.start()

    def _stop_all(self) -> None:
        for source_id, capture in list(self._captures.items()):
            try:
                capture.stop()
            except Exception as exc:
                self.source_error.emit(source_id, f"停止音频捕获时出错：{exc}")
        for worker in self._workers:
            worker.join(timeout=20.0)
        for worker in self._workers:
            if worker.is_alive():
                self.source_error.emit("", "识别线程仍在收尾，已经停止音频采集并保存了当前内容")
        writer = self.writer
        result = {
            "path": str(writer.path) if writer else "",
            "entries": writer.entry_count if writer else 0,
            "finished_at": datetime.now(),
            "model_name": writer.model_name if writer else "",
        }
        if writer is not None:
            try:
                path = writer.finish()
                result["path"] = str(path)
            except Exception as exc:
                self.source_error.emit("", f"写入 TXT 结尾信息时出错：{exc}")
        self.writer = None
        self._captures = {}
        self._workers = []
        self.state = "idle"
        self.state_changed.emit(self.state)
        self.session_finished.emit(result)

    def stop_and_wait(self, timeout: float = 12.0) -> None:
        """Block briefly while closing the window; normal Stop never blocks the UI."""
        if self.state == "idle":
            return
        self.stop()
        controller = self._controller
        if controller is not None:
            controller.join(timeout=timeout)
