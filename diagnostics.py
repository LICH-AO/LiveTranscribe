"""Non-interactive health check for the packaged application.

Usage (the windowed exe has no console, so results go to a JSON file):
    ﻿实时转写.exe --diagnostics report.json [--wav tone.wav] [--capture-pid PID]
"""
from __future__ import annotations

import json
import time
import traceback
import wave
from pathlib import Path


def _fail(results: dict, section: str, exc: BaseException) -> None:
    results[section] = {
        "ok": False,
        "error": f"{type(exc).__name__}: {exc}",
        "traceback": traceback.format_exc(limit=6),
    }


def run_diagnostics(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="实时转写")
    parser.add_argument("--diagnostics", required=True, metavar="REPORT_JSON")
    parser.add_argument("--wav", metavar="PATH")
    parser.add_argument("--capture-pid", type=int)
    parser.add_argument("--capture-seconds", type=float, default=2.5)
    args = parser.parse_args(argv[1:])

    results: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S")}

    try:
        import PySide6
        from PySide6 import QtCore, QtGui, QtWidgets
        import sherpa_onnx
        import soundcard
        import numpy
        import soxr
        import psutil
        from proctap import ProcessAudioCapture

        results["imports"] = {
            "ok": True,
            "PySide6": PySide6.__version__,
            "sherpa_onnx": getattr(sherpa_onnx, "__version__", "loaded"),
            "soundcard": soundcard.__name__,
            "numpy": numpy.__version__,
            "proctap": ProcessAudioCapture.__module__,
        }
        del QtCore, QtGui, QtWidgets
    except Exception as exc:
        _fail(results, "imports", exc)

    model_dir = None
    try:
        from app_paths import builtin_model_dir, resource_dir, vad_model_path

        model_dir = builtin_model_dir()
        results["resources"] = {
            "ok": True,
            "resource_dir": str(resource_dir()),
            "model_bytes": (model_dir / "model.int8.onnx").stat().st_size,
            "tokens_bytes": (model_dir / "tokens.txt").stat().st_size,
            "vad_bytes": vad_model_path().stat().st_size,
        }
    except Exception as exc:
        _fail(results, "resources", exc)

    try:
        from asr_engine import AsrEngine, builtin_model

        engine = AsrEngine(num_threads=4)
        t0 = time.perf_counter()
        family = engine.load(builtin_model())
        load_seconds = round(time.perf_counter() - t0, 2)
        results["asr"] = {
            "ok": engine.loaded,
            "family": family,
            "load_seconds": load_seconds,
        }
        if args.wav:
            wf = wave.open(args.wav, "rb")
            with wf:
                channels, rate, frames = wf.getnchannels(), wf.getframerate(), wf.getnframes()
                raw = wf.readframes(frames)
            if channels != 1 or rate != 16000:
                raise ValueError(f"diagnostic wav must be 16 kHz mono, got {rate} Hz / {channels} ch")
            import numpy as np

            samples = np.frombuffer(raw, dtype=np.int16).astype("float32") / 32768.0
            t0 = time.perf_counter()
            text = engine.transcribe(samples)
            results["asr"]["wav_seconds"] = round(len(samples) / 16000, 2)
            results["asr"]["decode_seconds"] = round(time.perf_counter() - t0, 2)
            results["asr"]["text"] = text
    except Exception as exc:
        _fail(results, "asr", exc)

    try:
        from audio_sources import enumerate_sources

        sources = enumerate_sources()
        results["sources"] = {
            "ok": True,
            "items": [
                {
                    "id": s.id,
                    "label": s.label,
                    "active": bool(s.active),
                    "targets": list(getattr(s, "targets", ())),
                }
                for s in sources
            ],
        }
    except Exception as exc:
        _fail(results, "sources", exc)

    try:
        import numpy as np
        import soundcard as sc

        speaker = sc.default_speaker()
        loopback = sc.get_microphone(id=str(speaker.name), include_loopback=True)
        t0 = time.perf_counter()
        with loopback.recorder(samplerate=48000, channels=2) as recorder:
            data = recorder.record(numframes=48000 * 2)
        results["system_capture"] = {
            "ok": True,
            "speaker": speaker.name,
            "seconds": round(time.perf_counter() - t0, 2),
            "frames": len(data),
            "rms": float(np.sqrt(np.mean(np.square(data)))) if len(data) else 0.0,
        }
    except Exception as exc:
        _fail(results, "system_capture", exc)

    if args.capture_pid:
        try:
            import numpy as np
            from proctap import ProcessAudioCapture

            chunks: list[bytes] = []
            capture = ProcessAudioCapture(args.capture_pid, on_data=lambda data, *_a: chunks.append(bytes(data)))
            capture.start()
            time.sleep(max(1.0, args.capture_seconds))
            running_before_stop = bool(capture.is_running)
            capture.stop()
            capture.close()
            raw = b"".join(chunks)
            samples = np.frombuffer(raw, dtype=np.float32)
            results["process_capture"] = {
                "ok": len(samples) > 0,
                "pid": args.capture_pid,
                "running_before_stop": running_before_stop,
                "chunks": len(chunks),
                "seconds_of_audio": round(len(samples) / 2 / 48000, 2),
                "rms": float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0,
                "peak": float(np.max(np.abs(samples))) if len(samples) else 0.0,
            }
        except Exception as exc:
            _fail(results, "process_capture", exc)

    results["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out_path = Path(args.diagnostics)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    bad = [key for key, value in results.items() if isinstance(value, dict) and value.get("ok") is False]
    return 2 if bad else 0
