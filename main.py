"""Application entry point for 实时转写."""
from __future__ import annotations

import ctypes
import sys
import traceback
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


_instance_mutex = None


def _acquire_single_instance():
    """Keep only one copy of the desktop app; focus the existing window instead."""
    global _instance_mutex
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, "Local\\LiveTranscribe.Desktop.SingleInstance")
        if not handle:
            return True
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            user32 = ctypes.windll.user32
            hwnd = user32.FindWindowW(None, "实时转写")
            if hwnd:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
            return False
        _instance_mutex = handle
    except Exception:
        return True
    return True


def _install_exception_hook():
    from PySide6.QtWidgets import QApplication, QMessageBox

    try:
        from app_paths import data_dir

        log_path = data_dir() / "app.log"
    except Exception:
        log_path = PROJECT_ROOT / "app.log"

    def hook(exc_type, exc, tb):
        detail = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(detail + "\n")
        except Exception:
            pass
        try:
            if QApplication.instance() is not None:
                QMessageBox.critical(
                    None,
                    "实时转写遇到问题",
                    "程序遇到了一个异常。\n\n"
                    + str(exc)
                    + f"\n\n详细信息已写入：\n{log_path}",
                )
        except Exception:
            pass
        if sys.stderr is not None:
            try:
                sys.stderr.write(detail)
            except Exception:
                pass

    sys.excepthook = hook


def main() -> int:
    if sys.platform != "win32":
        print("实时转写当前只支持 Windows 10/11。")
        return 1
    if "--diagnostics" in sys.argv[1:]:
        from diagnostics import run_diagnostics

        return run_diagnostics(sys.argv)
    if not _acquire_single_instance():
        return 0

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LiveTranscribe.Desktop.1")
    except Exception:
        pass

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication

    from app_paths import APP_NAME, resource_dir

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("LiveTranscribe")
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("LiveTranscribe")
    # Use the native Windows Vista/7 theme so buttons, checkboxes and
    # combo boxes look like classic Win7 dialog controls.
    app.setStyle("windowsvista")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    icon_path = resource_dir() / "assets" / "app.ico"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    _install_exception_hook()

    from ui_main import STYLESHEET, MainWindow

    app.setStyleSheet(STYLESHEET)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
