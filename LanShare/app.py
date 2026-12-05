"""LANShare - LAN-based file & folder transfer (PySide6 GUI)."""
import os
import shutil
import sys
import tempfile
import threading

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

import core
from core import fmt_size, fmt_speed

STYLE = """
QMainWindow, QWidget { background: #f4f6fb; font-size: 13px; }
QLabel#title { font-size: 22px; font-weight: bold; color: #1b3a8a; }
QGroupBox { border: 1px solid #c9d2e8; border-radius: 8px; margin-top: 12px; padding: 10px; font-weight: bold; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QPushButton { background: #2f5fd0; color: white; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #2450b5; }
QPushButton:disabled { background: #a9b6d6; }
QPushButton#danger { background: #c0392b; }
QPushButton#green { background: #1e9e5a; }
QListWidget, QPlainTextEdit, QLineEdit, QTableWidget { background: white; border: 1px solid #c9d2e8; border-radius: 4px; }
QProgressBar { border: 1px solid #c9d2e8; border-radius: 6px; text-align: center; height: 22px; background: white; }
QProgressBar::chunk { background: #2f5fd0; border-radius: 5px; }
"""


# ------------------------------------------------------------- workers
class SendWorker(QThread):
    progress = Signal(object, object, float, str)
    ok = Signal(str)
    failed = Signal(str)

    def __init__(self, host, port, paths, compress):
        super().__init__()
        self.host, self.port, self.paths, self.compress = host, port, paths, compress
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        tmp = None
        try:
            if self.compress:
                tmp = tempfile.mkdtemp(prefix="lanshare_")
                z = core.make_zip(self.paths, tmp, lambda: self._cancel)
                entries = [(z, os.path.basename(z), os.path.getsize(z))]
            else:
                entries = core.collect_files(self.paths)
            if not entries:
                raise core.TransferError("Koi file nahi mili (folder khali hai?)")
            total, secs = core.send_entries(self.host, self.port, entries,
                                            self.progress.emit, lambda: self._cancel)
            self.ok.emit(f"Sent {len(entries)} file(s), {fmt_size(total)} in {secs:.1f}s "
                         f"({fmt_speed(total / max(secs, 1e-6))})")
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)


class DiscoverWorker(QThread):
    found = Signal(list)

    def run(self):
        try:
            self.found.emit(core.discover(2.0))
        except Exception:
            self.found.emit([])


class RxBridge(QObject):
    started = Signal(str, int, object)
    progress = Signal(object, object, float, str)
    done = Signal(str)
    error = Signal(str)


