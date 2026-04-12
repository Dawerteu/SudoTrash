#!/usr/bin/env python3
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QDragEnterEvent, QDropEvent, QFont, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

APP_NAME = "SudoTrash"
APP_ID = "sudotrash"
INSTANCE_SERVER_NAME = "sudotrash-single-instance"
BASE_DIR = Path(__file__).resolve().parent
HOME_DIR = Path.home()
ICON_CANDIDATES = (
    BASE_DIR / "icon.svg",
    BASE_DIR / "share" / APP_ID / "icon.svg",
)
ICON_PATH = next((path for path in ICON_CANDIDATES if path.exists()), ICON_CANDIDATES[0])
STATE_DIR = HOME_DIR / ".local" / "state" / APP_ID
STATE_PATH = STATE_DIR / "state.json"
QUEUE_BATCH_PATH = STATE_DIR / "queued-paths.txt"
OPERATION_META_PATH = STATE_DIR / "operation.json"
OPERATION_RESULT_PATH = STATE_DIR / "operation-result.txt"
LAUNCHER_PATH = HOME_DIR / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
AUTOSTART_PATH = HOME_DIR / ".config" / "autostart" / f"{APP_ID}.desktop"
TRASH_FILES_DIR = HOME_DIR / ".local" / "share" / "Trash" / "files"
TRASH_INFO_DIR = HOME_DIR / ".local" / "share" / "Trash" / "info"
TERMINALS = [
    "kitty",
    "wezterm",
    "alacritty",
    "konsole",
    "xfce4-terminal",
    "gnome-terminal",
    "xterm",
]


@dataclass
class PersistedState:
    queued_paths: list[str] = field(default_factory=list)
    last_operation: str = ""
    last_operation_at: str = ""


