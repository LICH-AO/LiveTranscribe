"""Audio source discovery and per-source capture -> VAD -> speech segments."""
from __future__ import annotations

import math
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from winproc import (
    ProcInfo,
    ancestry,
    climb_same_name,
    ensure_process,
    exe_stem,
    is_descendant,
    snapshot_processes,
)


SOURCE_RATE = 48000
ASR_RATE = 16000
VAD_WINDOW = 512
RESOURCE_ROOT = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


@dataclass(frozen=True)
class AudioSource:
    id: str
    kind: str  # "system" | "browser" | "app"
    label: str
    targets: tuple[int, ...] = ()
    active: bool = True
    hint: str = ""


SYSTEM_SOURCE = AudioSource(
    id="system",
    kind="system",
    label="整机扬声器（全部声音）",
    targets=(),
    active=True,
    hint="电脑正在播放的所有声音",
)


BROWSER_LABELS = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "firefox.exe": "Mozilla Firefox",
    "brave.exe": "Brave",
    "opera.exe": "Opera",
    "vivaldi.exe": "Vivaldi",
    "chromium.exe": "Chromium",
    "yandex.exe": "Yandex Browser",
}

APP_LABELS = {
    "wechat.exe": "微信",
    "wechatappex.exe": "微信小程序",
    "dingtalk.exe": "钉钉",
    "feishu.exe": "飞书",
    "lark.exe": "飞书",
    "qq.exe": "QQ",
    "qqmusic.exe": "QQ 音乐",
    "cloudmusic.exe": "网易云音乐",
    "spotify.exe": "Spotify",
    "potplayer.exe": "PotPlayer",
    "potplayermini.exe": "PotPlayer",
    "potplayermini64.exe": "PotPlayer",
    "vlc.exe": "VLC",
    "wemeetapp.exe": "腾讯会议",
    "teams.exe": "Microsoft Teams",
    "ms-teams.exe": "Microsoft Teams",
    "zoom.exe": "Zoom",
    "discord.exe": "Discord",
    "telegram.exe": "Telegram",
    "bilibili.exe": "哔哩哔哩",
    "video.ui.exe": "媒体播放器",
    "music.ui.exe": "媒体播放器",
    "powershell.exe": "Windows PowerShell",
    "pwsh.exe": "PowerShell",
    "windowsterminal.exe": "Windows 终端",
    "cmd.exe": "命令提示符",
    "msedgewebview2.exe": "WebView2 应用",
}

_SYSTEM_EXES = {
    "system",
    "registry",
    "memcompression",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "dwm.exe",
    "explorer.exe",
    "sihost.exe",
    "taskhostw.exe",
    "runtimebroker.exe",
    "searchhost.exe",
    "textinputhost.exe",
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
    "applicationframehost.exe",
    "conhost.exe",
    "openconsole.exe",
}


def _active_session_pids(exclude: set[int]) -> set[int]:
    """PIDs that currently own an active WASAPI render session."""
    try:
        import comtypes

        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        from pycaw.pycaw import AudioUtilities

        sessions = AudioUtilities.GetAllSessions()
    except Exception:
        return set()
    pids: set[int] = set()
    for session in sessions:
        try:
            if int(session._ctl.GetState()) != 1:
                continue
            pid = int(session.ProcessId)
        except Exception:
            continue
        if pid > 0 and pid not in exclude:
            pids.add(pid)
    return pids


def _webview_target(info: ProcInfo, procs: dict[int, ProcInfo]) -> ProcInfo:
    top = procs.get(climb_same_name(info.pid, procs), info)
    parent = procs.get(top.ppid)
    if parent and parent.name.casefold() not in _SYSTEM_EXES and parent.pid not in (0, 4):
        return parent
    return top


def _app_label(info: ProcInfo) -> str:
    low = info.name.casefold()
    if low in APP_LABELS:
        return APP_LABELS[low]
    stem = exe_stem(info)
    title = info.title.strip()
    if title:
        short = title if len(title) <= 28 else title[:26].rstrip() + "…"
        if short.casefold() != stem.casefold():
            return f"{short}（{stem}）"
    return stem