# ------------------------------------------------------------- sender tab
class SenderTab(QWidget):
    def __init__(self):
        super().__init__()
        self.paths, self.worker, self.scanner = [], None, None
        lay = QVBoxLayout(self)

        g1 = QGroupBox("1. Choose File / Folder")
        l1 = QVBoxLayout(g1)
        row = QHBoxLayout()
        b_files = QPushButton("Add Files...")
        b_folder = QPushButton("Add Folder...")
        b_rm = QPushButton("Remove Selected")
        b_clr = QPushButton("Clear")
        for b in (b_files, b_folder, b_rm, b_clr):
            row.addWidget(b)
        l1.addLayout(row)
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setMinimumHeight(90)
        l1.addWidget(self.list)
        self.lbl_sel = QLabel("Nothing selected")
        self.chk_zip = QCheckBox("Compress (ZIP) before sending - bonus")
        l1.addWidget(self.lbl_sel)
        l1.addWidget(self.chk_zip)
        lay.addWidget(g1)

        g2 = QGroupBox("2. Select Receiver PC")
        l2 = QVBoxLayout(g2)
        r2 = QHBoxLayout()
        self.btn_scan = QPushButton("Scan for PCs")
        self.manual = QLineEdit()
        self.manual.setPlaceholderText("ya manually IP likhein, e.g. 169.254.10.5")
        r2.addWidget(self.btn_scan)
        r2.addWidget(self.manual, 1)
        l2.addLayout(r2)
        self.devices = QListWidget()
        self.devices.setMaximumHeight(80)
        l2.addWidget(self.devices)
        lay.addWidget(g2)

        g3 = QGroupBox("3. Transfer")
        l3 = QVBoxLayout(g3)
        self.bar = QProgressBar()
        self.lbl_stat = QLabel("Idle")
        r3 = QHBoxLayout()
        self.btn_send = QPushButton("Start Transfer")
        self.btn_send.setObjectName("green")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("danger")
        self.btn_cancel.setEnabled(False)
        r3.addWidget(self.btn_send)
        r3.addWidget(self.btn_cancel)
        l3.addWidget(self.bar)
        l3.addWidget(self.lbl_stat)
        l3.addLayout(r3)
        lay.addWidget(g3)
        lay.addStretch()

        b_files.clicked.connect(self.add_files)
        b_folder.clicked.connect(self.add_folder)
        b_rm.clicked.connect(self.remove_selected)
        b_clr.clicked.connect(self.clear)
        self.btn_scan.clicked.connect(self.scan)
        self.btn_send.clicked.connect(self.start)
        self.btn_cancel.clicked.connect(lambda: self.worker and self.worker.cancel())
        self.scan()

    # selection
    def _refresh_sel(self):
        self.list.clear()
        for p in self.paths:
            self.list.addItem(("[Folder] " if os.path.isdir(p) else "[File] ") + p)
        entries = core.collect_files(self.paths) if self.paths else []
        self.lbl_sel.setText(f"{len(entries)} file(s), {fmt_size(sum(e[2] for e in entries))}"
                             if self.paths else "Nothing selected")

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Select files")
        self.paths += [f for f in files if f not in self.paths]
        self._refresh_sel()

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select folder")
        if d and d not in self.paths:
            self.paths.append(d)
        self._refresh_sel()

    def remove_selected(self):
        rows = sorted((self.list.row(i) for i in self.list.selectedItems()), reverse=True)
        for r in rows:
            del self.paths[r]
        self._refresh_sel()

    def clear(self):
        self.paths = []
        self._refresh_sel()

    # discovery
    def scan(self):
        self.btn_scan.setEnabled(False)
        self.btn_scan.setText("Scanning...")
        self.scanner = DiscoverWorker()
        self.scanner.found.connect(self._scan_done)
        self.scanner.start()

    def _scan_done(self, found):
        self.devices.clear()
        for name, ip, port in found:
            it = QListWidgetItem(f"{name}  ({ip})")
            it.setData(Qt.UserRole, (ip, port))
            self.devices.addItem(it)
        if found:
            self.devices.setCurrentRow(0)
        else:
            self.devices.addItem("Koi receiver nahi mila - dusre PC par Receiver start karein ya IP likhein")
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("Scan for PCs")

    # transfer
    def _target(self):
        ip = self.manual.text().strip()
        if ip:
            return ip, core.APP_PORT
        it = self.devices.currentItem()
        data = it.data(Qt.UserRole) if it else None
        return data if data else (None, None)

    def start(self):
        if not self.paths:
            return QMessageBox.warning(self, "LANShare", "Pehle file ya folder select karein.")
        host, port = self._target()
        if not host:
            return QMessageBox.warning(self, "LANShare", "Receiver select karein ya IP likhein.")
        self.bar.setValue(0)
        self.btn_send.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.lbl_stat.setText("Connecting...")
        self.worker = SendWorker(host, port, list(self.paths), self.chk_zip.isChecked())
        self.worker.progress.connect(self._progress)
        self.worker.ok.connect(lambda m: self._finish(m, True))
        self.worker.failed.connect(lambda m: self._finish(m, False))
        self.worker.start()

    def _progress(self, done, total, speed, name):
        self.bar.setValue(int(done * 100 / total) if total else 100)
        self.lbl_stat.setText(f"{fmt_size(done)} / {fmt_size(total)}   |   {fmt_speed(speed)}   |   {name}")

    def _finish(self, msg, ok):
        self.btn_send.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        if ok:
            self.bar.setValue(100)
        self.lbl_stat.setText(("Done: " if ok else "Error: ") + msg)
        (QMessageBox.information if ok else QMessageBox.critical)(self, "LANShare", msg)