class QueueDropWindow(QWidget):
    paths_dropped = Signal(list)
    show_queue_requested = Signal()
    delete_requested = Signal()
    empty_trash_requested = Signal()

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle(APP_NAME)
        self.setWindowRole(APP_ID)
        self.setAcceptDrops(True)
        self.setMinimumSize(420, 560)
        self.resize(448, 600)

        title_font = self._font(20, bold=True)
        section_font = self._font(10, bold=True)
        value_font = self._font(11)
        status_font = self._font(12, bold=True)

        self.title_label = self._label(APP_NAME, font=title_font)
        self.subtitle_label = self._label("Drop files or folders here to queue them for permanent deletion.", wrap=True)

        self.count_badge = self._label("0", font=section_font, align=Qt.AlignmentFlag.AlignCenter)
        self.count_badge.setMinimumWidth(34)

        self.preview_frame = self._drop_frame()
        shadow = QGraphicsDropShadowEffect(self.preview_frame)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 60))
        self.preview_frame.setGraphicsEffect(shadow)

        self.drop_hint_label = self._label(
            "Drop files and folders here",
            font=status_font,
            align=Qt.AlignmentFlag.AlignCenter,
            wrap=True,
        )

        preview_layout = QVBoxLayout(self.preview_frame)
        preview_layout.setContentsMargins(24, 24, 24, 24)
        preview_layout.addStretch(1)
        preview_layout.addWidget(self.drop_hint_label)
        preview_layout.addStretch(1)

        self.queue_label = self._label("Queue", font=section_font)
        self.queue_value = self._label("0 items", font=value_font)

        self.meta_label = self._label("Deletion only starts after explicit confirmation.", wrap=True)

        self.show_queue_button = QPushButton("Review Queue")
        self.delete_button = QPushButton("Delete Queue")
        self.empty_trash_button = QPushButton("Empty Trash")

        header_layout = self._row(16)
        header_layout.addWidget(self.title_label, stretch=1)
        header_layout.addWidget(self.count_badge)

        stats_layout = QFormLayout()
        stats_layout.setContentsMargins(0, 0, 0, 0)
        stats_layout.setHorizontalSpacing(18)
        stats_layout.setVerticalSpacing(10)
        stats_layout.addRow(self.queue_label, self.queue_value)

        top_buttons = self._row(12)
        top_buttons.addWidget(self.show_queue_button)

        bottom_buttons = self._row(12)
        bottom_buttons.addWidget(self.delete_button)
        bottom_buttons.addWidget(self.empty_trash_button)

        divider_top = self._divider()
        divider_bottom = self._divider()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)
        layout.addLayout(header_layout)
        layout.addWidget(self.subtitle_label)
        layout.addSpacing(8)
        layout.addWidget(self.preview_frame, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(divider_top)
        layout.addLayout(stats_layout)
        layout.addWidget(self.meta_label)
        layout.addWidget(divider_bottom)
        layout.addLayout(top_buttons)
        layout.addLayout(bottom_buttons)

        self.show_queue_button.clicked.connect(self.show_queue_requested.emit)
        self.delete_button.clicked.connect(self.delete_requested.emit)
        self.empty_trash_button.clicked.connect(self.empty_trash_requested.emit)

    def _font(self, size: int, *, bold: bool = False) -> QFont:
        font = QFont()
        font.setPointSize(size)
        font.setBold(bold)
        return font

    def _label(
        self,
        text: str,
        *,
        font: QFont | None = None,
        align: Qt.AlignmentFlag | None = None,
        wrap: bool = False,
    ) -> QLabel:
        label = QLabel(text)
        if font is not None:
            label.setFont(font)
        if align is not None:
            label.setAlignment(align)
        label.setWordWrap(wrap)
        return label

    def _drop_frame(self) -> QFrame:
        frame = QFrame()
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        frame.setFixedSize(260, 260)
        return frame

    def _divider(self) -> QFrame:
        frame = QFrame()
        frame.setFrameShape(QFrame.Shape.HLine)
        return frame

    def _row(self, spacing: int) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(spacing)
        return row

    def set_queue_summary(self, count: int) -> None:
        label = "item" if count == 1 else "items"
        self.count_badge.setText(str(count))
        self.queue_value.setText(f"{count} {label}")
        if count:
            self.drop_hint_label.setText("Drop more items here")
        else:
            self.drop_hint_label.setText("Drop files and folders here")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.drop_hint_label.setText("Release to add items")
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # type: ignore[override]
        self.set_queue_summary(int(self.count_badge.text() or "0"))
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        local_paths: list[str] = []
        for url in event.mimeData().urls():
            if url.isLocalFile():
                local_paths.append(str(Path(url.toLocalFile()).resolve()))
        if local_paths:
            self.paths_dropped.emit(local_paths)
            event.acceptProposedAction()
            return
        event.ignore()


class QueueDialog(QDialog):
    def __init__(self, queued_paths: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Queued Items")
        self.resize(760, 460)

        self.list_widget = QListWidget()
        for path in queued_paths:
            QListWidgetItem(path, self.list_widget)

        info = QLabel("Items stay in the queue until you delete them, remove them manually, or clear the queue.")
        info.setWordWrap(True)

        self.remove_selected_button = QPushButton("Remove Selected")
        self.remove_missing_button = QPushButton("Remove Missing")
        self.close_button = QPushButton("Close")

        buttons = QHBoxLayout()
        buttons.addWidget(self.remove_selected_button)
        buttons.addWidget(self.remove_missing_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(info)
        layout.addWidget(self.list_widget)
        layout.addLayout(buttons)

        self.remove_selected_button.clicked.connect(self._remove_selected)
        self.remove_missing_button.clicked.connect(self._remove_missing)
        self.close_button.clicked.connect(self.accept)

    def _remove_selected(self) -> None:
        for item in self.list_widget.selectedItems():
            self.list_widget.takeItem(self.list_widget.row(item))

    def _remove_missing(self) -> None:
        for index in reversed(range(self.list_widget.count())):
            item = self.list_widget.item(index)
            if not Path(item.text()).exists():
                self.list_widget.takeItem(index)

    def result_paths(self) -> list[str]:
        return [self.list_widget.item(index).text() for index in range(self.list_widget.count())]


class SudoTrashApp(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.app.setQuitOnLastWindowClosed(False)
        ensure_state_dir()
        self.state = load_state()
        self.active_operation: str | None = None

        self.drop_window = QueueDropWindow()
        self.drop_window.paths_dropped.connect(self.add_paths)
        self.drop_window.show_queue_requested.connect(self.show_queue_dialog)
        self.drop_window.delete_requested.connect(self.delete_queued_paths)
        self.drop_window.empty_trash_requested.connect(self.empty_trash)
        self.drop_window.set_queue_summary(len(self.state.queued_paths))

        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(load_app_icon("idle"))
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(self._handle_tray_activation)

        self.show_action = self._action("Bin", self.toggle_drop_window)
        self.queue_action = self._action("Review Queue", self.show_queue_dialog)
        self.delete_action = self._action("Delete Queue with sudo", self.delete_queued_paths)
        self.empty_trash_action = self._action("Empty Trash", self.empty_trash)
        self.clear_action = self._action("Clear Queue", self.clear_queue)
        self.install_launcher_action = self._action("Install Desktop Launcher", self.install_launcher)
        self.remove_launcher_action = self._action("Remove Desktop Launcher", self.remove_launcher)
        self.enable_autostart_action = self._action("Enable Autostart", self.enable_autostart)
        self.disable_autostart_action = self._action("Disable Autostart", self.disable_autostart)
        self.quit_action = self._action("Quit", self.app.quit)

        self.menu = QMenu()
        self.menu.addAction(self.show_action)
        self.menu.addAction(self.queue_action)
        self.menu.addSeparator()
        self.menu.addAction(self.delete_action)
        self.menu.addAction(self.empty_trash_action)
        self.menu.addAction(self.clear_action)
        self.menu.addSeparator()
        self.menu.addAction(self.install_launcher_action)
        self.menu.addAction(self.remove_launcher_action)
        self.menu.addAction(self.enable_autostart_action)
        self.menu.addAction(self.disable_autostart_action)
        self.menu.addSeparator()
        self.menu.addAction(self.quit_action)
        self.tray.setContextMenu(self.menu)
        self.tray.show()

        self.operation_timer = QTimer(self)
        self.operation_timer.setInterval(1500)
        self.operation_timer.timeout.connect(self._poll_operation_result)

        self._refresh_ui()

    def show_from_external_trigger(self) -> None:
        if not self.drop_window.isVisible():
            self.toggle_drop_window()
            return
        self._position_drop_window()
        self.drop_window.raise_()
        self.drop_window.activateWindow()

    def _position_drop_window(self) -> None:
        screen = self.app.primaryScreen()
        if not screen:
            return
        area = screen.availableGeometry()
        target = QPoint(area.right() - self.drop_window.width() - 28, area.bottom() - self.drop_window.height() - 56)
        self.drop_window.move(target)

    def _handle_tray_activation(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_drop_window()

    def toggle_drop_window(self) -> None:
        visible = not self.drop_window.isVisible()
        self.drop_window.setVisible(visible)
        if visible:
            self._position_drop_window()
            self.drop_window.raise_()
            self.drop_window.activateWindow()
        self._refresh_ui()

    def add_paths(self, dropped_paths: list[str]) -> None:
        normalized: list[str] = []
        existing = set(self.state.queued_paths)
        for raw_path in dropped_paths:
            path = str(Path(raw_path).resolve())
            if path not in existing:
                normalized.append(path)
                existing.add(path)
        if not normalized:
            self._notify("All dropped items are already in the queue.")
            self._refresh_ui()
            return
        self.state.queued_paths.extend(normalized)
        save_state(self.state)
        self._refresh_ui()
        self._notify(f"Added to queue: {len(normalized)}")

    def show_queue_dialog(self) -> None:
        dialog = QueueDialog(self.state.queued_paths, self.drop_window)
        if dialog.exec():
            self.state.queued_paths = dialog.result_paths()
            save_state(self.state)
            self._refresh_ui()

    def clear_queue(self) -> None:
        if not self.state.queued_paths:
            QMessageBox.information(None, APP_NAME, "The queue is empty.")
            return
        if not self._confirm("Clear the queue without deleting any files?"):
            return
        self.state.queued_paths.clear()
        save_state(self.state)
        self._refresh_ui()

    def delete_queued_paths(self) -> None:
        if self.active_operation:
            QMessageBox.information(None, APP_NAME, "Another operation is already running.")
            return
        if not self.state.queued_paths:
            QMessageBox.information(None, APP_NAME, "The queue is empty.")
            return
        if self._build_terminal_command("echo test") is None:
            QMessageBox.warning(None, APP_NAME, "No supported terminal emulator was found.")
            return
        if not self._confirm("Run `sudo rm -rf` for every queued path?\n\nThis can permanently delete protected files and folders."):
            return

        QUEUE_BATCH_PATH.write_text("\n".join(self.state.queued_paths) + "\n", encoding="utf-8")
        self._start_operation("delete_queue", self._build_delete_script())

    def empty_trash(self) -> None:
        if self.active_operation:
            QMessageBox.information(None, APP_NAME, "Another operation is already running.")
            return
        if self._build_terminal_command("echo test") is None:
            QMessageBox.warning(None, APP_NAME, "No supported terminal emulator was found.")
            return
        if not self._confirm("Empty `~/.local/share/Trash`?\n\nIf permissions get in the way, the terminal command will ask for sudo."):
            return
        self._start_operation("empty_trash", self._build_empty_trash_script())

    def _start_operation(self, operation: str, script: str) -> None:
        OPERATION_RESULT_PATH.unlink(missing_ok=True)
        OPERATION_META_PATH.write_text(
            json.dumps({"operation": operation, "started_at": now_string()}, indent=2),
            encoding="utf-8",
        )

        terminal_command = self._build_terminal_command(script)
        if terminal_command is None:
            QMessageBox.warning(None, APP_NAME, "No supported terminal emulator was found.")
            return
        try:
            subprocess.Popen(terminal_command, cwd=BASE_DIR)
        except Exception as exc:
            QMessageBox.critical(None, APP_NAME, f"Failed to launch terminal: {exc}")
            return

        self.active_operation = operation
        self.operation_timer.start()
        self._refresh_ui()

    def _poll_operation_result(self) -> None:
        if not self.active_operation or not OPERATION_RESULT_PATH.exists():
            return
        raw = OPERATION_RESULT_PATH.read_text(encoding="utf-8", errors="replace").strip()
        try:
            exit_code = int(raw)
        except ValueError:
            return

        operation = self.active_operation
        self.active_operation = None
        self.operation_timer.stop()
        OPERATION_RESULT_PATH.unlink(missing_ok=True)

        self.state.last_operation = operation
        self.state.last_operation_at = now_string()
        if exit_code == 0 and operation == "delete_queue":
            self.state.queued_paths.clear()
        save_state(self.state)
        self._refresh_ui()

        if exit_code == 0:
            message = "Queue deleted." if operation == "delete_queue" else "Trash emptied."
            self._notify(message)
            return

        self._notify(f"Operation `{operation}` failed with exit code {exit_code}.", warning=True, timeout=5000)

    def _refresh_ui(self) -> None:
        count = len(self.state.queued_paths)
        self.drop_window.set_queue_summary(count)
        self.drop_window.meta_label.setText(self._window_meta_text())
        tooltip = f"{APP_NAME}\nQueue: {count} item{'s' if count != 1 else ''}"
        if self.active_operation:
            tooltip += f"\nRunning: {self.active_operation}"
        self.tray.setToolTip(tooltip)
        self.tray.setIcon(load_app_icon("busy" if self.active_operation else "queued" if count else "idle"))
        self.show_action.setText("Bin")
        self.delete_action.setEnabled(bool(count) and not self.active_operation)
        self.clear_action.setEnabled(bool(count))
        self.queue_action.setText(f"Review Queue ({count})")
        self.queue_action.setEnabled(bool(count))
        self.show_queue_button_state()
        self.install_launcher_action.setEnabled(not LAUNCHER_PATH.exists())
        self.remove_launcher_action.setEnabled(LAUNCHER_PATH.exists())
        self.enable_autostart_action.setEnabled(not AUTOSTART_PATH.exists())
        self.disable_autostart_action.setEnabled(AUTOSTART_PATH.exists())

    def show_queue_button_state(self) -> None:
        count = len(self.state.queued_paths)
        self.drop_window.show_queue_button.setEnabled(bool(count))
        self.drop_window.delete_button.setEnabled(bool(count) and not self.active_operation)

    def _window_meta_text(self) -> str:
        if self.active_operation:
            return f"Running: {self.active_operation}"
        if self.state.last_operation and self.state.last_operation_at:
            return f"Last action: {self.state.last_operation} at {self.state.last_operation_at}"
        return "Open the bin from the tray icon."

    def _action(self, text: str, handler) -> QAction:
        action = QAction(text, self)
        action.triggered.connect(handler)
        return action

    def _confirm(self, text: str) -> bool:
        return QMessageBox.question(None, APP_NAME, text) == QMessageBox.StandardButton.Yes

    def _notify(self, text: str, *, warning: bool = False, timeout: int = 3000) -> None:
        icon = QSystemTrayIcon.MessageIcon.Warning if warning else QSystemTrayIcon.MessageIcon.Information
        self.tray.showMessage(APP_NAME, text, icon, timeout)

    def _write_desktop_file(self, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        exec_command = f'"{(BASE_DIR / "run.sh").resolve()}"'
        desktop_text = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={APP_NAME}\n"
            "Comment=Tray bin with drag and drop queue\n"
            f"Exec={exec_command}\n"
            f"Path={BASE_DIR}\n"
            f"Icon={ICON_PATH}\n"
            "Terminal=false\n"
            "Categories=System;Utility;FileTools;\n"
            "StartupNotify=false\n"
            f"StartupWMClass={APP_ID}\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        target.write_text(desktop_text, encoding="utf-8")

    def install_launcher(self) -> None:
        self._write_desktop_file(LAUNCHER_PATH)
        self._refresh_ui()
        self._notify(f"Launcher created at {LAUNCHER_PATH}", timeout=4000)

    def remove_launcher(self) -> None:
        if not LAUNCHER_PATH.exists():
            QMessageBox.information(None, APP_NAME, "The desktop launcher does not exist.")
            return
        if not self._confirm("Remove the desktop launcher?"):
            return
        LAUNCHER_PATH.unlink(missing_ok=True)
        self._refresh_ui()
        self._notify("Desktop launcher removed.", timeout=4000)

    def enable_autostart(self) -> None:
        self._write_desktop_file(AUTOSTART_PATH)
        self._refresh_ui()
        self._notify("Autostart enabled.", timeout=4000)

    def disable_autostart(self) -> None:
        AUTOSTART_PATH.unlink(missing_ok=True)
        self._refresh_ui()
        self._notify("Autostart disabled.", timeout=4000)

    def _build_delete_script(self) -> str:
        batch_file = shlex.quote(str(QUEUE_BATCH_PATH))
        result_file = shlex.quote(str(OPERATION_RESULT_PATH))
        return (
            "set -euo pipefail; "
            f"mapfile -t TARGETS < {batch_file}; "
            "if [ ${#TARGETS[@]} -eq 0 ]; then echo 0 > "
            f"{result_file}; exit 0; fi; "
            "echo 'SudoTrash will delete these paths:'; "
            "printf ' - %s\\n' \"${TARGETS[@]}\"; "
            "echo; "
            "set +e; "
            "sudo rm -rf -- \"${TARGETS[@]}\"; "
            "status=$?; "
            "set -e; "
            f"echo \"$status\" > {result_file}; "
            "if [ $status -eq 0 ]; then echo; echo 'Deletion finished successfully.'; "
            "else echo; echo \"Deletion failed with code $status.\"; fi; "
            "echo; read -rp 'Press Enter to close... ' _"
        )

    def _build_empty_trash_script(self) -> str:
        trash_files = shlex.quote(str(TRASH_FILES_DIR))
        trash_info = shlex.quote(str(TRASH_INFO_DIR))
        result_file = shlex.quote(str(OPERATION_RESULT_PATH))
        return (
            "set -euo pipefail; "
            f"mkdir -p {trash_files} {trash_info}; "
            "echo 'SudoTrash will empty:'; "
            f"echo ' - {TRASH_FILES_DIR}'; "
            f"echo ' - {TRASH_INFO_DIR}'; "
            "echo; "
            "set +e; "
            f"find {trash_files} -mindepth 1 -maxdepth 1 -print0 | xargs -0r sudo rm -rf --; "
            f"find {trash_info} -mindepth 1 -maxdepth 1 -print0 | xargs -0r sudo rm -rf --; "
            "status=$?; "
            "set -e; "
            f"echo \"$status\" > {result_file}; "
            "if [ $status -eq 0 ]; then echo; echo 'Trash is empty.'; "
            "else echo; echo \"Empty trash failed with code $status.\"; fi; "
            "echo; read -rp 'Press Enter to close... ' _"
        )

    def _build_terminal_command(self, script: str) -> list[str] | None:
        for terminal in TERMINALS:
            path = shutil.which(terminal)
            if not path:
                continue
            if terminal == "kitty":
                return [path, "bash", "-lc", script]
            if terminal == "xfce4-terminal":
                return [path, "--hold", "--command", f"bash -lc {shlex.quote(script)}"]
            if terminal in {"alacritty", "konsole", "xterm"}:
                return [path, "-e", "bash", "-lc", script]
            if terminal == "gnome-terminal":
                return [path, "--", "bash", "-lc", script]
            if terminal == "wezterm":
                return [path, "start", "--always-new-process", "bash", "-lc", script]
        return None


def ensure_state_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def load_state() -> PersistedState:
    if not STATE_PATH.exists():
        state = PersistedState()
        save_state(state)
        return state
    try:
        raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return PersistedState(
            queued_paths=[str(Path(path)) for path in raw.get("queued_paths", [])],
            last_operation=str(raw.get("last_operation", "")),
            last_operation_at=str(raw.get("last_operation_at", "")),
        )
    except Exception:
        state = PersistedState()
        save_state(state)
        return state


def save_state(state: PersistedState) -> None:
    STATE_PATH.write_text(json.dumps(asdict(state), indent=2), encoding="utf-8")


def now_string() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def build_icon(mode: str) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    body = QRect(16, 18, 32, 34)
    lid = QRect(12, 12, 40, 8)
    line = QColor("#ffffff")
    badge = QColor("#ffffff") if mode == "busy" else QColor(255, 255, 255, 210)

    pen = painter.pen()
    pen.setColor(line)
    pen.setWidth(4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(body, 6, 6)
    painter.drawRoundedRect(lid, 4, 4)
    painter.drawLine(26, 10, 38, 10)
    painter.drawLine(27, 26, 27, 42)
    painter.drawLine(32, 26, 32, 42)
    painter.drawLine(37, 26, 37, 42)

    if mode in {"busy", "queued"}:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(badge)
        painter.drawEllipse(QRect(44, 10, 8, 8))

    painter.end()
    return QIcon(pixmap)


def load_app_icon(mode: str = "idle") -> QIcon:
    if ICON_PATH.exists():
        icon = QIcon(str(ICON_PATH))
        if not icon.isNull():
            return icon
    return build_icon(mode)


class SingleInstanceGuard(QObject):
    def __init__(self, callback, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._callback = callback
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._handle_new_connection)

    def listen(self) -> bool:
        QLocalServer.removeServer(INSTANCE_SERVER_NAME)
        return self._server.listen(INSTANCE_SERVER_NAME)

    def _handle_new_connection(self) -> None:
        socket = self._server.nextPendingConnection()
        if socket is None:
            return
        socket.waitForReadyRead(250)
        self._callback()
        socket.disconnectFromServer()


def notify_existing_instance() -> bool:
    socket = QLocalSocket()
    socket.connectToServer(INSTANCE_SERVER_NAME)
    if not socket.waitForConnected(300):
        return False
    socket.write(b"show")
    socket.flush()
    socket.waitForBytesWritten(300)
    socket.disconnectFromServer()
    return True


def apply_desktop_identity(app: QApplication) -> None:
    if LAUNCHER_PATH.exists():
        app.setDesktopFileName(APP_ID)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    apply_desktop_identity(app)
    app.setWindowIcon(load_app_icon())
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, APP_NAME, "System tray is not available.")
        return 1
    if notify_existing_instance():
        return 0
    _controller = SudoTrashApp(app)
    _guard = SingleInstanceGuard(_controller.show_from_external_trigger, app)
    if not _guard.listen():
        QMessageBox.critical(None, APP_NAME, "Another SudoTrash instance is already running.")
        return 1
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