def _pruned_targets(targets: set[int], procs: dict[int, ProcInfo]) -> tuple[int, ...]:
    kept: list[int] = []
    for target in sorted(targets):
        if any(other != target and is_descendant(target, other, procs) for other in targets):
            continue
        kept.append(target)
    return tuple(kept)


def enumerate_sources() -> list[AudioSource]:
    """List selectable playback sources: whole machine, browsers, live apps."""
    try:
        procs = snapshot_processes()
    except Exception:
        procs = {}
    active_pids = _active_session_pids({os.getpid()})
    for pid in active_pids:
        ensure_process(procs, pid)

    browser_roots: dict[str, set[int]] = {}
    for info in procs.values():
        name = info.name.casefold()
        if name in BROWSER_LABELS and climb_same_name(info.pid, procs) == info.pid:
            # Only expose browsers that have a window or currently produce audio.
            has_window = bool(info.title) or any(
                other.title and climb_same_name(other.pid, procs) == info.pid
                for other in procs.values()
            )
            if has_window:
                browser_roots.setdefault(name, set()).add(info.pid)

    browser_active: dict[str, bool] = {}
    app_groups: dict[str, dict] = {}
    for pid in active_pids:
        info = procs.get(pid)
        if not info:
            continue
        name = info.name.casefold()
        if name in BROWSER_LABELS:
            root = climb_same_name(pid, procs)
            browser_roots.setdefault(name, set()).add(root)
            browser_active[name] = True
            continue
        if not name or name in _SYSTEM_EXES:
            continue
        if name == "msedgewebview2.exe":
            target_info = _webview_target(info, procs)
        else:
            target_info = info
        if target_info.pid == os.getpid():
            continue
        key = (target_info.exe or target_info.name).casefold()
        group = app_groups.setdefault(
            key,
            {
                "label": _app_label(target_info),
                "targets": set(),
                "info": target_info,
            },
        )
        group["targets"].add(target_info.pid)

    sources: list[AudioSource] = [SYSTEM_SOURCE]
    browser_items: list[AudioSource] = []
    for name, roots in browser_roots.items():
        targets = _pruned_targets(roots, procs)
        if not targets:
            continue
        label = BROWSER_LABELS[name]
        browser_items.append(
            AudioSource(
                id=f"browser:{name}",
                kind="browser",
                label=f"{label}（整个浏览器）",
                targets=targets,
                active=bool(browser_active.get(name)),
                hint="这个浏览器的全部标签页和声音",
            )
        )
    browser_items.sort(key=lambda s: (not s.active, s.label.casefold()))
    sources.extend(browser_items)

    app_items: list[AudioSource] = []
    for key, group in app_groups.items():
        info = group["info"]
        targets = _pruned_targets(group["targets"], procs)
        if not targets:
            continue
        app_items.append(
            AudioSource(
                id=f"app:{key}",
                kind="app",
                label=group["label"],
                targets=targets,
                active=True,
                hint="只抓这个应用（含它的子进程）",
            )
        )
    app_items.sort(key=lambda s: s.label.casefold())
    sources.extend(app_items)
    return sources


def sources_signature(sources: list[AudioSource]) -> tuple:
    return tuple((s.id, s.targets, s.active, s.label) for s in sources)


