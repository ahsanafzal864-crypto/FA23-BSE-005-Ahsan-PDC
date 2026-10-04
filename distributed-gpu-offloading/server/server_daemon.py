"""Concurrent TCP task-offloading daemon."""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import signal
import socket
import struct
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gpu_worker import render_video

HOST = "0.0.0.0"
PORT = 5000
MAX_HEADER_BYTES = 1024 * 1024
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024 * 1024
MAX_PENDING_TASKS = 16
SOCKET_TIMEOUT_SECONDS = 600
ALLOWED_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi"}
RESOLUTIONS = {"1920x1080", "1280x720", "3840x2160"}
BITRATES = {"2M", "4M", "8M", "16M"}
PRESETS = {"p1", "p4", "p7"}
ENCODERS = {"h264_nvenc", "libx264"}
STORAGE_DIR = Path(__file__).resolve().parent / "server_storage"
LOGGER = logging.getLogger("gpu-offloading")


class ProtocolError(Exception):
    """A malformed or unsupported wire-protocol message."""


def recv_exact(connection: socket.socket, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        chunk = connection.recv(min(1024 * 1024, count - len(chunks)))
        if not chunk:
            raise ConnectionError("Peer closed the connection before the frame was complete")
        chunks.extend(chunk)
    return bytes(chunks)


def receive_frame(connection: socket.socket) -> tuple[dict[str, Any], bytes]:
    header_size = struct.unpack(">I", recv_exact(connection, 4))[0]
    if not 1 <= header_size <= MAX_HEADER_BYTES:
        raise ProtocolError("Invalid header length")
    try:
        header = json.loads(recv_exact(connection, header_size).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Header must contain valid UTF-8 JSON") from exc
    if not isinstance(header, dict):
        raise ProtocolError("Header JSON must be an object")
    payload_size = header.get("payload_length", 0)
    if not isinstance(payload_size, int) or not 0 <= payload_size <= MAX_PAYLOAD_BYTES:
        raise ProtocolError("Invalid payload_length")
    return header, recv_exact(connection, payload_size) if payload_size else b""


def send_frame(connection: socket.socket, header: dict[str, Any], payload: bytes = b"") -> None:
    outgoing = dict(header)
    outgoing["payload_length"] = len(payload)
    encoded = json.dumps(outgoing, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_HEADER_BYTES:
        raise ProtocolError("Outgoing header exceeds the maximum size")
    connection.sendall(struct.pack(">I", len(encoded)) + encoded)
    if payload:
        connection.sendall(payload)


def send_error(connection: socket.socket, message: str) -> None:
    try:
        send_frame(connection, {"type": "ERROR", "message": message[:4000]})
    except (OSError, ProtocolError):
        pass


def validate_task(header: dict[str, Any], payload: bytes) -> tuple[str, dict[str, str]]:
    filename = header.get("filename")
    checksum = header.get("sha256")
    config = header.get("config")
    if not isinstance(filename, str) or Path(filename).name != filename or not filename.strip():
        raise ProtocolError("filename must be a plain file name")
    if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise ProtocolError("Unsupported video format; use MP4, MKV, MOV, or AVI")
    if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
        raise ProtocolError("sha256 must be a 64-character hexadecimal digest")
    if hashlib.sha256(payload).hexdigest().lower() != checksum.lower():
        raise ProtocolError("Uploaded video SHA-256 checksum does not match")
    if not isinstance(config, dict):
        raise ProtocolError("config must be a JSON object")
    resolution = config.get("resolution")
    bitrate = config.get("bitrate")
    preset = config.get("preset")
    encoder = config.get("encoder")
    if resolution not in RESOLUTIONS or bitrate not in BITRATES or preset not in PRESETS or encoder not in ENCODERS:
        raise ProtocolError("Invalid render configuration")
    return filename, {"resolution": resolution, "bitrate": bitrate, "preset": preset, "encoder": encoder}


@dataclass
class RenderTask:
    connection: socket.socket
    filename: str
    payload: bytes
    config: dict[str, str]
    peer: str


class OffloadServer:
    def __init__(self, host: str = HOST, port: int = PORT, worker_count: int = 2) -> None:
        self.host = host
        self.port = port
        self.worker_count = max(1, worker_count)
        self.tasks: queue.Queue[RenderTask | None] = queue.Queue(maxsize=MAX_PENDING_TASKS)
        self.stopping = threading.Event()
        self.listener: socket.socket | None = None
        STORAGE_DIR.mkdir(parents=True, exist_ok=True)

    def start_workers(self) -> None:
        for index in range(self.worker_count):
            thread = threading.Thread(target=self._worker_loop, name=f"render-worker-{index + 1}", daemon=True)
            thread.start()

    def serve_forever(self) -> None:
        self.start_workers()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener = listener
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.host, self.port))
        listener.listen(64)
        LOGGER.info("Listening on %s:%d with %d render workers", self.host, self.port, self.worker_count)
        try:
            while not self.stopping.is_set():
                try:
                    connection, address = listener.accept()
                except OSError:
                    if self.stopping.is_set():
                        break
                    raise
                connection.settimeout(SOCKET_TIMEOUT_SECONDS)
                threading.Thread(
                    target=self._handle_connection,
                    args=(connection, address),
                    name=f"client-{address[0]}:{address[1]}",
                    daemon=True,
                ).start()
        finally:
            listener.close()
            self.listener = None
            self.shutdown()
            for _ in range(self.worker_count):
                self.tasks.put(None)
            self.tasks.join()

    def shutdown(self) -> None:
        if self.stopping.is_set():
            return
        self.stopping.set()
        if self.listener is not None:
            try:
                self.listener.close()
            except OSError:
                pass

    def _handle_connection(self, connection: socket.socket, address: tuple[str, int]) -> None:
        peer = f"{address[0]}:{address[1]}"
        try:
            header, payload = receive_frame(connection)
            message_type = header.get("type")
            if message_type == "PING":
                started = time.perf_counter()
                send_frame(connection, {"type": "PONG", "server_time": time.time(), "latency_ms": (time.perf_counter() - started) * 1000})
                connection.close()
                return
            if message_type != "OFFLOAD_TASK":
                raise ProtocolError(f"Unsupported message type: {message_type}")
            filename, config = validate_task(header, payload)
            send_frame(connection, {"type": "STATUS", "message": "Upload received and SHA-256 verified; queued for rendering"})
            task = RenderTask(connection, filename, payload, config, peer)
            self.tasks.put(task, timeout=10)
        except queue.Full:
            send_error(connection, "Render queue is full; retry later")
            connection.close()
        except (OSError, ConnectionError, ProtocolError, ValueError, TypeError) as exc:
            LOGGER.warning("Rejected request from %s: %s", peer, exc)
            send_error(connection, str(exc))
            connection.close()
        except Exception:
            LOGGER.exception("Unexpected request handler failure for %s", peer)
            send_error(connection, "Internal server error")
            connection.close()

    def _worker_loop(self) -> None:
        while True:
            task = self.tasks.get()
            if task is None:
                self.tasks.task_done()
                return
            try:
                self._process_task(task)
            except (OSError, ConnectionError, socket.timeout):
                LOGGER.info("Client %s disconnected during rendering", task.peer)
            except Exception:
                LOGGER.exception("Task failed for %s", task.peer)
                send_error(task.connection, "Render failed; check server logs for details")
            finally:
                try:
                    task.connection.close()
                except OSError:
                    pass
                self.tasks.task_done()

    def _process_task(self, task: RenderTask) -> None:
        LOGGER.info("Starting task from %s: %s", task.peer, task.filename)
        with tempfile.TemporaryDirectory(prefix="task-", dir=STORAGE_DIR) as temporary_dir:
            directory = Path(temporary_dir)
            input_path = directory / Path(task.filename).name
            output_path = directory / f"{Path(task.filename).stem}_rendered.mp4"
            input_path.write_bytes(task.payload)
            send_frame(task.connection, {"type": "STATUS", "message": "Rendering started"})

            def report_progress(percent: float, line: str) -> None:
                send_frame(task.connection, {"type": "PROGRESS", "percent": percent, "line": line[:1000]})

            result = render_video(input_path, output_path, task.config, report_progress)
            output = output_path.read_bytes()
            output_checksum = hashlib.sha256(output).hexdigest()
            send_frame(
                task.connection,
                {
                    "type": "TASK_COMPLETE",
                    "filename": output_path.name,
                    "sha256": output_checksum,
                    "encoder": result["encoder"],
                    "gpu_elapsed_sec": result["gpu_elapsed_sec"],
                },
                output,
            )
            LOGGER.info("Completed task from %s: %s", task.peer, output_path.name)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(threadName)s %(message)s")
    server = OffloadServer()
    for shutdown_signal in (signal.SIGINT, signal.SIGTERM):
        signal.signal(shutdown_signal, lambda _signum, _frame: server.shutdown())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
