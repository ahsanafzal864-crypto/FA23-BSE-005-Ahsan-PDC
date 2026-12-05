"""LANShare core: discovery, sender, receiver (pure sockets, no GUI)."""
import csv
import json
import os
import shutil
import socket
import struct
import tempfile
import threading
import time
import zipfile
from datetime import datetime

APP_PORT = 50505          # TCP: file transfer
DISCOVERY_PORT = 50506    # UDP: auto-discover PCs
MAGIC = b"LANSHARE_DISCOVER_V1"
CHUNK = 1024 * 1024       # 1 MB chunks
HISTORY_FILE = os.path.join(os.path.expanduser("~"), ".lanshare", "history.csv")


class TransferError(Exception):
    pass


# ---------------------------------------------------------------- helpers
def fmt_size(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024


def fmt_speed(bps):
    return fmt_size(bps) + "/s"


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise TransferError("Connection closed unexpectedly")
        buf += chunk
    return bytes(buf)


def send_msg(sock, obj):
    data = json.dumps(obj).encode("utf-8")
    sock.sendall(struct.pack("!I", len(data)) + data)


def recv_msg(sock):
    (length,) = struct.unpack("!I", recv_exact(sock, 4))
    if length > 20_000_000:
        raise TransferError("Header too large")
    return json.loads(recv_exact(sock, length).decode("utf-8"))


def get_local_ips():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def log_history(direction, peer, name, files, size, seconds, status):
    try:
        os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
        new = not os.path.exists(HISTORY_FILE)
        with open(HISTORY_FILE, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "direction", "peer", "name", "files", "size", "seconds", "status"])
            w.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), direction, peer, name,
                        files, size, f"{seconds:.1f}", status])
    except OSError:
        pass


def read_history():
    try:
        with open(HISTORY_FILE, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))
    except OSError:
        return []


class Meter:
    """Throttled progress reporter that also computes average speed."""

    def __init__(self, total, cb):
        self.total, self.cb = total, cb
        self.done, self.start, self.last = 0, time.time(), 0.0

    def add(self, n, name=""):
        self.done += n
        now = time.time()
        if self.cb and (now - self.last >= 0.1 or self.done >= self.total):
            self.last = now
            self.cb(self.done, self.total, self.done / max(now - self.start, 1e-6), name)


# ---------------------------------------------------------------- discovery
def _broadcast_targets():
    targets = {"255.255.255.255", "169.254.255.255"}
    for ip in get_local_ips():
        parts = ip.split(".")
        targets.add(".".join(parts[:3] + ["255"]))
    return targets


def discover(timeout=2.0):
    """Broadcast a probe and return [(name, ip, port)] of receivers found."""
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(("", 0))
    s.settimeout(0.3)
    for t in _broadcast_targets():
        try:
            s.sendto(MAGIC, (t, DISCOVERY_PORT))
        except OSError:
            pass
    end = time.time() + timeout
    while time.time() < end:
        try:
            data, addr = s.recvfrom(2048)
            info = json.loads(data.decode("utf-8"))
            found[addr[0]] = (info.get("name", addr[0]), addr[0], int(info.get("port", APP_PORT)))
        except socket.timeout:
            continue
        except (OSError, ValueError):
            continue
    s.close()
    return sorted(found.values())


class DiscoveryResponder(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self._halt = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("", DISCOVERY_PORT))
        self.sock.settimeout(0.5)

    def run(self):
        reply = json.dumps({"name": socket.gethostname(), "port": APP_PORT}).encode()
        while not self._halt.is_set():
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if data == MAGIC:
                try:
                    self.sock.sendto(reply, addr)
                except OSError:
                    pass
        self.sock.close()

    def stop(self):
        self._halt.set()


# ---------------------------------------------------------------- sender
def collect_files(paths):
    """Return [(abs_path, relative_path, size)] for files and folders (recursive)."""
    entries = []
    for p in paths:
        p = os.path.abspath(p)
        if os.path.isfile(p):
            entries.append((p, os.path.basename(p), os.path.getsize(p)))
        elif os.path.isdir(p):
            parent = os.path.dirname(p)
            for root, _dirs, files in os.walk(p):
                for fn in files:
                    full = os.path.join(root, fn)
                    try:
                        entries.append((full, os.path.relpath(full, parent).replace("\\", "/"),
                                        os.path.getsize(full)))
                    except OSError:
                        continue
    return entries