def normalize_text(text: str) -> str:
    cleaned = re.sub(r"<\|[^|>]*\|>", " ", text or "")
    cleaned = cleaned.replace("\u00a0", " ").replace("\u3000", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _friendly_error(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    lower = text.casefold()
    if "access is denied" in lower or "0x80070005" in lower or "拒绝访问" in text:
        return "没有权限捕获这个应用，请换用“整机扬声器”或换一个应用"
    if "no such process" in lower or "not found" in lower or "0x80070057" in lower:
        return "应用已经退出或暂时无法捕获，请点“刷新”后再试"
    return f"打开音频捕获失败：{text[:180]}"


class SourceCapture:
    """Capture one AudioSource, run VAD, and emit 16 kHz speech segments."""

    def __init__(
        self,
        source: AudioSource,
        *,
        on_error: Optional[Callable[[str, str], None]] = None,
        on_level: Optional[Callable[[str, float], None]] = None,
        on_finished: Optional[Callable[[str], None]] = None,
    ) -> None:
        if source.kind != "system" and not source.targets:
            raise ValueError("这个音源没有可捕获的进程")
        self.source = source
        self.on_error = on_error
        self.on_level = on_level
        self.on_finished = on_finished
        self.segments: queue.Queue = queue.Queue()
        self._items: queue.Queue = queue.Queue()
        self._keys: tuple[str, ...] = ("system",) if source.kind == "system" else tuple(
            f"pid:{pid}" for pid in source.targets
        )
        self._ended: set[str] = set()
        self._end_lock = threading.Lock()
        self._taps: list[tuple[str, object]] = []
        self._producer_threads: list[threading.Thread] = []
        self._worker: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()
        self._started = False
        self._last_level_at = 0.0
        self._finished = False

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._worker = threading.Thread(
            target=self._process_worker,
            name=f"vad-{self.source.id}",
            daemon=True,
        )
        self._worker.start()
        if self.source.kind == "system":
            target = self._system_reader
        else:
            target = self._start_process_taps
        producer = threading.Thread(
            target=target,
            name=f"capture-{self.source.id}",
            daemon=True,
        )
        self._producer_threads.append(producer)
        producer.start()

    def stop(self) -> None:
        if not self._started:
            return
        self._stop_evt.set()
        for key, tap in list(self._taps):
            try:
                tap.close()
            except Exception:
                pass
            self._emit_end(key)
        for thread in list(self._producer_threads):
            thread.join(timeout=2.5)
        for key in self._keys:
            self._emit_end(key)
        if self._worker is not None:
            self._worker.join(timeout=8.0)

    # ------------------------------------------------------------------
    def _emit_end(self, key: str) -> None:
        with self._end_lock:
            if key in self._ended:
                return
            self._ended.add(key)
            self._items.put(("end", key, None))

    def _report_error(self, message: str) -> None:
        if self.on_error is not None:
            try:
                self.on_error(self.source.id, message)
            except Exception:
                pass

    def _report_level(self, samples: np.ndarray) -> None:
        now = time.monotonic()
        if now - self._last_level_at < 0.11:
            return
        self._last_level_at = now
        try:
            rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
            level = min(1.0, math.sqrt(max(0.0, rms) / 0.22))
            if self.on_level is not None:
                self.on_level(self.source.id, level)
        except Exception:
            pass

    def _put_chunk(self, key: str, mono: np.ndarray) -> None:
        if self._stop_evt.is_set() or mono.size == 0:
            return
        self._items.put(("chunk", key, mono))

    def _start_process_taps(self) -> None:
        try:
            from proctap import ProcessAudioCapture
        except Exception as exc:
            for key in self._keys:
                self._report_error(f"缺少按应用捕获组件：{exc}")
                self._emit_end(key)
            return

        for key, target_pid in zip(self._keys, self.source.targets):
            if self._stop_evt.is_set():
                self._emit_end(key)
                continue
            tap = None
            try:
                def callback(data, _frames=-1, key=key):
                    if self._stop_evt.is_set():
                        return
                    try:
                        arr = np.frombuffer(data, dtype="<f4")
                        if arr.size < 2:
                            return
                        arr = arr[: arr.size - (arr.size % 2)].reshape(-1, 2)
                        mono = arr.mean(axis=1, dtype=np.float32)
                        self._put_chunk(key, mono)
                    except Exception:
                        pass

                tap = ProcessAudioCapture(int(target_pid), on_data=callback)
                tap.start()
                self._taps.append((key, tap))
                if self._stop_evt.is_set():
                    tap.close()
                    self._emit_end(key)
            except Exception as exc:
                self._report_error(_friendly_error(exc))
                if tap is not None:
                    try:
                        tap.close()
                    except Exception:
                        pass
                self._emit_end(key)

    def _system_reader(self) -> None:
        key = self._keys[0]
        try:
            import soundcard as sc

            speaker = sc.default_speaker()
            if speaker is None:
                raise RuntimeError("找不到系统默认扬声器")
            mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
            block = SOURCE_RATE // 10
            with mic.recorder(samplerate=SOURCE_RATE, channels=2) as recorder:
                while not self._stop_evt.is_set():
                    data = recorder.record(numframes=block)
                    if self._stop_evt.is_set() or data is None or len(data) == 0:
                        continue
                    arr = np.asarray(data, dtype=np.float32)
                    if arr.ndim == 1:
                        arr = arr.reshape(-1, 1)
                    mono = arr.mean(axis=1, dtype=np.float32)
                    self._put_chunk(key, mono)
        except Exception as exc:
            if not self._stop_evt.is_set():
                self._report_error(f"整机声音捕获失败：{exc}")
        finally:
            self._emit_end(key)

    # ------------------------------------------------------------------
    def _process_worker(self) -> None:
        vad = None
        pending = np.zeros(0, dtype=np.float32)
        resamplers: dict[str, object] = {}
        try:
            import sherpa_onnx
            import soxr

            config = sherpa_onnx.VadModelConfig()
            config.silero_vad.model = os.path.join(
                RESOURCE_ROOT,
                "models",
                "silero_vad.onnx",
            )
            config.silero_vad.threshold = 0.5
            config.silero_vad.min_silence_duration = 0.35
            config.silero_vad.min_speech_duration = 0.25
            config.silero_vad.max_speech_duration = 6.0
            config.sample_rate = ASR_RATE
            config.num_threads = 1
            config.provider = "cpu"
            vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)
        except Exception as exc:
            self._report_error(f"语音活动检测模型加载失败：{exc}")

        def drain_segments() -> None:
            if vad is None:
                return
            try:
                while not vad.empty():
                    segment = vad.front
                    samples = np.array(segment.samples, dtype=np.float32, copy=True).reshape(-1)
                    vad.pop()
                    if samples.size >= int(ASR_RATE * 0.12):
                        self.segments.put(samples)
            except Exception as exc:
                self._report_error(f"语音分段失败：{exc}")

        try:
            while vad is not None:
                kind, key, payload = self._items.get()
                if kind == "end":
                    resampler = resamplers.get(key)
                    if resampler is not None:
                        try:
                            tail = resampler.resample_chunk(
                                np.zeros((0, 1), dtype=np.float32), last=True
                            ).reshape(-1)
                            if tail.size:
                                pending = np.concatenate((pending, tail.astype(np.float32, copy=False)))
                                usable = pending.size // VAD_WINDOW * VAD_WINDOW
                                for offset in range(0, usable, VAD_WINDOW):
                                    vad.accept_waveform(pending[offset : offset + VAD_WINDOW])
                                pending = pending[usable:].copy()
                                drain_segments()
                        except Exception:
                            pass
                    with self._end_lock:
                        all_ended = len(self._ended) >= len(self._keys)
                    if all_ended:
                        break
                    continue

                mono = payload
                self._report_level(mono)
                try:
                    resampler = resamplers.get(key)
                    if resampler is None:
                        resampler = soxr.ResampleStream(
                            SOURCE_RATE, ASR_RATE, 1, dtype="float32"
                        )
                        resamplers[key] = resampler
                    converted = resampler.resample_chunk(
                        mono.reshape(-1, 1), last=False
                    ).reshape(-1).astype(np.float32, copy=False)
                except Exception as exc:
                    self._report_error(f"音频重采样失败：{exc}")
                    continue
                if converted.size == 0:
                    continue
                pending = np.concatenate((pending, converted)) if pending.size else converted.copy()
                usable = pending.size // VAD_WINDOW * VAD_WINDOW
                for offset in range(0, usable, VAD_WINDOW):
                    vad.accept_waveform(pending[offset : offset + VAD_WINDOW])
                if usable:
                    pending = pending[usable:].copy()
                    drain_segments()

            if vad is not None:
                try:
                    if pending.size:
                        padded = np.zeros(VAD_WINDOW, dtype=np.float32)
                        padded[: min(pending.size, VAD_WINDOW)] = pending[:VAD_WINDOW]
                        vad.accept_waveform(padded)
                    vad.flush()
                    drain_segments()
                except Exception as exc:
                    self._report_error(f"语音分段结束失败：{exc}")
        finally:
            if vad is not None:
                try:
                    vad.flush()
                    drain_segments()
                except Exception:
                    pass
            self._finished = True
            self.segments.put(None)
            if self.on_finished is not None:
                try:
                    self.on_finished(self.source.id)
                except Exception:
                    pass