# ------------------------------------------------------------- receiver tab
class ReceiverTab(QWidget):
    def __init__(self):
        super().__init__()
        self.server = None
        self.bridge = RxBridge()
        lay = QVBoxLayout(self)

        g1 = QGroupBox("Save Location")
        l1 = QHBoxLayout(g1)
        self.path = QLineEdit(os.path.join(os.path.expanduser("~"), "Downloads", "LANShare"))
        b_browse = QPushButton("Browse...")
        l1.addWidget(self.path, 1)
        l1.addWidget(b_browse)
        lay.addWidget(g1)

        g2 = QGroupBox("Receiver Status")
        l2 = QVBoxLayout(g2)
        self.lbl_ip = QLabel("Receiver band hai")
        self.btn = QPushButton("Start Receiver")
        self.btn.setObjectName("green")
        self.bar = QProgressBar()
        self.lbl_stat = QLabel("Idle")
        for w in (self.lbl_ip, self.btn, self.bar, self.lbl_stat):
            l2.addWidget(w)
        lay.addWidget(g2)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        lay.addWidget(self.log, 1)

        b_browse.clicked.connect(self.browse)
        self.btn.clicked.connect(self.toggle)
        self.bridge.started.connect(lambda s, n, t: (self.bar.setValue(0),
                                    self.log.appendPlainText(f"Incoming from {s}: {n} file(s), {fmt_size(t)}")))
        self.bridge.progress.connect(self._progress)
        self.bridge.done.connect(lambda m: (self.bar.setValue(100), self.log.appendPlainText("OK  " + m),
                                            self.lbl_stat.setText("Transfer complete")))
        self.bridge.error.connect(lambda m: (self.log.appendPlainText("ERR " + m),
                                             self.lbl_stat.setText("Transfer failed")))

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Save folder", self.path.text())
        if d:
            self.path.setText(d)

    def _progress(self, done, total, speed, name):
        self.bar.setValue(int(done * 100 / total) if total else 100)
        self.lbl_stat.setText(f"{fmt_size(done)} / {fmt_size(total)}   |   {fmt_speed(speed)}   |   {name}")

    def toggle(self):
        if self.server:
            self.server.stop()
            self.server = None
            self.btn.setText("Start Receiver")
            self.lbl_ip.setText("Receiver band hai")
            self.path.setEnabled(True)
            return
        cbs = {"on_start": self.bridge.started.emit, "on_progress": self.bridge.progress.emit,
               "on_done": self.bridge.done.emit, "on_error": self.bridge.error.emit}
        try:
            self.server = core.ReceiveServer(self.path.text(), cbs)
            self.server.start()
        except OSError as e:
            self.server = None
            return QMessageBox.critical(self, "LANShare",
                                        f"Receiver start nahi ho saka (port {core.APP_PORT} busy?)\n{e}")
        ips = ", ".join(core.get_local_ips()) or "no network found"
        self.lbl_ip.setText(f"Listening on port {core.APP_PORT} | IP: {ips}")
        self.btn.setText("Stop Receiver")
        self.path.setEnabled(False)
        self.log.appendPlainText(f"Receiver started. Saving to {self.server.base}")


# ------------------------------------------------------------- history tab
class HistoryTab(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        self.table = QTableWidget()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        btn = QPushButton("Refresh")
        btn.clicked.connect(self.load)
        lay.addWidget(btn)
        lay.addWidget(self.table)
        self.load()

    def load(self):
        rows = core.read_history()
        if not rows:
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            return
        head, data = rows[0], rows[:0:-1]   # newest first
        self.table.setColumnCount(len(head))
        self.table.setHorizontalHeaderLabels(head)
        self.table.setRowCount(len(data))
        for r, row in enumerate(data):
            for c, val in enumerate(row):
                if head[c] == "size":
                    val = fmt_size(int(val))
                self.table.setItem(r, c, QTableWidgetItem(val))
        self.table.resizeColumnsToContents()


# ------------------------------------------------------------- main window
class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LANShare - LAN-Based File Transfer")
        self.resize(760, 720)
        root = QWidget()
        lay = QVBoxLayout(root)
        title = QLabel("LANShare  |  File, Folder & Data Transfer over LAN")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        tabs = QTabWidget()
        self.hist = HistoryTab()
        tabs.addTab(SenderTab(), "Sender")
        tabs.addTab(ReceiverTab(), "Receiver")
        tabs.addTab(self.hist, "History")
        tabs.currentChanged.connect(lambda i: self.hist.load() if i == 2 else None)
        lay.addWidget(tabs)
        self.setCentralWidget(root)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    w = Main()
    w.show()
    sys.exit(app.exec())
