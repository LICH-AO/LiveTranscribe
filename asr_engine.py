"""sherpa-onnx recognizer loading, model registry, and model discovery."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from app_paths import builtin_model_dir, data_dir, resource_dir
from audio_sources import normalize_text


FAMILY_LABELS = {
    "sense_voice": "SenseVoice",
    "paraformer": "Paraformer",
    "whisper": "Whisper",
    "transducer": "Transducer",
    "nemo_ctc": "NeMo CTC",
    "auto": "自动识别",
}

SINGLE_MODEL_FAMILIES = ("sense_voice", "paraformer", "nemo_ctc")


@dataclass
class ModelSpec:
    id: str
    name: str
    family: str
    model: str = ""
    tokens: str = ""
    encoder: str = ""
    decoder: str = ""
    joiner: str = ""
    language: str = ""
    builtin: bool = False
    origin: str = ""

    def is_valid(self) -> bool:
        if self.family in ("sense_voice", "paraformer", "nemo_ctc", "auto"):
            paths = [self.model, self.tokens]
        elif self.family == "whisper":
            paths = [self.encoder, self.decoder, self.tokens]
        else:
            paths = [self.encoder, self.decoder, self.joiner, self.tokens]
        return bool(all(p and Path(p).is_file() for p in paths))


def builtin_model() -> ModelSpec:
    folder = builtin_model_dir()
    return ModelSpec(
        id="builtin-sensevoice",
        name="SenseVoice Small（内置）",
        family="sense_voice",
        model=str(folder / "model.int8.onnx"),
        tokens=str(folder / "tokens.txt"),
        language="auto",
        builtin=True,
        origin=str(folder),
    )


def registry_path() -> Path:
    return data_dir() / "models.json"


def load_user_models() -> list[ModelSpec]:
    path = registry_path()
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    result: list[ModelSpec] = []
    if not isinstance(raw, list):
        return result
    valid_fields = set(ModelSpec.__dataclass_fields__)
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            spec = ModelSpec(**{k: v for k, v in item.items() if k in valid_fields})
        except Exception:
            continue
        if spec.id and spec.name and spec.id != builtin_model().id:
            spec.builtin = False
            result.append(spec)
    return result


def save_user_models(specs: list[ModelSpec]) -> None:
    rows = [asdict(spec) for spec in specs if not spec.builtin]
    path = registry_path()
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def all_models() -> list[ModelSpec]:
    return [builtin_model()] + load_user_models()


def find_model(model_id: str) -> Optional[ModelSpec]:
    for spec in all_models():
        if spec.id == model_id:
            return spec
    return None


# ----------------------------------------------------------------------
# Inspecting a sherpa-onnx model folder
# ----------------------------------------------------------------------
def _int8_preferred(files: list[Path]) -> list[Path]:
    preferred = [f for f in files if "int8" in f.name.casefold()]
    return preferred if preferred else files


def inspect_model_folder(folder: str | os.PathLike) -> ModelSpec:
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("请选择一个已经解压的模型文件夹（不是 zip/rar 压缩包）")
    tokens_candidates = [p for p in root.rglob("tokens.txt") if p.is_file()]
    if not tokens_candidates:
        raise ValueError("文件夹里没有找到 tokens.txt，请选择从 sherpa-onnx 模型包解压出来的完整文件夹")
    tokens = sorted(tokens_candidates, key=lambda p: (len(p.parts), len(str(p))))[0]
    onnx_files = [
        p
        for p in root.rglob("*.onnx")
        if p.is_file()
        and p.name.casefold() != "silero_vad.onnx"
        and not p.name.casefold().startswith(("vad", "silero"))
    ]
    if not onnx_files:
        raise ValueError("文件夹里没有找到 .onnx 语音模型文件")

    by_marker: dict[str, list[Path]] = {"encoder": [], "decoder": [], "joiner": []}
    for p in onnx_files:
        low = p.name.casefold()
        for marker in by_marker:
            if marker in low:
                by_marker[marker].append(p)

    rel_text = " ".join(str(p.relative_to(root)).casefold() for p in onnx_files)
    chosen: dict[str, str] = {}
    language = ""

    def pick_one(files: list[Path], label: str, *, use_int8: bool = True) -> Path:
        options = _int8_preferred(files) if use_int8 else files
        options = sorted(options, key=lambda p: (len(p.parts), len(str(p)), p.name.casefold()))
        if len(options) > 1:
            names = [p.name for p in options[:3]]
            raise ValueError(
                f"文件夹里有多个可能的{label}文件（{', '.join(names)}），请把一个模型单独放进一个文件夹"
            )
        return options[0]

    if by_marker["joiner"]:
        family = "transducer"
        encoder = pick_one(by_marker["encoder"], " encoder ")
        decoder = pick_one(by_marker["decoder"], " decoder ")
        joiner = pick_one(by_marker["joiner"], " joiner ")
        chosen = {
            "encoder": str(encoder),
            "decoder": str(decoder),
            "joiner": str(joiner),
        }
    elif by_marker["encoder"] and by_marker["decoder"]:
        family = "whisper"
        encoders = _int8_preferred(by_marker["encoder"])
        decoders = _int8_preferred(by_marker["decoder"])
        pairs: list[tuple[Path, Path]] = []
        for enc in encoders:
            e_prefix = enc.stem.casefold().split("encoder")[0]
            for dec in decoders:
                d_prefix = dec.stem.casefold().split("decoder")[0]
                if e_prefix == d_prefix:
                    pairs.append((enc, dec))
        if not pairs and len(encoders) == 1 and len(decoders) == 1:
            pairs = [(encoders[0], decoders[0])]
        if not pairs:
            raise ValueError("Whisper 模型需要名称匹配的 encoder 和 decoder 文件")
        # Different model sizes might coexist; refuse ambiguity.
        prefixes = {enc.stem.casefold().split("encoder")[0] for enc, _dec in pairs}
        if len(prefixes) > 1:
            raise ValueError("文件夹里有多个 Whisper 模型，请只保留一个模型后重试")
        encoder, decoder = sorted(pairs, key=lambda pair: (len(str(pair[0])) + len(str(pair[1])), pair[0].name))[0]
        chosen = {"encoder": str(encoder), "decoder": str(decoder)}
        is_english_only = any(
            ".en" in p.name.casefold() or "-en-" in p.name.casefold()
            for p in (encoder, decoder)
        )
        language = "en" if is_english_only else "auto"
    else:
        large_roles = [p for p in onnx_files if any(m in p.name.casefold() for m in ("encoder", "decoder", "joiner"))]
        singles = [p for p in onnx_files if p not in large_roles]
        if not singles:
            raise ValueError("无法识别模型结构。请选择 sherpa-onnx 的 SenseVoice、Paraformer、Whisper 或 Transducer 模型文件夹")
        model_file = pick_one(singles, "模型")
        chosen = {"model": str(model_file)}
        low = (str(model_file) + " " + rel_text).casefold()
        if "sensevoice" in low:
            family = "sense_voice"
        elif "paraformer" in low:
            family = "paraformer"
        elif "nemo" in low:
            family = "nemo_ctc"
        else:
            family = "auto"

    name = root.name or FAMILY_LABELS.get(family, family)
    digest = hashlib.sha1(str(root).casefold().encode("utf-8")).hexdigest()[:10]
    spec = ModelSpec(
        id=f"user-{digest}",
        name=name,
        family=family,
        tokens=str(tokens),
        language=language,
        builtin=False,
        origin=str(root),
        **chosen,
    )
    return spec


def add_user_model(folder: str, display_name: str = "", language: str = "") -> ModelSpec:
    spec = inspect_model_folder(folder)
    name = display_name.strip() or spec.name
    spec.name = name[:64]
    if spec.family == "whisper" and language.strip():
        spec.language = language.strip().casefold()
    models = load_user_models()
    for existing in models:
        if Path(existing.origin).resolve() == Path(spec.origin).resolve():
            # Refresh the detected structure while keeping the old id.
            spec.id = existing.id
            if not display_name.strip():
                spec.name = existing.name
            break
    models = [m for m in models if m.id != spec.id]
    models.append(spec)
    save_user_models(models)
    return spec


def remove_user_model(model_id: str) -> None:
    models = load_user_models()
    save_user_models([m for m in models if m.id != model_id])


def model_description(spec: ModelSpec) -> str:
    return f"{FAMILY_LABELS.get(spec.family, spec.family)} · {spec.origin or '本地模型'}"


# ----------------------------------------------------------------------
# Recognizer
# ----------------------------------------------------------------------
class AsrEngine:
    def __init__(self, num_threads: int = 4) -> None:
        self.num_threads = max(1, int(num_threads))
        self._recognizer = None
        self._lock = threading.Lock()
        self.spec: Optional[ModelSpec] = None
        self.loaded_family = ""

    @property
    def loaded(self) -> bool:
        return self._recognizer is not None

    def unload(self) -> None:
        with self._lock:
            self._recognizer = None
            self.spec = None
            self.loaded_family = ""

    def load(self, spec: ModelSpec) -> str:
        """Build the recognizer. Raises RuntimeError with a readable message."""
        if not spec.is_valid():
            raise RuntimeError("模型文件不完整或已被移动，请重新导入这个模型")
        if not Path(spec.tokens).is_file():
            raise RuntimeError("模型缺少 tokens.txt，请重新导入模型文件夹")
        try:
            import sherpa_onnx
        except Exception as exc:
            raise RuntimeError(f"语音识别组件没有正确安装：{exc}") from exc

        if spec.family in SINGLE_MODEL_FAMILIES:
            families = [spec.family] + [f for f in SINGLE_MODEL_FAMILIES if f != spec.family]
        elif spec.family == "auto":
            families = list(SINGLE_MODEL_FAMILIES)
        else:
            families = [spec.family]

        errors: list[str] = []
        for family in families:
            try:
                recognizer = self._build(sherpa_onnx, spec, family)
            except Exception as exc:
                first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
                errors.append(f"{FAMILY_LABELS.get(family, family)}: {first_line[:160]}")
                continue
            with self._lock:
                self._recognizer = recognizer
                self.spec = spec
                self.loaded_family = family
            return family
        raise RuntimeError("模型加载失败，可能不是受支持的 sherpa-onnx 模型：" + "；".join(errors))

    def _build(self, sherpa_onnx, spec: ModelSpec, family: str):
        common_threads = self.num_threads
        if family == "sense_voice":
            return sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=spec.model,
                tokens=spec.tokens,
                num_threads=common_threads,
                use_itn=True,
                language=spec.language or "auto",
                provider="cpu",
                debug=False,
            )
        if family == "paraformer":
            return sherpa_onnx.OfflineRecognizer.from_paraformer(
                paraformer=spec.model,
                tokens=spec.tokens,
                num_threads=common_threads,
                provider="cpu",
                debug=False,
            )
        if family == "nemo_ctc":
            return sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
                model=spec.model,
                tokens=spec.tokens,
                num_threads=common_threads,
                provider="cpu",
                debug=False,
            )
        if family == "whisper":
            return sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=spec.encoder,
                decoder=spec.decoder,
                tokens=spec.tokens,
                language=spec.language or "auto",
                task="transcribe",
                num_threads=common_threads,
                provider="cpu",
                debug=False,
            )
        if family == "transducer":
            return sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=spec.encoder,
                decoder=spec.decoder,
                joiner=spec.joiner,
                tokens=spec.tokens,
                num_threads=common_threads,
                provider="cpu",
                debug=False,
            )
        raise ValueError(f"不支持的模型类型：{family}")

    def transcribe(self, samples) -> str:
        """Decode one speech segment; serialized because the recognizer is shared."""
        if samples is None or len(samples) == 0:
            return ""
        with self._lock:
            recognizer = self._recognizer
            if recognizer is None:
                raise RuntimeError("语音模型尚未加载")
            stream = recognizer.create_stream()
            stream.accept_waveform(16000, samples)
            recognizer.decode_stream(stream)
            result = getattr(stream, "result", None)
            if result is None:
                result = recognizer.get_result(stream)
            return normalize_text(getattr(result, "text", "") or "")
