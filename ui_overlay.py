"""Always-on-top, semi-transparent subtitle overlay."""
from __future__ import annotations

from collections import deque
from typing import Optional

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


TEXT_COLORS = {
    "#ffffff": "白色",
    "#fff2c9": "暖黄",
    "#d8ffe9": "薄荷",
}


class SubtitleOverlay(QWidget):
    position_changed = Signal(int, int)

    def __init__(self) -> None:
        super().__init__(None)
        self._entries: deque[tuple[str, str, str]] = deque(maxlen=4)
        self._placeholder = "点击“开始转写”后，字幕会显示在这里"
        self._font_size = 30
        self._opacity_percent = 55
        self._max_entries = 3
        self._text_color = QColor("#ffffff")
        self._click_through = False
        self._has_geometry = False
        self._user_positioned = False
        self._saved_pos: Optional[tuple[int, int]] = None
        self._drag_offset: Optional[QPoint] = None
        self._dragging = False

        self.setWindowTitle("实时字幕")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._apply_window_flags()

    def _flags(self):
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if self._click_through:
            flags |= Qt.WindowType.WindowTransparentForInput
        return flags

    def _apply_window_flags(self) -> None:
        visible = self.isVisible()
        geometry = self.geometry()
        self.setWindowFlags(self._flags())
        if visible:
            self.setGeometry(geometry)
            self.show()

    def apply_settings(self, settings: dict) -> None:
        self._font_size = max(18, min(60, int(settings.get("overlay_font_size", 30))))
        self._opacity_percent = max(0, min(85, int(settings.get("overlay_opacity", 55))))
        self._max_entries = max(1, min(6, int(settings.get("overlay_lines", 3))))
        color = QColor(settings.get("overlay_text_color", "#ffffff"))
        self._text_color = color if color.isValid() else QColor("#ffffff")
        new_click = bool(settings.get("overlay_click_through", False))
        click_changed = new_click != self._click_through
        self._click_through = new_click
        pos = settings.get("overlay_pos")
        if not self._user_positioned and isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                self._saved_pos = (int(pos[0]), int(pos[1]))
                self._user_positioned = True
            except Exception:
                self._saved_pos = None

        new_entries = deque(list(self._entries)[-self._max_entries :], maxlen=self._max_entries)
        self._entries = new_entries
        if click_changed:
            self._apply_window_flags()
        if self._has_geometry:
            self._resize_to_content()
        self.update()

    # ------------------------------------------------------------------
    def add_entry(self, entry) -> None:
        self._placeholder = ""
        self._entries.append((entry.source_label, entry.time_text, entry.text))
        self._resize_to_content()
        self.update()

    def clear_entries(self) -> None:
        self._entries.clear()
        self._placeholder = "正在聆听，识别到的字幕会显示在这里…"
        self._resize_to_content()
        self.update()

    def show_idle_placeholder(self, text: str = "点击“开始转写”后，字幕会显示在这里") -> None:
        self._entries.clear()
        self._placeholder = text
        self._resize_to_content()
        self.update()

    # ------------------------------------------------------------------
    def _fonts(self) -> tuple[QFont, QFont]:
        meta = QFont("Microsoft YaHei UI")
        meta.setPixelSize(12)
        meta.setWeight(QFont.Weight.Medium)
        text = QFont("Microsoft YaHei UI")
        text.setPixelSize(self._font_size)
        text.setWeight(QFont.Weight.DemiBold)
        return meta, text

    def _blocks_for_width(self, width: int) -> list[tuple[str, str, float, float]]:
        meta, text_font = self._fonts()
        fm_meta = QFontMetricsF(meta)
        fm_text = QFontMetricsF(text_font)
        inner = max(120.0, width - 48.0)
        meta_h = fm_meta.height()
        line_h = fm_text.lineSpacing()
        blocks: list[tuple[str, str, float, float]] = []
        for label, timestamp, text in self._entries:
            meta_text = f"{label}  ·  {timestamp}"
            rect = fm_text.boundingRect(
                QRectF(0, 0, inner, 10000),
                int(Qt.TextFlag.TextWordWrap),
                text,
            )
            text_h = min(max(rect.height(), fm_text.height()), line_h * 4.5)
            blocks.append((meta_text, text, meta_h, text_h))
        return blocks

    def _desired_height(self, width: int, maximum: float) -> int:
        pad = 24
        gap = 12
        if not self._entries:
            height = pad * 2 + 19 + 8 + 30
            return int(max(96, min(height, maximum)))
        blocks = self._blocks_for_width(width)
        content_h = sum(m + 5 + t for _mt, _tx, m, t in blocks) + gap * max(0, len(blocks) - 1)
        return int(max(116, min(maximum, pad * 2 + content_h)))

    def _available_geometry(self, reference: Optional[QRectF] = None):
        screen = None
        if reference is not None:
            screen = QGuiApplication.screenAt(QPoint(int(reference.x()), int(reference.y())))
        elif self._has_geometry or self.isVisible():
            screen = QGuiApplication.screenAt(self.geometry().center())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return None
        return screen.availableGeometry()

    def _resize_to_content(self) -> None:
        avail = self._available_geometry()
        if avail is None:
            return
        width = int(min(1100, max(540, avail.width() * 0.62)))
        width = max(360, min(width, avail.width() - 32))
        max_h = max(130, int(avail.height() * 0.58))
        height = self._desired_height(width, max_h)
        if not self._has_geometry and self._user_positioned and self._saved_pos is not None:
            x, y = self._saved_pos
            x = max(avail.x() + 8, min(x, avail.x() + avail.width() - width - 8))
            y = max(avail.y() + 8, min(y, avail.y() + avail.height() - height - 8))
            self._saved_pos = None
        elif self._user_positioned and self._has_geometry:
            old = self.geometry()
            x = old.x()
            bottom = old.y() + old.height()
            y = bottom - height
            x = max(avail.x() + 8, min(x, avail.x() + avail.width() - width - 8))
            y = max(avail.y() + 8, min(y, avail.y() + avail.height() - height - 8))
        else:
            x = avail.x() + (avail.width() - width) // 2
            margin = max(48, int(avail.height() * 0.08))
            y = avail.y() + avail.height() - height - margin
        self._has_geometry = True
        self.setGeometry(x, y, width, height)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._has_geometry:
            self._resize_to_content()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

    # ------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        if not self._has_geometry:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(1, 1, -1, -1), 18, 18)
        alpha = int(round(255 * self._opacity_percent / 100.0))
        painter.fillPath(path, QColor(15, 18, 25, alpha))
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.drawPath(path)
        painter.setClipPath(path)

        pad = 24
        width = self.width()
        height = self.height()
        meta_font, text_font = self._fonts()
        fm_meta = QFontMetricsF(meta_font)
        fm_text = QFontMetricsF(text_font)
        meta_h = fm_meta.height()
        gap = 12

        if not self._entries:
            painter.setFont(meta_font)
            painter.setPen(QColor(255, 255, 255, 150))
            painter.drawText(QRectF(pad, pad, width - 2 * pad, meta_h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), "实时字幕")
            placeholder_font = QFont("Microsoft YaHei UI")
            placeholder_font.setPixelSize(max(16, min(22, self._font_size - 4)))
            placeholder_font.setWeight(QFont.Weight.Medium)
            painter.setFont(placeholder_font)
            painter.setPen(QColor(255, 255, 255, 205))
            painter.drawText(
                QRectF(pad, pad + meta_h + 8, width - 2 * pad, height - pad * 2 - meta_h - 8),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap),
                self._placeholder,
            )
            return

        blocks = self._blocks_for_width(width)
        # Fit the newest blocks from the bottom up.
        selected: list[tuple[str, str, float, float]] = []
        used = 0.0
        available = height - pad * 2
        for block in reversed(blocks):
            mt, tx, mh, th = block
            needed = mh + 5 + th + (gap if selected else 0)
            if selected and used + needed > available:
                break
            selected.append(block)
            used += needed
        selected.reverse()

        y = float(pad)
        if used < available:
            y += min(0.0, (available - used) * 0.0)
        for meta_text, text, mh, th in selected:
            painter.setFont(meta_font)
            painter.setPen(QColor(255, 255, 255, 165))
            painter.drawText(QRectF(pad, y, width - 2 * pad, mh), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), meta_text)
            y += mh + 5
            painter.setFont(text_font)
            painter.setPen(self._text_color)
            painter.drawText(
                QRectF(pad, y, width - 2 * pad, th + 2),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                text,
            )
            y += th + gap

    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if self._click_through or event.button() != Qt.MouseButton.LeftButton:
            return
        self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        self._dragging = True
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._click_through or not self._dragging or self._drag_offset is None:
            return
        self.move(event.globalPosition().toPoint() - self._drag_offset)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._click_through or not self._dragging:
            return
        self._dragging = False
        self._drag_offset = None
        self._user_positioned = True
        self.position_changed.emit(self.x(), self.y())
        event.accept()
