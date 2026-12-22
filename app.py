"""Snapline: draw a region, record it, press F9, trim, save. That's the whole app."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from snapline.winutil import prepare_process

prepare_process()

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from snapline import __version__
from snapline.capture import CaptureController
from snapline.config import cleanup_old_drafts, default_video_dir, ensure_data_dirs
from snapline.editor import EditorWindow
from snapline.home import HomeWindow
from snapline.icons import brand_pixmap
from snapline.theme import build_stylesheet
from snapline.winutil import GlobalHotkeys, open_folder

def _app_icon() -> QIcon:
    ico = APP_DIR / "snapline.ico"
    if ico.exists():
        loaded = QIcon(str(ico))
        if not loaded.isNull():
            return loaded
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(brand_pixmap(size, 1.0))
    return ic


class SnaplineApplication(QObject):
    def __init__(self, app: QApplication, instance_server: QLocalServer | None = None):
        super().__init__(app)
        self.app = app
        self.server = instance_server
        self._quitting = False
        self._last_saved_path: str | None = None
        self.editor: EditorWindow | None = None

        ensure_data_dirs()
        cleanup_old_drafts()

        self.app.setStyleSheet(build_stylesheet())
        self.app.setWindowIcon(_app_icon())
        self.app.setQuitOnLastWindowClosed(True)

        self.capture = CaptureController(self)
        self.capture.selectionCancelled.connect(self._on_selection_cancelled)
        self.capture.recordingReady.connect(self._on_recording_ready)
        self.capture.recordingFailed.connect(self._on_recording_failed)
        self.capture.recordingCancelled.connect(self._on_recording_cancelled)

        self.home = HomeWindow()
        self.home.new_recording_requested.connect(self._begin_capture)
        self.home.open_folder_requested.connect(self._open_folder)

        self.hotkeys = GlobalHotkeys(self.app, self)
        self.hotkeys.triggered.connect(self._on_hotkey)
        self.hotkey_results = self.hotkeys.register(int(self.home.winId()))
        if self.server is not None:
            self.server.newConnection.connect(self._on_instance_connection)
        self.app.aboutToQuit.connect(self._cleanup_on_quit)

    def start(self, start_recording: bool = False):
        self.home.present()
        if not self.hotkey_results.get("stop", True):
            QTimer.singleShot(350, lambda: self.home.show_status("F9 is already used by another app. Use the Stop button instead.", "info", 4800))
        elif not self.hotkey_results.get("new", True):
            QTimer.singleShot(350, lambda: self.home.show_status("Ctrl+Shift+R is already in use. Click New recording instead.", "info", 4800))
        if start_recording:
            QTimer.singleShot(260, self._begin_capture)

    # ---- one tiny workflow ----------------------------------------------
    def _begin_capture(self):
        if self.capture.state != "idle" or self.editor is not None:
            return
        self.home.hide()
        if not self.capture.begin_selection(record_audio=self.home.record_sound()):
            self.home.present()

    def _on_recording_cancelled(self):
        if self._quitting:
            return
        self.home.present()
        self.home.show_status("Recording cancelled.", "info", 2400)

    def _on_selection_cancelled(self):
        if not self._quitting:
            self.home.present()

    def _on_recording_failed(self, message: str):
        if self._quitting:
            return
        self.home.present()
        self.home.show_status(message or "The recording could not be completed.", "error", 5200)

    def _on_recording_ready(self, path: str, info: dict):
        if self._quitting:
            return
        self.home.hide()
        editor = EditorWindow(path, info)
        editor.back_home_requested.connect(self._editor_back_home)
        editor.export_succeeded.connect(self._editor_export_succeeded)
        self.editor = editor
        editor.show()
        editor.center_on_screen()
        editor.raise_()
        editor.activateWindow()
        if info.get("audio_error"):
            QTimer.singleShot(
                280,
                lambda ed=editor: ed.show_toast(
                    "System sound was unavailable. The clip was recorded without it.", "error", 4200
                ) if self.editor is ed and not ed.has_audio else None,
            )

    def _editor_back_home(self):
        editor, self.editor = self.editor, None
        self.home.present()
        if editor is not None:
            editor.force_close()
            editor.deleteLater()

    def _editor_export_succeeded(self, info: dict):
        path = Path(str(info.get("path", "")))
        self._last_saved_path = str(path) if info.get("path") else None
        editor, self.editor = self.editor, None
        self.home.present()
        if editor is not None:
            editor.force_close()
            editor.deleteLater()
        if path.name:
            self.home.show_status(f"Saved  ·  {path.name}", "success", 3600)

    def _open_folder(self):
        if self._last_saved_path and Path(self._last_saved_path).exists():
            target = Path(self._last_saved_path).parent
        else:
            target = default_video_dir()
        open_folder(target)

    # ---- hotkeys / second launch ----------------------------------------
    def _on_hotkey(self, name: str):
        if self._quitting:
            return
        if name == "new":
            if self.capture.state != "idle":
                return
            if self.editor is not None and self.editor.isVisible():
                self.editor.present()
                self.editor.show_toast("Save or discard this clip first.", "info", 2400)
                return
            self._begin_capture()
        elif name == "stop":
            self.capture.handle_hotkey("stop")

    def _bring_to_front(self):
        if self.editor is not None and self.editor.isVisible():
            self.editor.present()
        else:
            self.home.present()

    def _on_instance_connection(self):
        if self.server is None:
            return
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            if sock is None:
                continue
            data = "show"
            try:
                sock.waitForReadyRead(180)
                data = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip() or "show"
                sock.disconnectFromServer()
                sock.deleteLater()
            except Exception:
                pass
            QTimer.singleShot(0, self._handle_instance_message, data)

    def _handle_instance_message(self, data: str):
        if data == "record" and self.capture.state == "idle" and self.editor is None:
            self._begin_capture()
        else:
            self._bring_to_front()

    def _cleanup_on_quit(self):
        self._quitting = True
        if self.capture.state != "idle":
            try:
                self.capture.abort_all()
            except Exception:
                pass
        try:
            self.hotkeys.unregister()
        except Exception:
            pass


def _single_instance_key() -> str:
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", os.environ.get("USERNAME", "user"))
    return f"Snapline-{user}"


def _try_acquire_instance() -> tuple[QLocalServer | None, bool]:
    key = _single_instance_key()
    probe = QLocalSocket()
    probe.connectToServer(key)
    if probe.waitForConnected(180):
        try:
            probe.write(b"show\n")
            probe.flush()
            probe.waitForBytesWritten(250)
            probe.disconnectFromServer()
        except Exception:
            pass
        return None, True
    try:
        QLocalServer.removeServer(key)
    except Exception:
        pass
    server = QLocalServer()
    try:
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    except Exception:
        pass
    if not server.listen(key):
        return None, False
    return server, False


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if "--version" in argv:
        print(f"Snapline {__version__}")
        return 0
    app = QApplication(argv)
    app.setApplicationName("Snapline")
    app.setApplicationDisplayName("Snapline")
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 9))

    server = None
    if not os.environ.get("SNAPLINE_TEST"):
        server, already = _try_acquire_instance()
        if already:
            return 0
    controller = SnaplineApplication(app, server)
    controller.start(start_recording=("--record" in argv))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())