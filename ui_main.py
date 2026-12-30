"""Main desktop window for the real-time transcription app."""
from __future__ import annotations

import os
import json
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QColorDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app_paths import APP_NAME, builtin_model_dir, data_dir, resource_dir, transcripts_dir
from asr_engine import (
    FAMILY_LABELS,
    AsrEngine,
    ModelSpec,
    add_user_model,
    all_models,
    builtin_model,
    find_model,
    inspect_model_folder,
    remove_user_model,
)
from audio_sources import AudioSource, enumerate_sources, sources_signature
from session import TranscriptionSession
from ui_overlay import SubtitleOverlay, TEXT_COLORS


DEFAULT_SETTINGS = {
    "model_id": "builtin-sensevoice",
    "selected_source_ids": ["system"],
    "overlay_enabled": True,
    "overlay_font_size": 30,
    "overlay_opacity": 55,
    "overlay_lines": 3,
    "overlay_text_color": "#ffffff",
    "overlay_click_through": False,
    "overlay_pos": None,
    "window_geometry_v2": "",
}

CUSTOM_COLOR_DATA = "__custom_color__"


def normalize_color(value: object, fallback: str = "#ffffff") -> str:
    color = QColor(str(value or ""))
    return color.name(QColor.NameFormat.HexRgb) if color.isValid() else fallback


def color_swatch_icon(hex_color: str) -> QIcon:
    """Small color swatch shown inside the subtitle color selector."""
    pixmap = QPixmap(14, 14)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    color = QColor(normalize_color(hex_color))
    painter.setPen(QPen(QColor("#666666")))
    painter.setBrush(color)
    painter.drawRect(1, 1, 11, 11)
    painter.end()
    return QIcon(pixmap)


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict:
    data = dict(DEFAULT_SETTINGS)
    path = settings_path()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data.update({k: v for k, v in raw.items() if k in DEFAULT_SETTINGS})
        except Exception:
            pass
    return data


def save_settings(settings: dict) -> None:
    try:
        path = settings_path()
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    except Exception:
        pass


STYLESHEET = """
QMainWindow, QWidget#central { background-color: #f0f0f0; }
QLabel { background: transparent; color: #1a1a1a; }
QLabel#appTitle { font-size: 12pt; font-weight: bold; color: #111111; }
QLabel#appSubtitle { color: #666666; }
QLabel#cardTitle { font-weight: bold; color: #111111; }
QLabel#hint { color: #666666; font-size: 8pt; }
QLabel#fieldLabel { color: #333333; }
QLabel#emptySources { color: #777777; }
QLabel#statusPill { border: 1px solid #aaaaaa; border-radius: 2px; padding: 1px 7px; font-size: 8pt; background-color: #f5f5f5; color: #333333; }
QLabel#statusPill[state="running"] { background-color: #e3f3df; border-color: #8ab881; color: #1f5b1a; }
QLabel#statusPill[state="loading"] { background-color: #e5effc; border-color: #9bb7da; color: #194b85; }
QLabel#statusPill[state="stopping"] { background-color: #fff4d5; border-color: #d1b46a; color: #6b4e05; }
QLabel#statusPill[state="error"] { background-color: #fbe5e3; border-color: #d7a19b; color: #9a1b12; }
QLabel#notice { background-color: #fff7d6; border: 1px solid #d4b65c; padding: 3px 6px; color: #4d3b00; }
QLabel#modelStatus { color: #666666; font-size: 8pt; }
QLabel#modelStatus[state="ok"] { color: #2d7428; }
QLabel#modelStatus[state="loading"] { color: #1c5fa8; }
QLabel#modelStatus[state="error"] { color: #b02020; }
QLabel#controlTitle { font-weight: bold; color: #111111; }
QLabel#controlPath { color: #666666; font-size: 8pt; }
QLabel#countLabel { color: #555555; font-size: 8pt; }
QFrame#card { background-color: transparent; border: 1px solid #b8b8b8; border-radius: 0px; }
QScrollArea#sourceScroll { background-color: #ffffff; border: 1px solid #a0a0a0; }
QWidget#sourcesInner { background-color: #ffffff; }
QFrame#sourceRow { background-color: #ffffff; border: none; border-bottom: 1px solid #e2e2e2; border-radius: 0px; }
QFrame#sourceRow[selected="true"] { background-color: #e5f1fb; border-bottom: 1px solid #c9dcec; }
QLabel#sourceLabel { color: #111111; }
QLabel#sourceHint { color: #666666; font-size: 8pt; }
QFrame#sourceRow[selected="true"] QLabel#sourceLabel { color: #000000; }
QFrame#sourceRow[selected="true"] QLabel#sourceHint { color: #445566; }
QPlainTextEdit#transcript { background-color: #ffffff; border: 1px solid #a0a0a0; border-radius: 0px; padding: 3px; color: #111111; selection-background-color: #3399ff; selection-color: #ffffff; }
"""


class LevelMeter(QWidget):
    """Tiny five-bar level indicator for a source row."""

    THRESHOLDS = (0.006, 0.018, 0.045, 0.09, 0.17)
    HEIGHTS = (4, 6, 10, 14, 8)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._level = 0.0
        self.setFixedSize(30, 16)

    def set_level(self, value: float) -> None:
        level = max(0.0, min(1.0, float(value)))
        # small dead band keeps the idle row calm
        if level < 0.003:
            level = 0.0
        if abs(level - self._level) > 0.0005 or level == 0.0:
            self._level = level
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for i, (threshold, height) in enumerate(zip(self.THRESHOLDS, self.HEIGHTS)):
            x = i * 6
            active = self._level >= threshold
            color = QColor("#2e8b3a") if active else QColor("#c9c9c9")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            top = (16 - height) // 2
            painter.drawRect(x, top, 4, height)
        painter.end()


