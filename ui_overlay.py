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

# The subtitle card is deliberately fixed-size. New entries, wrapping and the
# number of visible entries must never resize the background or move its edges.
OVERLAY_MAX_WIDTH = 960
OVERLAY_HEIGHT = 180
OVERLAY_PADDING = 20
OVERLAY_META_GAP = 4
OVERLAY_BLOCK_GAP = 10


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

    def _wrapped_text_height(self, fm_text: QFontMetricsF, text: str, width: float) -> float:
        if not text:
            return 0.0
        rect = fm_text.boundingRect(
            QRectF(0, 0, width, 100000),
            int(Qt.TextFlag.TextWordWrap),
            text,
        )
        return float(max(rect.height(), fm_text.height()))

    def _fit_text(self, fm_text: QFontMetricsF, text: str, width: float, max_height: float) -> str:
        """Keep the longest prefix that fits, ending in an ellipsis if clipped."""
        if max_height <= 0:
            return ""
        if self._wrapped_text_height(fm_text, text, width) <= max_height:
            return text
        low, high = 0, len(text)
        best = ""
        while low <= high:
            middle = (low + high) // 2
            candidate = text[:middle].rstrip() + "…"
            if self._wrapped_text_height(fm_text, candidate, width) <= max_height:
                best = candidate
                low = middle + 1
            else:
                high = middle - 1
        return best

    def _layout_blocks(self, width: int, height: int) -> list[tuple[str, str, float, float]]:
        """Lay out the newest entries inside the fixed card without overflowing.

        The newest entry is always preferred. If it is longer than the available
        text area it is shortened with an ellipsis. Older entries are added only
        when their complete block still fits; otherwise they are omitted here
        (the full text remains in the main window and the TXT transcript).
        """
        meta, text_font = self._fonts()
        fm_meta = QFontMetricsF(meta)
        fm_text = QFontMetricsF(text_font)
        inner = max(80.0, float(width - 2 * OVERLAY_PADDING))
        available = max(0.0, float(height - 2 * OVERLAY_PADDING))
        meta_h = float(fm_meta.height())
        selected: list[tuple[str, str, float, float]] = []
        used = 0.0
        entries = list(self._entries)
        for index in range(len(entries) - 1, -1, -1):
            label, timestamp, text = entries[index]
            meta_text = f"{label}  ·  {timestamp}"
            if index == len(entries) - 1:
                allowance = available - meta_h - OVERLAY_META_GAP
                if allowance <= 0:
                    break
                full_h = self._wrapped_text_height(fm_text, text, inner)
                fitted = self._fit_text(fm_text, text, inner, allowance)
                if not fitted:
                    break
                text_h = self._wrapped_text_height(fm_text, fitted, inner)
                selected.append((meta_text, fitted, meta_h, text_h))
                used = meta_h + OVERLAY_META_GAP + text_h
                if full_h > allowance:
                    break
            else:
                text_h = self._wrapped_text_height(fm_text, text, inner)
                needed = meta_h + OVERLAY_META_GAP + text_h
                if used + OVERLAY_BLOCK_GAP + needed > available:
                    break
                selected.append((meta_text, text, meta_h, text_h))
                used += OVERLAY_BLOCK_GAP + needed
        selected.reverse()
        return selected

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
        """Position the overlay; its fixed size never depends on entry text."""
        avail = self._available_geometry()
        if avail is None:
            return
        width = int(min(OVERLAY_MAX_WIDTH, max(320, avail.width() - 32)))
        height = int(min(OVERLAY_HEIGHT, max(120, avail.height() - 32)))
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

        pad = float(OVERLAY_PADDING)
        width = float(self.width())
        height = float(self.height())
        inner = max(0.0, width - 2 * pad)
        available = max(0.0, height - 2 * pad)
        meta_font, text_font = self._fonts()
        fm_meta = QFontMetricsF(meta_font)
        meta_h = float(fm_meta.height())

        if not self._entries:
            painter.setFont(meta_font)
            painter.setPen(QColor(255, 255, 255, 150))
            painter.drawText(QRectF(pad, pad, inner, meta_h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), "实时字幕")
            placeholder_font = QFont("Microsoft YaHei UI")
            placeholder_font.setPixelSize(max(16, min(22, self._font_size - 4)))
            placeholder_font.setWeight(QFont.Weight.Medium)
            painter.setFont(placeholder_font)
            painter.setPen(QColor(255, 255, 255, 205))
            painter.drawText(
                QRectF(pad, pad + meta_h + 8, inner, max(0.0, available - meta_h - 8)),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap),
                self._placeholder,
            )
            return

        blocks = self._layout_blocks(self.width(), self.height())
        used = sum(mh + OVERLAY_META_GAP + th for _mt, _tx, mh, th in blocks)
        used += OVERLAY_BLOCK_GAP * max(0, len(blocks) - 1)
        y = pad + max(0.0, (available - used) / 2.0)
        for meta_text, text, mh, th in blocks:
            painter.setFont(meta_font)
            painter.setPen(QColor(255, 255, 255, 165))
            painter.drawText(QRectF(pad, y, inner, mh), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), meta_text)
            y += mh + OVERLAY_META_GAP
            painter.setFont(text_font)
            painter.setPen(self._text_color)
            painter.drawText(
                QRectF(pad, y, inner, th + 1.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                text,
            )
            y += th + OVERLAY_BLOCK_GAP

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