def make_zip(paths, tmp_dir, is_cancelled=lambda: False):
    name = os.path.basename(os.path.abspath(paths[0])) if len(paths) == 1 else "LANShare_bundle"
    zpath = os.path.join(tmp_dir, name + ".zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for abs_path, rel, _size in collect_files(paths):
            if is_cancelled():
                raise TransferError("Cancelled")
            z.write(abs_path, rel)
    return zpath


def send_entries(host, port, entries, on_progress=None, is_cancelled=lambda: False):
    total = sum(e[2] for e in entries)
    label = entries[0][1] if len(entries) == 1 else f"{len(entries)} files"
    start = time.time()
    status = "OK"
    try:
        try:
            s = socket.create_connection((host, port), timeout=10)
        except OSError as e:
            raise TransferError(f"Cannot connect to {host}:{port} ({e}). "
                                "Receiver start hai? Cable aur firewall check karein.")
        with s:
            s.settimeout(30)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            send_msg(s, {"sender": socket.gethostname(), "total": total,
                         "files": [{"path": rel, "size": size} for _a, rel, size in entries]})
            reply = recv_msg(s)
            if not reply.get("ok"):
                raise TransferError("Receiver rejected: " + reply.get("msg", "unknown reason"))
            meter = Meter(total, on_progress)
            if total == 0 and on_progress:
                on_progress(0, 0, 0.0, "")
            for abs_path, rel, size in entries:
                with open(abs_path, "rb") as f:
                    remaining = size
                    while remaining:
                        if is_cancelled():
                            raise TransferError("Cancelled")
                        chunk = f.read(min(CHUNK, remaining))
                        if not chunk:
                            raise TransferError(f"File changed while sending: {rel}")
                        s.sendall(chunk)
                        remaining -= len(chunk)
                        meter.add(len(chunk), rel)
            ack = recv_msg(s)
            if not ack.get("ok"):
                raise TransferError("Receiver error: " + ack.get("msg", ""))
    except Exception as e:
        status = "FAILED: " + str(e)
        raise
    finally:
        log_history("SENT", host, label, len(entries), total, time.time() - start, status)
    return total, time.time() - start


# ---------------------------------------------------------------- receiver
def safe_join(base, rel):
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or ":" in p for p in parts):
        raise TransferError(f"Unsafe path rejected: {rel}")
    target = os.path.normpath(os.path.join(base, *parts))
    if os.path.commonpath([base, target]) != base:
        raise TransferError(f"Unsafe path rejected: {rel}")
    return target


def unique_path(path):
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    i = 1
    while os.path.exists(f"{root} ({i}){ext}"):
        i += 1
    return f"{root} ({i}){ext}"


class ReceiveServer(threading.Thread):
    """callbacks: dict with on_start(sender,nfiles,total), on_progress(done,total,speed,name),
    on_done(summary), on_error(msg)"""

    def __init__(self, save_dir, callbacks):
        super().__init__(daemon=True)
        self.base = os.path.abspath(save_dir)
        os.makedirs(self.base, exist_ok=True)
        self.cb = callbacks
        self._halt = threading.Event()
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("", APP_PORT))      # raises OSError if port is busy
        self.srv.listen(5)
        self.srv.settimeout(0.5)
        self.responder = DiscoveryResponder()

    def start(self):
        self.responder.start()
        super().start()

    def run(self):
        while not self._halt.is_set():
            try:
                conn, addr = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn, addr), daemon=True).start()
        self.srv.close()

    def stop(self):
        self._halt.set()
        self.responder.stop()

    def _handle(self, conn, addr):
        peer = addr[0]
        start = time.time()
        total, nfiles, label, status = 0, 0, peer, "OK"
        try:
            with conn:
                conn.settimeout(30)
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                hdr = recv_msg(conn)
                files = hdr["files"]
                total = int(hdr["total"])
                nfiles = len(files)
                sender = hdr.get("sender", peer)
                label = files[0]["path"] if nfiles == 1 else f"{nfiles} files"
                try:
                    targets = [(safe_join(self.base, f["path"]), int(f["size"])) for f in files]
                    if shutil.disk_usage(self.base).free < total:
                        raise TransferError("Not enough disk space on receiver")
                except Exception as e:
                    send_msg(conn, {"ok": False, "msg": str(e)})
                    raise
                send_msg(conn, {"ok": True})
                if self.cb.get("on_start"):
                    self.cb["on_start"](sender, nfiles, total)
                meter = Meter(total, self.cb.get("on_progress"))
                for path, size in targets:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    path = unique_path(path)
                    name = os.path.relpath(path, self.base)
                    with open(path, "wb") as out:
                        remaining = size
                        while remaining:
                            chunk = conn.recv(min(CHUNK, remaining))
                            if not chunk:
                                raise TransferError("Sender disconnected mid-transfer")
                            out.write(chunk)
                            remaining -= len(chunk)
                            meter.add(len(chunk), name)
                    if os.path.getsize(path) != size:
                        raise TransferError(f"Size mismatch for {name}")
                send_msg(conn, {"ok": True})
            secs = time.time() - start
            if self.cb.get("on_done"):
                self.cb["on_done"](f"Received {nfiles} file(s), {fmt_size(total)} from {sender} "
                                   f"in {secs:.1f}s ({fmt_speed(total / max(secs, 1e-6))}) -> {self.base}")
        except Exception as e:
            status = "FAILED: " + str(e)
            if self.cb.get("on_error"):
                self.cb["on_error"](f"Transfer from {peer} failed: {e}")
        finally:
            log_history("RECEIVED", peer, label, nfiles, total, time.time() - start, status)
