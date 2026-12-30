"""Always-on-top, semi-transparent subtitle overlay."""
from __future__ import annotations

from collections import deque
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


TEXT_COLORS = {
    "#ffffff": "白色",
    "#fff2c9": "暖黄",
    "#d8ffe9": "薄荷",
}

# The subtitle card scales with the subtitle font. New entries, wrapping and
# the number of visible entries never resize the background or move its edges.
OVERLAY_MIN_FONT = 18
OVERLAY_MAX_FONT = 56
OVERLAY_BASE_FONT = 30
OVERLAY_BASE_WIDTH = 960
OVERLAY_BASE_HEIGHT = 180


class SubtitleOverlay(QWidget):
    position_changed = Signal(int, int)
    size_changed = Signal(int)

    def __init__(self) -> None:
        super().__init__(None)
        self._entries: deque[tuple[str, str, str]] = deque(maxlen=4)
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
        self._resizing = False
        self._resize_start_global: Optional[QPoint] = None
        self._resize_start_geometry: Optional[tuple[int, int, int, int]] = None
        self._resize_start_font = OVERLAY_BASE_FONT

        self.setWindowTitle("实时字幕")
        self.setMouseTracking(True)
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
        self._font_size = max(OVERLAY_MIN_FONT, min(OVERLAY_MAX_FONT, int(settings.get("overlay_font_size", 30))))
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
            if new_click:
                self._dragging = False
                self._drag_offset = None
                self._resizing = False
                self._resize_start_global = None
                self._resize_start_geometry = None
                self.unsetCursor()
            self._apply_window_flags()
        if self._has_geometry:
            self._resize_to_content()
        self.update()

    # ------------------------------------------------------------------
    def add_entry(self, entry) -> None:
        self._entries.append((entry.source_label, entry.time_text, entry.text))
        self._resize_to_content()
        self.update()

    def clear_entries(self) -> None:
        self._entries.clear()
        self._resize_to_content()
        self.update()

    def show_idle_placeholder(self, _text: str = "") -> None:
        """Show the bare background when there is nothing to display."""
        self._entries.clear()
        self._resize_to_content()
        self.update()

    # ------------------------------------------------------------------
    def _card_scale(self) -> float:
        return self._font_size / float(OVERLAY_BASE_FONT)

    def _card_metrics(self) -> tuple[float, float, float]:
        scale = self._card_scale()
        return max(10.0, 20.0 * scale), max(2.0, 4.0 * scale), max(5.0, 10.0 * scale)

    def _card_size(self, font_size: int, avail) -> tuple[int, int]:
        """Return the card size for a font; content never affects this size."""
        scale = font_size / float(OVERLAY_BASE_FONT)
        width = OVERLAY_BASE_WIDTH * scale
        height = OVERLAY_BASE_HEIGHT * scale
        if avail is not None:
            max_w = max(160.0, float(avail.width()) - 32.0)
            max_h = max(80.0, float(avail.height()) - 32.0)
            fit = min(1.0, max_w / width, max_h / height)
            width *= fit
            height *= fit
        return max(160, int(round(width))), max(80, int(round(height)))

    def _fonts(self) -> tuple[QFont, QFont]:
        meta = QFont("Microsoft YaHei UI")
        meta.setPixelSize(max(9, int(round(self._font_size * 0.4))))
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
        """Lay out the newest entries inside the card without overflowing.

        The newest entry is always preferred. If it is longer than the available
        text area it is shortened with an ellipsis. Older entries are added only
        when their complete block still fits; otherwise they are omitted here
        (the full text remains in the main window and the TXT transcript).
        """
        meta, text_font = self._fonts()
        fm_meta = QFontMetricsF(meta)
        fm_text = QFontMetricsF(text_font)
        pad, meta_gap, block_gap = self._card_metrics()
        inner = max(40.0, float(width) - 2.0 * pad)
        available = max(0.0, float(height) - 2.0 * pad)
        meta_h = float(fm_meta.height())
        selected: list[tuple[str, str, float, float]] = []
        used = 0.0
        entries = list(self._entries)
        for index in range(len(entries) - 1, -1, -1):
            label, timestamp, text = entries[index]
            meta_text = f"{label}  ·  {timestamp}"
            if index == len(entries) - 1:
                allowance = available - meta_h - meta_gap
                if allowance <= 0:
                    break
                full_h = self._wrapped_text_height(fm_text, text, inner)
                fitted = self._fit_text(fm_text, text, inner, allowance)
                if not fitted:
                    break
                text_h = self._wrapped_text_height(fm_text, fitted, inner)
                selected.append((meta_text, fitted, meta_h, text_h))
                used = meta_h + meta_gap + text_h
                if full_h > allowance:
                    break
            else:
                text_h = self._wrapped_text_height(fm_text, text, inner)
                needed = meta_h + meta_gap + text_h
                if used + block_gap + needed > available:
                    break
                selected.append((meta_text, text, meta_h, text_h))
                used += block_gap + needed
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
        """Position the overlay; its size depends on the font, never on entry text."""
        avail = self._available_geometry()
        if avail is None:
            return
        width, height = self._card_size(self._font_size, avail)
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
            y = max(avail.y() + 8, avail.y() + avail.height() - height - margin)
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
        radius = max(10.0, 18.0 * self._card_scale())
        path.addRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)
        alpha = int(round(255 * self._opacity_percent / 100.0))
        painter.fillPath(path, QColor(15, 18, 25, alpha))
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.drawPath(path)
        painter.setClipPath(path)

        pad, meta_gap, block_gap = self._card_metrics()
        width = float(self.width())
        height = float(self.height())
        inner = max(0.0, width - 2 * pad)
        available = max(0.0, height - 2 * pad)
        meta_font, text_font = self._fonts()
        blocks = self._layout_blocks(self.width(), self.height()) if self._entries else []
        used = sum(mh + meta_gap + th for _mt, _tx, mh, th in blocks)
        used += block_gap * max(0, len(blocks) - 1)
        y = pad + max(0.0, (available - used) / 2.0)
        for meta_text, text, mh, th in blocks:
            painter.setFont(meta_font)
            painter.setPen(QColor(255, 255, 255, 165))
            painter.drawText(QRectF(pad, y, inner, mh), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), meta_text)
            y += mh + meta_gap
            painter.setFont(text_font)
            painter.setPen(self._text_color)
            painter.drawText(
                QRectF(pad, y, inner, th + 1.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                text,
            )
            y += th + block_gap
        self._paint_resize_grip(painter, width, height)

    def _paint_resize_grip(self, painter: QPainter, width: float, height: float) -> None:
        if self._click_through:
            return
        unit = max(3.0, self._font_size * 0.13)
        inset = max(8.0, self._font_size * 0.34)
        pen = QPen(QColor(255, 255, 255, 85), max(1.2, self._font_size * 0.045))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        right = width - inset
        bottom = height - inset
        for step in (1, 2, 3):
            painter.drawLine(QPointF(right - step * unit, bottom), QPointF(right, bottom - step * unit))

    # ------------------------------------------------------------------
    def _in_resize_grip(self, pos) -> bool:
        if self._click_through:
            return False
        area = max(20.0, self._font_size * 0.8)
        return pos.x() >= self.width() - area and pos.y() >= self.height() - area

    def _update_hover_cursor(self, pos) -> None:
        if self._resizing or self._in_resize_grip(pos):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _resize_with_pointer(self, global_pos: QPoint) -> None:
        if not self._resizing or self._resize_start_global is None or self._resize_start_geometry is None:
            return
        sx, sy, start_w, start_h = self._resize_start_geometry
        dx = global_pos.x() - self._resize_start_global.x()
        dy = global_pos.y() - self._resize_start_global.y()
        relative = 0.5 * (dx / max(1, start_w) + dy / max(1, start_h))
        target_font = int(round(self._resize_start_font * (1.0 + relative)))
        target_font = max(OVERLAY_MIN_FONT, min(OVERLAY_MAX_FONT, target_font))
        avail = self._available_geometry()
        width, height = self._card_size(target_font, avail)
        x, y = sx, sy
        if avail is not None:
            x = max(avail.x() + 8, min(x, avail.x() + avail.width() - width - 8))
            y = max(avail.y() + 8, min(y, avail.y() + avail.height() - height - 8))
        self._font_size = target_font
        self.setGeometry(x, y, width, height)
        self.update()

    def mousePressEvent(self, event) -> None:
        if self._click_through or event.button() != Qt.MouseButton.LeftButton:
            return
        if self._in_resize_grip(event.position()):
            self._resizing = True
            self._resize_start_global = event.globalPosition().toPoint()
            self._resize_start_geometry = (self.x(), self.y(), self.width(), self.height())
            self._resize_start_font = self._font_size
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            event.accept()
            return
        self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        self._dragging = True
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._click_through:
            return
        if self._resizing:
            self._resize_with_pointer(event.globalPosition().toPoint())
            event.accept()
            return
        if not self._dragging or self._drag_offset is None:
            self._update_hover_cursor(event.position())
            return
        self.move(event.globalPosition().toPoint() - self._drag_offset)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._click_through:
            return
        if self._resizing:
            changed = self._font_size != self._resize_start_font
            self._resizing = False
            self._resize_start_global = None
            self._resize_start_geometry = None
            self._user_positioned = True
            if changed:
                self.size_changed.emit(self._font_size)
            self.position_changed.emit(self.x(), self.y())
            self._update_hover_cursor(event.position())
            self.update()
            event.accept()
            return
        if not self._dragging:
            return
        self._dragging = False
        self._drag_offset = None
        self._user_positioned = True
        self.position_changed.emit(self.x(), self.y())
        self._update_hover_cursor(event.position())
        event.accept()

    def leaveEvent(self, event) -> None:
        if not self._resizing and not self._dragging:
            self.unsetCursor()
        super().leaveEvent(event)
