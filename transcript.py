"""One fresh TXT file per Start, with source labels and system timestamps."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from audio_sources import AudioSource
from app_paths import transcripts_dir


@dataclass(frozen=True)
class TranscriptEntry:
    seq: int
    timestamp: datetime
    source_id: str
    source_label: str
    text: str
    asr_ms: float

    @property
    def time_text(self) -> str:
        return self.timestamp.strftime("%H:%M:%S")

    @property
    def timestamp_text(self) -> str:
        return self.timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


class SessionWriter:
    def __init__(self, model_name: str, sources: Iterable[AudioSource]) -> None:
        self.started_at = datetime.now()
        self.session_id = self.started_at.strftime("%Y%m%d-%H%M%S-%f")
        self.model_name = model_name
        self.source_labels = [source.label for source in sources]
        directory = transcripts_dir()
        base = f"实时转写_{self.started_at:%Y-%m-%d_%H%M%S}"
        path = directory / f"{base}.txt"
        counter = 2
        while path.exists():
            path = directory / f"{base}_{counter}.txt"
            counter += 1
        self.path = path
        self.seq = 0
        self.entry_count = 0
        self._lock = threading.Lock()
        self._closed = False
        self._fh = open(path, "w", encoding="utf-8-sig", newline="\n")
        self._fh.write("实时转写记录\n")
        self._fh.write(f"开始时间：{self.started_at:%Y-%m-%d %H:%M:%S}\n")
        self._fh.write(f"使用模型：{model_name}\n")
        self._fh.write("音源：" + "、".join(self.source_labels) + "\n")
        self._fh.write("时间说明：每条的时间为识别完成的系统时间，并非原视频的发布时间。\n")
        self._fh.write("=" * 64 + "\n")
        self._fh.flush()

    def write(self, source: AudioSource, text: str, asr_ms: float) -> TranscriptEntry | None:
        clean = " ".join((text or "").split())
        if not clean:
            return None
        with self._lock:
            if self._closed:
                return None
            self.seq += 1
            self.entry_count += 1
            entry = TranscriptEntry(
                seq=self.seq,
                timestamp=datetime.now(),
                source_id=source.id,
                source_label=source.label,
                text=clean,
                asr_ms=float(asr_ms),
            )
            self._fh.write(
                f"[{entry.timestamp_text}] [{source.label}] {clean}\n"
            )
            self._fh.flush()
            return entry

    def finish(self) -> Path:
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    ended = datetime.now()
                    self._fh.write("\n" + "-" * 64 + "\n")
                    self._fh.write(f"结束时间：{ended:%Y-%m-%d %H:%M:%S}\n")
                    self._fh.write(f"总段落数：{self.entry_count}\n")
                    self._fh.flush()
                finally:
                    self._fh.close()
        return self.path

    def close_as_failed(self) -> Path:
        return self.finish()