class SourceRow(QFrame):
    toggled = Signal(str, bool)

    def __init__(self, source: AudioSource, checked: bool, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.source = source
        self.setObjectName("sourceRow")
        self.setToolTip(f"{source.label}\n{source.hint}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(6)

        self.checkbox = QCheckBox()
        self.checkbox.setChecked(checked)
        self.checkbox.setToolTip("勾选后点击“开始转写”采集这个音源")
        layout.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignVCenter)

        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.label = QLabel(source.label)
        self.label.setObjectName("sourceLabel")
        self.label.setWordWrap(False)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.hint = QLabel(self._hint_text())
        self.hint.setObjectName("sourceHint")
        self.hint.setWordWrap(False)
        self.hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        texts.addWidget(self.label)
        texts.addWidget(self.hint)
        layout.addLayout(texts, 1)

        self.meter = LevelMeter()
        layout.addWidget(self.meter, 0, Qt.AlignmentFlag.AlignVCenter)
        self._apply_selected()
        self.checkbox.toggled.connect(self._on_toggled)

    def _hint_text(self) -> str:
        source = self.source
        if source.kind == "system":
            return source.hint
        if source.kind == "browser":
            return source.hint + (" · 正在发声" if source.active else " · 尚未发声")
        return source.hint + " · 正在发声"

    def _apply_selected(self) -> None:
        self.setProperty("selected", "true" if self.checkbox.isChecked() else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _on_toggled(self, checked: bool) -> None:
        self._apply_selected()
        self.toggled.emit(self.source.id, checked)

    def is_checked(self) -> bool:
        return self.checkbox.isChecked()

    def set_checked_silently(self, checked: bool) -> None:
        self.checkbox.blockSignals(True)
        self.checkbox.setChecked(checked)
        self.checkbox.blockSignals(False)
        self._apply_selected()

    def set_level(self, level: float) -> None:
        self.meter.set_level(level)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.checkbox.toggle()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = load_settings()
        self.engine = AsrEngine(num_threads=4)
        self.session = TranscriptionSession(self.engine, self)
        self.overlay = SubtitleOverlay()

        self._sources: list[AudioSource] = []
        self._source_by_id: dict[str, AudioSource] = {}
        self._rows: dict[str, SourceRow] = {}
        self._checked_ids: set[str] = set()
        self._sources_signature = None
        self._current_state = "idle"
        self._entry_count = 0
        self._current_record_path = ""
        self._loading_model = False
        self._last_model_error = ""
        self._populating_models = False
        self._updating_overlay = False
        self._custom_color_index = -1
        self._updating_transcript_filter = False
        self._transcript_entries: list[object] = []
        self._last_notice = ""
        self._empty_label: Optional[QLabel] = None

        self.setWindowTitle(APP_NAME)
        self.setObjectName("mainWindow")
        self.setMinimumSize(700, 580)
        self.resize(780, 680)

        icon_path = resource_dir() / "assets" / "app.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._build_ui()
        self._connect_signals()
        self._restore_window_geometry()
        self._restore_controls_from_settings()
        self._refresh_sources(initial=True, force=True)
        self.overlay.apply_settings(self.settings)
        if bool(self.settings.get("overlay_enabled", True)):
            self.overlay.show_idle_placeholder()
            self.overlay.show()
        else:
            self.overlay.hide()

        self._auto_refresh_timer = QTimer(self)
        self._auto_refresh_timer.setInterval(4000)
        self._auto_refresh_timer.timeout.connect(self._auto_refresh_sources)
        self._auto_refresh_timer.start()

        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.setInterval(9000)
        self._notice_timer.timeout.connect(self._hide_notice)

        self._set_status_pill("idle", "待机")
        self._loading_model = True
        self._set_model_status("loading", "正在加载内置模型…")
        self.control_title.setText("正在加载语音模型…")
        self._update_controls()
        QTimer.singleShot(120, self._startup_load_model)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Header ---------------------------------------------------------
        header = QHBoxLayout()
        header.setSpacing(6)
        logo = QLabel()
        logo.setFixedSize(24, 24)
        icon_path = resource_dir() / "assets" / "app.ico"
        if icon_path.is_file():
            logo.setPixmap(QIcon(str(icon_path)).pixmap(QSize(24, 24)))
        else:
            logo.setPixmap(self._make_fallback_logo())
        header.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)

        app_title = QLabel("实时转写")
        app_title.setObjectName("appTitle")
        header.addWidget(app_title)
        subtitle = QLabel("本机离线 · 电脑声音转文字")
        subtitle.setObjectName("appSubtitle")
        header.addWidget(subtitle)
        header.addStretch(1)

        self.status_pill = QLabel("待机")
        self.status_pill.setObjectName("statusPill")
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_pill.setMinimumWidth(54)
        header.addWidget(self.status_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        self.notice_label = QLabel("")
        self.notice_label.setObjectName("notice")
        self.notice_label.setWordWrap(True)
        self.notice_label.hide()
        root.addWidget(self.notice_label)

        # Body: sources on the left, model + overlay on the right
        body = QHBoxLayout()
        body.setSpacing(10)
        root.addLayout(body)

        # Sources --------------------------------------------------------
        source_card = QFrame()
        source_card.setObjectName("card")
        source_card.setFixedWidth(304)
        source_layout = QVBoxLayout(source_card)
        source_layout.setContentsMargins(8, 6, 8, 7)
        source_layout.setSpacing(5)

        source_head = QHBoxLayout()
        source_head.setSpacing(5)
        source_title = QLabel("音源")
        source_title.setObjectName("cardTitle")
        source_tag = QLabel("可多选")
        source_tag.setObjectName("hint")
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setToolTip("重新扫描正在播放声音的应用和浏览器")
        source_head.addWidget(source_title)
        source_head.addWidget(source_tag)
        source_head.addStretch(1)
        source_head.addWidget(self.refresh_btn)
        source_layout.addLayout(source_head)

        source_hint = QLabel("勾选要监听的声音；多选时分别转写并注明来源。")
        source_hint.setObjectName("hint")
        source_hint.setWordWrap(True)
        source_layout.addWidget(source_hint)

        self.source_scroll = QScrollArea()
        self.source_scroll.setObjectName("sourceScroll")
        self.source_scroll.setWidgetResizable(True)
        self.source_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.source_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.source_scroll.setMinimumHeight(150)
        self.source_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.sources_inner = QWidget()
        self.sources_inner.setObjectName("sourcesInner")
        self.source_layout = QVBoxLayout(self.sources_inner)
        self.source_layout.setContentsMargins(0, 0, 0, 0)
        self.source_layout.setSpacing(0)
        self.source_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.source_scroll.setWidget(self.sources_inner)
        source_layout.addWidget(self.source_scroll, 1)

        source_footer = QLabel("Chrome / Edge 按整个浏览器监听，不采集麦克风。")
        source_footer.setObjectName("hint")
        source_footer.setWordWrap(True)
        source_layout.addWidget(source_footer)
        body.addWidget(source_card)

        right_column = QVBoxLayout()
        right_column.setSpacing(8)
        body.addLayout(right_column, 1)

        # Model ----------------------------------------------------------
        model_card = QFrame()
        model_card.setObjectName("card")
        model_layout = QVBoxLayout(model_card)
        model_layout.setContentsMargins(8, 6, 8, 7)
        model_layout.setSpacing(5)
        model_head = QHBoxLayout()
        model_head.setSpacing(5)
        model_title = QLabel("识别模型")
        model_title.setObjectName("cardTitle")
        self.model_status_label = QLabel("")
        self.model_status_label.setObjectName("modelStatus")
        self.add_model_btn = QPushButton("添加模型…")
        self.add_model_btn.setToolTip("导入一个解压好的 sherpa-onnx 本地模型文件夹")
        self.remove_model_btn = QPushButton("移除")
        self.remove_model_btn.setToolTip("只从列表移除，不会删除模型文件")
        model_head.addWidget(model_title)
        model_head.addWidget(self.model_status_label)
        model_head.addStretch(1)
        model_head.addWidget(self.add_model_btn)
        model_head.addWidget(self.remove_model_btn)
        model_layout.addLayout(model_head)

        self.model_combo = QComboBox()
        self.model_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.model_combo.setToolTip("切换本机已有的识别模型")
        model_layout.addWidget(self.model_combo)

        self.model_info_label = QLabel("")
        self.model_info_label.setObjectName("hint")
        self.model_info_label.setWordWrap(True)
        model_layout.addWidget(self.model_info_label)
        right_column.addWidget(model_card)

        # Subtitle overlay settings -------------------------------------
        overlay_card = QFrame()
        overlay_card.setObjectName("card")
        overlay_layout = QVBoxLayout(overlay_card)
        overlay_layout.setContentsMargins(8, 6, 8, 7)
        overlay_layout.setSpacing(5)
        overlay_head = QHBoxLayout()
        overlay_head.setSpacing(5)
        overlay_title = QLabel("字幕浮窗")
        overlay_title.setObjectName("cardTitle")
        overlay_tag = QLabel("置顶 · 可缩放")
        overlay_tag.setObjectName("hint")
        self.overlay_check = QCheckBox("显示字幕窗")
        overlay_head.addWidget(overlay_title)
        overlay_head.addWidget(overlay_tag)
        overlay_head.addStretch(1)
        overlay_head.addWidget(self.overlay_check)
        overlay_layout.addLayout(overlay_head)

        overlay_row1 = QHBoxLayout()
        overlay_row1.setSpacing(4)
        font_label = QLabel("字号")
        font_label.setObjectName("fieldLabel")
        self.overlay_font_spin = QSpinBox()
        self.overlay_font_spin.setRange(18, 56)
        self.overlay_font_spin.setSuffix(" px")
        self.overlay_font_spin.setToolTip(
            "字幕文字大小，范围 18–56 px。\n"
            "背景会随字号等比缩放；也可以拖动浮窗右下角直接调整，字号会一起变化。"
        )
        self.overlay_font_spin.setFixedWidth(72)
        color_label = QLabel("文字")
        color_label.setObjectName("fieldLabel")
        self.overlay_color_combo = QComboBox()
        for hex_color, label in TEXT_COLORS.items():
            self.overlay_color_combo.addItem(color_swatch_icon(hex_color), label, hex_color)
        self.overlay_color_combo.addItem("自定义…", CUSTOM_COLOR_DATA)
        self.overlay_color_combo.setToolTip("字幕文字颜色：可选预设颜色，或点“自定义…”打开调色盘")
        self.overlay_color_combo.setFixedWidth(100)
        lines_label = QLabel("行数")
        lines_label.setObjectName("fieldLabel")
        self.overlay_lines_spin = QSpinBox()
        self.overlay_lines_spin.setRange(1, 4)
        self.overlay_lines_spin.setSuffix(" 行")
        self.overlay_lines_spin.setToolTip(
            "最多保留几条最近的识别结果；背景大小只随字号变化，放不下的旧结果不在浮窗显示"
        )
        self.overlay_lines_spin.setFixedWidth(64)
        overlay_row1.addWidget(font_label)
        overlay_row1.addWidget(self.overlay_font_spin)
        overlay_row1.addSpacing(6)
        overlay_row1.addWidget(color_label)
        overlay_row1.addWidget(self.overlay_color_combo)
        overlay_row1.addSpacing(6)
        overlay_row1.addWidget(lines_label)
        overlay_row1.addWidget(self.overlay_lines_spin)
        overlay_row1.addStretch(1)
        overlay_layout.addLayout(overlay_row1)

        overlay_row2 = QHBoxLayout()
        overlay_row2.setSpacing(4)
        opacity_label = QLabel("背景")
        opacity_label.setObjectName("fieldLabel")
        self.overlay_opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.overlay_opacity_slider.setRange(0, 85)
        self.overlay_opacity_slider.setSingleStep(5)
        self.overlay_opacity_slider.setPageStep(5)
        self.overlay_opacity_slider.setFixedWidth(130)
        self.overlay_opacity_slider.setToolTip("字幕窗底色的深浅，越往右越深")
        self.overlay_opacity_value = QLabel("55%")
        self.overlay_opacity_value.setObjectName("hint")
        self.overlay_opacity_value.setFixedWidth(30)
        self.overlay_opacity_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.overlay_click_check = QCheckBox("鼠标穿透")
        self.overlay_click_check.setToolTip(
            "开启后鼠标会直接穿过字幕窗；需要拖动或关闭时请先取消勾选。\n"
            "取消勾选后按住字幕窗可拖动位置，拖右下角可以缩放背景和字号，位置和大小会自动记住。"
        )
        overlay_row2.addWidget(opacity_label)
        overlay_row2.addWidget(self.overlay_opacity_slider)
        overlay_row2.addWidget(self.overlay_opacity_value)
        overlay_row2.addSpacing(8)
        overlay_row2.addWidget(self.overlay_click_check)
        overlay_row2.addStretch(1)
        overlay_layout.addLayout(overlay_row2)
        right_column.addWidget(overlay_card)
        right_column.addStretch(1)

        # Controls -------------------------------------------------------
        control_layout = QVBoxLayout()
        control_layout.setContentsMargins(0, 0, 0, 0)
        control_layout.setSpacing(4)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.start_btn = QPushButton("开始转写")
        self.start_btn.setObjectName("primaryButton")
        self.start_btn.setMinimumHeight(26)
        self.start_btn.setMinimumWidth(94)
        self.start_btn.setToolTip("开始采集所选音源并生成一份新的 TXT（快捷键 Ctrl+Enter）")
        self.stop_btn = QPushButton("停止并保存")
        self.stop_btn.setObjectName("stopButton")
        self.stop_btn.setMinimumHeight(26)
        self.stop_btn.setMinimumWidth(94)
        self.stop_btn.setToolTip("停止采集，等当前语句识别完成后保存 TXT")
        controls.addWidget(self.start_btn)
        controls.addWidget(self.stop_btn)
        controls.addStretch(1)

        self.open_last_btn = QPushButton("打开本次 TXT")
        self.open_last_btn.setMinimumHeight(26)
        self.open_last_btn.setToolTip("用系统默认的文本编辑器打开本次生成的 TXT")
        self.open_last_btn.setEnabled(False)
        self.open_folder_btn = QPushButton("记录文件夹")
        self.open_folder_btn.setMinimumHeight(26)
        self.open_folder_btn.setToolTip("打开“文档\\实时转写记录”文件夹，查看所有历史记录")
        controls.addWidget(self.open_last_btn)
        controls.addWidget(self.open_folder_btn)
        control_layout.addLayout(controls)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.control_title = QLabel("准备就绪")
        self.control_title.setObjectName("controlTitle")
        self.control_path = QLabel("每次开始都会新建一份独立 TXT，保存在 文档\\实时转写记录")
        self.control_path.setObjectName("controlPath")
        self.control_path.setWordWrap(False)
        self.control_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.control_path.setMinimumWidth(0)
        status_row.addWidget(self.control_title)
        status_row.addWidget(self.control_path, 1)
        control_layout.addLayout(status_row)
        root.addLayout(control_layout)

        # Transcript -----------------------------------------------------
        transcript_card = QFrame()
        transcript_card.setObjectName("card")
        transcript_layout = QVBoxLayout(transcript_card)
        transcript_layout.setContentsMargins(8, 6, 8, 8)
        transcript_layout.setSpacing(5)
        transcript_head = QHBoxLayout()
        transcript_head.setSpacing(6)
        transcript_title = QLabel("本次文字记录")
        transcript_title.setObjectName("cardTitle")
        self.count_label = QLabel("本次 0 段")
        self.count_label.setObjectName("countLabel")
        filter_label = QLabel("音源")
        filter_label.setObjectName("fieldLabel")
        self.transcript_filter_combo = QComboBox()
        self.transcript_filter_combo.addItem("全部音源", "")
        self.transcript_filter_combo.setFixedWidth(190)
        self.transcript_filter_combo.setToolTip("筛看某个音源的文字；只影响屏幕显示，TXT 仍保留全部记录")
        self.transcript_filter_combo.setEnabled(False)
        transcript_note = QLabel("时间 · 音源 · 文字")
        transcript_note.setObjectName("hint")
        transcript_head.addWidget(transcript_title)
        transcript_head.addWidget(self.count_label)
        transcript_head.addStretch(1)
        transcript_head.addWidget(filter_label)
        transcript_head.addWidget(self.transcript_filter_combo)
        transcript_head.addSpacing(4)
        transcript_head.addWidget(transcript_note)
        transcript_layout.addLayout(transcript_head)

        self.transcript_edit = QPlainTextEdit()
        self.transcript_edit.setObjectName("transcript")
        self.transcript_edit.setReadOnly(True)
        self.transcript_edit.setUndoRedoEnabled(False)
        self.transcript_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.transcript_edit.setMinimumHeight(120)
        self.transcript_edit.setPlaceholderText(
            "点击“开始转写”后，识别文字会显示在这里。\n"
            "每次开始都会单独保存一份 TXT。"
        )
        transcript_layout.addWidget(self.transcript_edit, 1)
        root.addWidget(transcript_card, 1)

    def _make_fallback_logo(self) -> QPixmap:
        pixmap = QPixmap(24, 24)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#2b6f8a"))
        painter.drawRoundedRect(0, 0, 24, 24, 3, 3)
        painter.setBrush(QColor("#ffffff"))
        for x, h in ((5, 6), (9, 10), (13, 14), (17, 9)):
            painter.drawRect(x, 16 - h // 2, 2, h)
        painter.end()
        return pixmap

    def _connect_signals(self) -> None:
        self.session.entry_added.connect(self._on_entry_added)
        self.session.level_changed.connect(self._on_level_changed)
        self.session.source_error.connect(self._on_source_error)
        self.session.source_finished.connect(self._on_source_finished)
        self.session.state_changed.connect(self._on_state_changed)
        self.session.session_started.connect(self._on_session_started)
        self.session.session_finished.connect(self._on_session_finished)
        self.overlay.position_changed.connect(self._on_overlay_moved)
        self.overlay.size_changed.connect(self._on_overlay_resized)

        self.refresh_btn.clicked.connect(self._on_refresh_clicked)
        self.add_model_btn.clicked.connect(self._on_add_model)
        self.remove_model_btn.clicked.connect(self._on_remove_model)
        self.model_combo.currentIndexChanged.connect(self._on_model_combo_changed)
        self.start_btn.clicked.connect(self._on_start_clicked)
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        self.open_last_btn.clicked.connect(self._on_open_last)
        self.open_folder_btn.clicked.connect(self._on_open_folder)

        self.overlay_check.toggled.connect(self._on_overlay_toggled)
        self.overlay_font_spin.valueChanged.connect(self._on_overlay_setting_changed)
        self.overlay_opacity_slider.valueChanged.connect(self._on_overlay_setting_changed)
        self.overlay_lines_spin.valueChanged.connect(self._on_overlay_setting_changed)
        self.overlay_color_combo.currentIndexChanged.connect(self._on_overlay_color_changed)
        self.overlay_click_check.toggled.connect(self._on_overlay_setting_changed)
        self.transcript_filter_combo.currentIndexChanged.connect(self._on_transcript_filter_changed)

    # ------------------------------------------------------------------
    # Settings / initial UI state
    # ------------------------------------------------------------------
    def _restore_controls_from_settings(self) -> None:
        self._updating_overlay = True
        try:
            self.overlay_check.setChecked(bool(self.settings.get("overlay_enabled", True)))
            font_size = max(18, min(56, int(self.settings.get("overlay_font_size", 30))))
            self.overlay_font_spin.setValue(font_size)
            opacity = max(0, min(85, int(self.settings.get("overlay_opacity", 55))))
            self.overlay_opacity_slider.setValue(opacity)
            self.overlay_opacity_value.setText(f"{opacity}%")
            lines = max(1, min(4, int(self.settings.get("overlay_lines", 3))))
            self.overlay_lines_spin.setValue(lines)
            self._apply_color_choice(str(self.settings.get("overlay_text_color", "#ffffff")))
            self.overlay_click_check.setChecked(bool(self.settings.get("overlay_click_through", False)))
        except Exception:
            pass
        finally:
            self._updating_overlay = False

    def _restore_window_geometry(self) -> None:
        geometry = self.settings.get("window_geometry_v2", "")
        restored = False
        if isinstance(geometry, str) and geometry:
            try:
                restored = self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))
            except Exception:
                restored = False
        if not restored:
            screen = QApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                self.move(avail.center() - self.rect().center())

    def _save_all_settings(self) -> None:
        try:
            self.settings["window_geometry_v2"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
        except Exception:
            pass
        save_settings(self.settings)

    # ------------------------------------------------------------------
    # Sources
    # ------------------------------------------------------------------
    def _refresh_sources(self, initial: bool = False, force: bool = False) -> None:
        if self.session.running:
            return
        sources = enumerate_sources()
        signature = sources_signature(sources)
        if not initial and not force and signature == self._sources_signature:
            return

        if self._rows:
            checked = {sid for sid, row in self._rows.items() if row.is_checked()}
        else:
            saved = self.settings.get("selected_source_ids")
            checked = set(saved) if isinstance(saved, list) else {"system"}
        available_ids = {source.id for source in sources}
        checked &= available_ids
        self._checked_ids = set(checked)

        # Clear existing widgets.
        while self.source_layout.count():
            item = self.source_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._rows = {}
        self._empty_label = None

        self._sources = sources
        self._source_by_id = {source.id: source for source in sources}
        self._sources_signature = signature

        if not sources:
            self._empty_label = QLabel("暂时没有可监听的音源。\n请先打开有声音的视频或通话，再点击“刷新”。")
            self._empty_label.setObjectName("emptySources")
            self._empty_label.setWordWrap(True)
            self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._empty_label.setMinimumHeight(110)
            self.source_layout.addWidget(self._empty_label)
        else:
            for source in sources:
                row = SourceRow(source, source.id in checked)
                row.toggled.connect(self._on_source_toggled)
                self.source_layout.addWidget(row)
                self._rows[source.id] = row
        self._update_controls()

    def _auto_refresh_sources(self) -> None:
        if self.session.running or self._current_state != "idle":
            return
        try:
            self._refresh_sources()
        except Exception:
            pass

    def _on_refresh_clicked(self) -> None:
        if self.session.running:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._refresh_sources(force=True)
            self._show_notice("音源列表已刷新。")
        except Exception as exc:
            self._show_notice(f"刷新音源列表失败：{exc}")
        finally:
            QApplication.restoreOverrideCursor()

    def _on_source_toggled(self, source_id: str, checked: bool) -> None:
        if self.session.running:
            # Defensive: restore once recording has started.
            row = self._rows.get(source_id)
            if row is not None:
                row.set_checked_silently(not checked)
            return
        if checked:
            self._checked_ids.add(source_id)
        else:
            self._checked_ids.discard(source_id)
        self.settings["selected_source_ids"] = sorted(self._checked_ids)
        save_settings(self.settings)
        self._hide_notice_if_selection_complaint()

    def _hide_notice_if_selection_complaint(self) -> None:
        if self._checked_ids and "至少勾选" in self._last_notice:
            self._hide_notice()

    # ------------------------------------------------------------------
    # Models
    # ------------------------------------------------------------------
    def _set_model_loading_ui(self, loading: bool, text: str = "") -> None:
        self._loading_model = loading
        if text:
            self.model_status_label.setText(text)
            self.model_status_label.setProperty("state", "loading")
            self.model_status_label.style().unpolish(self.model_status_label)
            self.model_status_label.style().polish(self.model_status_label)
        if loading:
            self._set_status_pill("loading", "正在加载")
            self.control_title.setText("正在加载语音模型…")
        self._update_controls()

    def _set_model_status(self, state: str, text: str) -> None:
        self.model_status_label.setText(text)
        self.model_status_label.setProperty("state", state)
        self.model_status_label.style().unpolish(self.model_status_label)
        self.model_status_label.style().polish(self.model_status_label)

    def _startup_load_model(self) -> None:
        self._loading_model = False
        self._reload_model_list(select_id=str(self.settings.get("model_id") or "builtin-sensevoice"))
        spec = self._combo_spec()
        if spec is None:
            spec = builtin_model()
        if self._try_load_model(spec):
            self.settings["model_id"] = spec.id
            save_settings(self.settings)
            self._set_model_info(spec)
            self._set_model_status("ok", "已就绪 · CPU 4 线程")
            self._after_model_idle()
            return
        error = self._last_model_error
        built_in = builtin_model()
        if spec.id != built_in.id and self._try_load_model(built_in):
            self._reload_model_list(select_id=built_in.id)
            self.settings["model_id"] = built_in.id
            save_settings(self.settings)
            self._set_model_info(built_in)
            self._set_model_status("ok", "已就绪 · CPU 4 线程（已切回内置模型）")
            self._after_model_idle()
            QMessageBox.warning(
                self,
                "模型加载失败",
                f"上次选择的模型无法加载，已自动切回内置模型。\n\n原因：{error}",
            )
            return
        self._set_model_info(spec)
        self._set_model_status("error", "内置模型加载失败")
        self._set_status_pill("error", "模型异常")
        self.control_title.setText("语音模型加载失败，请查看提示")
        self._update_controls()
        QMessageBox.critical(
            self,
            "内置模型加载失败",
            f"无法加载内置的语音识别模型，暂时不能开始转写。\n\n{error}\n\n"
            "可以尝试重新打开应用；如果仍然失败，请检查解压后的 models 文件夹是否完整。",
        )

    def _reload_model_list(self, select_id: str = "") -> None:
        self._populating_models = True
        try:
            self.model_combo.clear()
            for spec in all_models():
                suffix = "" if spec.builtin else f" · {FAMILY_LABELS.get(spec.family, spec.family)}"
                self.model_combo.addItem(f"{spec.name}{suffix}", spec.id)
            index = self.model_combo.findData(select_id)
            if index < 0:
                index = 0
            self.model_combo.setCurrentIndex(index)
        finally:
            self._populating_models = False
        self._update_model_controls()

    def _combo_spec(self) -> Optional[ModelSpec]:
        model_id = self.model_combo.currentData()
        if not model_id:
            return None
        return find_model(str(model_id))

    def _set_combo_to(self, model_id: str) -> None:
        self._populating_models = True
        try:
            index = self.model_combo.findData(model_id)
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
        finally:
            self._populating_models = False
        self._update_model_controls()

    def _set_model_info(self, spec: ModelSpec) -> None:
        if spec.builtin:
            self.model_info_label.setText("SenseVoice Small · 中英日韩粤 · 自动标点")
            self.model_info_label.setToolTip(
                "支持中文、英文、日文、韩文、粤语，自动添加标点与数字。\n"
                + str(spec.origin)
            )
        else:
            family = FAMILY_LABELS.get(spec.family, spec.family)
            self.model_info_label.setText(f"已导入 · {family} 模型（可在上方切换）")
            self.model_info_label.setToolTip(str(spec.origin))

    def _try_load_model(self, spec: ModelSpec) -> bool:
        if self._loading_model:
            return False
        self._loading_model = True
        self._set_status_pill("loading", "正在加载")
        self.control_title.setText(f"正在加载模型：{spec.name}…")
        self._set_model_status("loading", "正在加载…")
        self._update_controls()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            self.engine.load(spec)
            self._last_model_error = ""
            return True
        except Exception as exc:
            self._last_model_error = str(exc)
            return False
        finally:
            QApplication.restoreOverrideCursor()
            self._loading_model = False

    def _after_model_idle(self) -> None:
        self._set_status_pill("idle", "待机")
        if self._current_state == "idle":
            self.control_title.setText("准备就绪")
        self._update_controls()

    def _update_model_controls(self) -> None:
        spec = self._combo_spec()
        can_edit = not self._loading_model and not self.session.running
        self.model_combo.setEnabled(can_edit)
        self.add_model_btn.setEnabled(can_edit)
        self.remove_model_btn.setEnabled(can_edit and spec is not None and not spec.builtin)

    def _on_model_combo_changed(self, _index: int) -> None:
        if self._populating_models:
            return
        spec = self._combo_spec()
        if spec is None:
            return
        if self.session.running or self._loading_model:
            if self.engine.spec is not None:
                self._set_combo_to(self.engine.spec.id)
            return
        if self.engine.loaded and self.engine.spec is not None and self.engine.spec.id == spec.id:
            self._set_model_info(spec)
            self._update_model_controls()
            return
        if self._try_load_model(spec):
            self.settings["model_id"] = spec.id
            save_settings(self.settings)
            self._set_model_info(spec)
            self._set_model_status("ok", "已就绪 · CPU 4 线程")
            self._after_model_idle()
            return
        error = self._last_model_error
        old_id = self.engine.spec.id if self.engine.spec is not None else "builtin-sensevoice"
        self._set_combo_to(old_id)
        old_spec = self.engine.spec
        if old_spec is not None:
            self._set_model_info(old_spec)
        self._set_model_status("ok", "已就绪 · CPU 4 线程" if self.engine.loaded else "未加载")
        self._after_model_idle()
        QMessageBox.warning(
            self,
            "模型加载失败",
            f"“{spec.name}”无法加载，已保留原来的模型。\n\n{error}",
        )

    def _on_add_model(self) -> None:
        if self.session.running or self._loading_model:
            return
        folder = QFileDialog.getExistingDirectory(
            self,
            "选择已解压的 sherpa-onnx 模型文件夹",
            str(Path.home() / "Downloads"),
        )
        if not folder:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            detected = inspect_model_folder(folder)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "无法识别这个模型", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()

        name, ok = QInputDialog.getText(
            self,
            "添加模型",
            "给这个模型起一个名字（方便在列表里分辨）：",
            text=detected.name,
        )
        if not ok or not name.strip():
            return
        language = detected.language
        if detected.family == "whisper":
            language, ok = QInputDialog.getText(
                self,
                "Whisper 语言",
                "识别语言代码（如 zh、en、ja、ko；自动检测填 auto）：",
                text=language or "auto",
            )
            if not ok:
                return
            language = language.strip() or "auto"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            spec = add_user_model(folder, name, language)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "添加模型失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()

        self._reload_model_list(select_id=spec.id)
        if self._try_load_model(spec):
            self.settings["model_id"] = spec.id
            save_settings(self.settings)
            self._set_model_info(spec)
            self._set_model_status("ok", "已就绪 · CPU 4 线程")
            self._after_model_idle()
            self._show_notice(f"已添加并切换到模型“{spec.name}”。")
        else:
            error = self._last_model_error
            old_id = self.engine.spec.id if self.engine.spec is not None else "builtin-sensevoice"
            self._set_combo_to(old_id)
            if self.engine.spec is not None:
                self._set_model_info(self.engine.spec)
            self._set_model_status("ok", "已就绪 · CPU 4 线程" if self.engine.loaded else "未加载")
            self._after_model_idle()
            QMessageBox.warning(
                self,
                "模型无法加载",
                f"模型“{spec.name}”已记录，但暂时加载失败，已保留原来的模型。\n\n{error}",
            )

    def _on_remove_model(self) -> None:
        if self.session.running or self._loading_model:
            return
        spec = self._combo_spec()
        if spec is None or spec.builtin:
            return
        answer = QMessageBox.question(
            self,
            "移除模型",
            f"从列表中移除“{spec.name}”？\n\n只会移除记录，不会删除电脑里的模型文件。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        was_active = self.engine.spec is not None and self.engine.spec.id == spec.id
        try:
            remove_user_model(spec.id)
        except Exception as exc:
            QMessageBox.warning(self, "移除失败", str(exc))
            return
        built_in = builtin_model()
        if was_active:
            self.engine.unload()
            self._reload_model_list(select_id=built_in.id)
            if self._try_load_model(built_in):
                self.settings["model_id"] = built_in.id
                save_settings(self.settings)
                self._set_model_info(built_in)
                self._set_model_status("ok", "已就绪 · CPU 4 线程")
                self._after_model_idle()
            else:
                self._set_model_status("error", "内置模型加载失败")
                self._update_controls()
        else:
            self._reload_model_list(select_id=self.engine.spec.id if self.engine.spec else built_in.id)
        self._show_notice(f"已从列表移除“{spec.name}”，模型文件仍然保留。")

    # ------------------------------------------------------------------
    # Overlay settings
    # ------------------------------------------------------------------
    def _on_overlay_toggled(self, checked: bool) -> None:
        if self._updating_overlay:
            return
        self.settings["overlay_enabled"] = checked
        save_settings(self.settings)
        if checked:
            self.overlay.apply_settings(self.settings)
            if self._current_state == "running":
                if not self.overlay._entries:
                    self.overlay.clear_entries()
            else:
                self.overlay.show_idle_placeholder()
            self.overlay.show()
            self.overlay.raise_()
        else:
            self.overlay.hide()

    def _on_overlay_setting_changed(self, *_args) -> None:
        if self._updating_overlay:
            return
        self.settings["overlay_font_size"] = int(self.overlay_font_spin.value())
        self.settings["overlay_opacity"] = int(self.overlay_opacity_slider.value())
        self.settings["overlay_lines"] = int(self.overlay_lines_spin.value())
        self.settings["overlay_text_color"] = normalize_color(
            self.overlay_color_combo.currentData(),
            normalize_color(self.settings.get("overlay_text_color", "#ffffff")),
        )
        self.settings["overlay_click_through"] = bool(self.overlay_click_check.isChecked())
        self.overlay_opacity_value.setText(f"{self.settings['overlay_opacity']}%")
        save_settings(self.settings)
        self.overlay.apply_settings(self.settings)

    # ------------------------------------------------------------------
    # Subtitle colour selection
    # ------------------------------------------------------------------
    def _apply_color_choice(self, color: str) -> None:
        normalized = normalize_color(color)
        index = self.overlay_color_combo.findData(normalized)
        if index < 0:
            index = self._ensure_custom_color_item(normalized)
        self.overlay_color_combo.setCurrentIndex(index)

    def _ensure_custom_color_item(self, hex_color: str) -> int:
        label = hex_color.upper()
        if self._custom_color_index < 0:
            sentinel = self.overlay_color_combo.findData(CUSTOM_COLOR_DATA)
            if sentinel < 0:
                self.overlay_color_combo.addItem("自定义…", CUSTOM_COLOR_DATA)
                sentinel = self.overlay_color_combo.count() - 1
            self.overlay_color_combo.insertItem(
                sentinel, color_swatch_icon(hex_color), label, hex_color
            )
            self._custom_color_index = sentinel
        else:
            self.overlay_color_combo.setItemText(self._custom_color_index, label)
            self.overlay_color_combo.setItemIcon(
                self._custom_color_index, color_swatch_icon(hex_color)
            )
            self.overlay_color_combo.setItemData(self._custom_color_index, hex_color)
        return self._custom_color_index

    def _on_overlay_color_changed(self, _index: int) -> None:
        if self._updating_overlay:
            return
        data = str(self.overlay_color_combo.currentData() or "")
        if data != CUSTOM_COLOR_DATA:
            self._on_overlay_setting_changed()
            return
        previous = normalize_color(self.settings.get("overlay_text_color", "#ffffff"))
        chosen = QColorDialog.getColor(QColor(previous), self, "选择字幕文字颜色")
        valid = chosen.isValid()
        self._updating_overlay = True
        try:
            self._apply_color_choice(
                chosen.name(QColor.NameFormat.HexRgb) if valid else previous
            )
        finally:
            self._updating_overlay = False
        if valid:
            self._on_overlay_setting_changed()

    def _on_overlay_moved(self, x: int, y: int) -> None:
        self.settings["overlay_pos"] = [int(x), int(y)]
        save_settings(self.settings)

    def _on_overlay_resized(self, font_size: int) -> None:
        """Keep the font control in sync when the overlay is resized by mouse."""
        self.settings["overlay_font_size"] = int(font_size)
        save_settings(self.settings)
        self._updating_overlay = True
        try:
            self.overlay_font_spin.setValue(int(font_size))
        finally:
            self._updating_overlay = False

    # ------------------------------------------------------------------
    # Recording lifecycle
    # ------------------------------------------------------------------
    def _selected_sources(self) -> list[AudioSource]:
        return [source for source in self._sources if source.id in self._checked_ids]

    def _reset_transcript_view(self) -> None:
        self._transcript_entries.clear()
        self._updating_transcript_filter = True
        try:
            self.transcript_filter_combo.clear()
            self.transcript_filter_combo.addItem("全部音源", "")
            self.transcript_filter_combo.setCurrentIndex(0)
        finally:
            self._updating_transcript_filter = False
        self.transcript_edit.clear()
        self._update_transcript_count()

    def _remember_transcript_source(self, source_id: str, source_label: str) -> None:
        if not source_id:
            return
        index = self.transcript_filter_combo.findData(source_id)
        if index < 0:
            self.transcript_filter_combo.addItem(source_label, source_id)
            index = self.transcript_filter_combo.count() - 1
        else:
            self.transcript_filter_combo.setItemText(index, source_label)
        self.transcript_filter_combo.setItemData(
            index, source_label, Qt.ItemDataRole.ToolTipRole
        )

    def _transcript_filter_id(self) -> str:
        return str(self.transcript_filter_combo.currentData() or "")

    def _entry_matches_transcript_filter(self, entry: object) -> bool:
        filter_id = self._transcript_filter_id()
        return not filter_id or str(getattr(entry, "source_id", "")) == filter_id

    @staticmethod
    def _format_transcript_entry(entry: object) -> str:
        return f"{entry.time_text}  [{entry.source_label}]  {entry.text}"

    def _append_transcript_entry_to_view(self, entry: object) -> None:
        try:
            line = self._format_transcript_entry(entry)
        except Exception:
            return
        self.transcript_edit.appendPlainText(line)
        cursor = self.transcript_edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.transcript_edit.setTextCursor(cursor)
        self.transcript_edit.ensureCursorVisible()

    def _on_transcript_filter_changed(self, _index: int) -> None:
        if self._updating_transcript_filter:
            return
        self._render_transcript()

    def _render_transcript(self) -> None:
        lines: list[str] = []
        for entry in self._transcript_entries:
            if not self._entry_matches_transcript_filter(entry):
                continue
            try:
                lines.append(self._format_transcript_entry(entry))
            except Exception:
                continue
        self.transcript_edit.setPlainText("\n".join(lines))
        cursor = self.transcript_edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.transcript_edit.setTextCursor(cursor)
        self.transcript_edit.ensureCursorVisible()
        self._update_transcript_count()

    def _update_transcript_count(self) -> None:
        total = len(self._transcript_entries)
        filter_id = self._transcript_filter_id()
        if filter_id:
            visible = sum(
                1
                for entry in self._transcript_entries
                if str(getattr(entry, "source_id", "")) == filter_id
            )
            self.count_label.setText(f"显示 {visible} / 共 {total} 段")
        else:
            self.count_label.setText(f"本次 {total} 段")
        self.transcript_filter_combo.setEnabled(total > 0)

    def _on_start_clicked(self) -> None:
        if self._current_state != "idle" or self._loading_model or not self.engine.loaded:
            return
        if self.engine.spec is None:
            return
        selected = self._selected_sources()
        if not selected:
            self._show_notice("请先在左侧至少勾选一个音源，再点击“开始转写”。")
            return
        self._hide_notice()
        self._entry_count = 0
        self._current_record_path = ""
        self._reset_transcript_view()
        self.control_path.setText("正在创建本次的 TXT…")
        self.control_title.setText("正在启动音频采集…")
        self.open_last_btn.setEnabled(False)

        self.overlay.apply_settings(self.settings)
        if self.overlay_check.isChecked():
            self.overlay.clear_entries()
            self.overlay.show()
            self.overlay.raise_()
        try:
            self.session.start(selected, self.engine.spec.name)
        except Exception as exc:
            QMessageBox.warning(self, "无法开始转写", str(exc))
            self.control_title.setText("准备就绪")
            self.control_path.setText("每次开始都会新建一份独立 TXT，保存在 文档\\实时转写记录")
            if self.overlay_check.isChecked():
                self.overlay.show_idle_placeholder()
            self._update_controls()

    def _on_stop_clicked(self) -> None:
        if not self.session.running:
            return
        try:
            self.session.stop()
        except Exception as exc:
            self._show_notice(f"停止时出现异常：{exc}")

    def _on_state_changed(self, state: str) -> None:
        self._current_state = state
        if state == "starting":
            self._set_status_pill("loading", "正在启动")
            self.control_title.setText("正在启动音频采集…")
        elif state == "running":
            self._set_status_pill("running", "识别中")
            self.control_title.setText("正在转写，边听边写…")
        elif state == "stopping":
            self._set_status_pill("stopping", "正在保存")
            self.control_title.setText("正在收尾并保存本次文字…")
        elif state == "idle":
            if self._loading_model:
                self._set_status_pill("loading", "正在加载")
            elif not self.engine.loaded:
                self._set_status_pill("error", "模型异常")
            else:
                self._set_status_pill("idle", "待机")
            if not self._entry_count and not self._current_record_path:
                self.control_title.setText("准备就绪")
        self._update_controls()

    def _on_session_started(self, info: object) -> None:
        data = info if isinstance(info, dict) else {}
        path = str(data.get("path") or "")
        self._current_record_path = path
        self._entry_count = len(self._transcript_entries)
        self._update_transcript_count()
        self.control_path.setText(f"正在写入：{Path(path).name}" if path else "正在写入本次 TXT…")
        self.control_title.setText("正在转写，边听边写…")
        self.open_last_btn.setEnabled(False)
        if self.overlay_check.isChecked() and not self.overlay.isVisible():
            self.overlay.show()
            self.overlay.raise_()
        self._hide_notice()
        self._update_controls()

    def _on_session_finished(self, info: object) -> None:
        data = info if isinstance(info, dict) else {}
        path = str(data.get("path") or self._current_record_path)
        entries = int(data.get("entries") or 0)
        self._current_record_path = path
        self._entry_count = entries
        self._update_transcript_count()
        if entries:
            self.control_title.setText(f"已保存 · 本次共 {entries} 段文字")
        else:
            self.control_title.setText("已保存 · 本次没有识别到文字")
        self.control_path.setText(f"已保存：{Path(path).name}" if path else "本次记录已停止")
        self.open_last_btn.setEnabled(bool(path and Path(path).is_file()))
        if self.overlay_check.isChecked():
            self.overlay.show_idle_placeholder("转写已停止，点击“开始转写”继续")
        if not entries:
            self._show_notice("本次没有识别到文字。请确认所选应用正在发声；如果看视频说话，可以把字幕窗设置成更适合阅读的大小。")
        self._update_controls()

    def _on_entry_added(self, entry: object) -> None:
        try:
            source_id = str(entry.source_id)
            source_label = entry.source_label
        except Exception:
            return
        self._transcript_entries.append(entry)
        self._remember_transcript_source(source_id, str(source_label))
        if self._entry_matches_transcript_filter(entry):
            self._append_transcript_entry_to_view(entry)
        self._update_transcript_count()
        self._entry_count += 1
        if self._current_state == "running":
            self.control_title.setText(f"正在转写 · 已识别 {self._entry_count} 段")
        self.overlay.add_entry(entry)

    def _on_level_changed(self, source_id: str, level: float) -> None:
        row = self._rows.get(source_id)
        if row is not None:
            row.set_level(level)

    def _on_source_finished(self, source_id: str) -> None:
        row = self._rows.get(source_id)
        if row is not None:
            row.set_level(0.0)

    def _on_source_error(self, source_id: str, message: str) -> None:
        label = ""
        row = self._rows.get(source_id)
        if row is not None:
            label = row.source.label
        text = str(message)
        if label and label not in text:
            text = f"{label}：{text}"
        self._show_notice(text)

    def _on_open_last(self) -> None:
        path = self._current_record_path
        if not path or not Path(path).is_file():
            self._show_notice("本次还没有生成可以打开的 TXT 文件。")
            return
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception as exc:
            self._show_notice(f"无法打开 TXT：{exc}")

    def _on_open_folder(self) -> None:
        try:
            folder = transcripts_dir()
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except Exception as exc:
            self._show_notice(f"无法打开记录文件夹：{exc}")

    # ------------------------------------------------------------------
    # Controls / notice / status
    # ------------------------------------------------------------------
    def _update_controls(self) -> None:
        idle = self._current_state == "idle" and not self._loading_model
        self.start_btn.setEnabled(idle and self.engine.loaded)
        self.stop_btn.setEnabled(self._current_state in ("starting", "running"))
        self.model_combo.setEnabled(idle)
        self.add_model_btn.setEnabled(idle)
        spec = self._combo_spec()
        self.remove_model_btn.setEnabled(idle and spec is not None and not spec.builtin)
        self.refresh_btn.setEnabled(idle)
        self.source_scroll.setEnabled(idle)
        if self._current_state in ("running", "stopping") and not self._current_record_path:
            self.open_last_btn.setEnabled(False)
        if self.stop_btn.isEnabled():
            self.stop_btn.setDefault(True)
            self.start_btn.setDefault(False)
        elif self.start_btn.isEnabled():
            self.start_btn.setDefault(True)
            self.stop_btn.setDefault(False)

    def _set_status_pill(self, state: str, text: str) -> None:
        self.status_pill.setText(text)
        self.status_pill.setProperty("state", state)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)

    def _show_notice(self, message: str) -> None:
        text = str(message).strip()
        if not text:
            return
        self._last_notice = text
        self.notice_label.setText(text)
        self.notice_label.show()
        self._notice_timer.start()

    def _hide_notice(self) -> None:
        self.notice_label.hide()
        self._last_notice = ""

    def keyPressEvent(self, event) -> None:
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            if self.start_btn.isEnabled():
                self._on_start_clicked()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        if self.session.running:
            answer = QMessageBox.question(
                self,
                "仍在转写",
                "现在退出会停止采集，并把已经识别到的文字保存到本次 TXT。\n\n确定退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._save_all_settings()
        self.overlay.hide()
        if self.session.running:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
            try:
                self.session.stop_and_wait(12.0)
            except Exception:
                pass
            finally:
                QApplication.restoreOverrideCursor()
        event.accept()
