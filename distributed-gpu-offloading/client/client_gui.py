"""CustomTkinter desktop client for remote video rendering."""
from __future__ import annotations

import hashlib
import json
import socket
import struct
import threading
import time
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from typing import Any

import customtkinter as ctk

MAX_HEADER_BYTES = 1024 * 1024
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024 * 1024
VIDEO_TYPES = [("Video files", "*.mp4 *.mkv *.mov *.avi"), ("All files", "*.*")]


def recv_exact(connection: socket.socket, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        chunk = connection.recv(min(1024 * 1024, count - len(data)))
        if not chunk:
            raise ConnectionError("Server closed the connection before the response was complete")
        data.extend(chunk)
    return bytes(data)


def receive_frame(connection: socket.socket) -> tuple[dict[str, Any], bytes]:
    header_size = struct.unpack(">I", recv_exact(connection, 4))[0]
    if not 1 <= header_size <= MAX_HEADER_BYTES:
        raise ValueError("Server sent an invalid header length")
    header = json.loads(recv_exact(connection, header_size).decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("Server header must be a JSON object")
    payload_size = header.get("payload_length", 0)
    if not isinstance(payload_size, int) or not 0 <= payload_size <= MAX_PAYLOAD_BYTES:
        raise ValueError("Server sent an invalid payload length")
    payload = recv_exact(connection, payload_size) if payload_size else b""
    return header, payload


def send_frame(connection: socket.socket, header: dict[str, Any], payload: bytes = b"") -> None:
    outgoing = dict(header)
    outgoing["payload_length"] = len(payload)
    encoded = json.dumps(outgoing, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_HEADER_BYTES:
        raise ValueError("Request header exceeds the maximum size")
    connection.sendall(struct.pack(">I", len(encoded)) + encoded)
    if payload:
        connection.sendall(payload)


class OffloadClient(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Distributed GPU Renderer")
        self.geometry("900x760")
        self.minsize(760, 650)
        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")

        self.server_ip = ctk.StringVar(value="127.0.0.1")
        self.server_port = ctk.StringVar(value="5000")
        self.video_path = ctk.StringVar(value="No video selected")
        self.resolution = ctk.StringVar(value="1920x1080")
        self.bitrate = ctk.StringVar(value="4M")
        self.preset = ctk.StringVar(value="p4 (Medium)")
        self.encoder = ctk.StringVar(value="h264_nvenc")
        self.latency = ctk.StringVar(value="Latency: -- ms")
        self.progress_text = ctk.StringVar(value="Ready")
        self.selected_path: Path | None = None
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        title = ctk.CTkLabel(self, text="Distributed GPU Renderer", font=ctk.CTkFont(size=25, weight="bold"))
        title.grid(row=0, column=0, padx=24, pady=(22, 12), sticky="w")

        worker = ctk.CTkFrame(self, corner_radius=8)
        worker.grid(row=1, column=0, padx=24, pady=8, sticky="ew")
        worker.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(worker, text="Worker", font=ctk.CTkFont(size=16, weight="bold")).grid(
            row=0, column=0, columnspan=5, padx=16, pady=(12, 8), sticky="w"
        )
        ctk.CTkLabel(worker, text="Server IP").grid(row=1, column=0, padx=(16, 8), pady=(0, 14))
        ctk.CTkEntry(worker, textvariable=self.server_ip, width=170).grid(row=1, column=1, padx=6, pady=(0, 14), sticky="w")
        ctk.CTkLabel(worker, text="Port").grid(row=1, column=2, padx=(12, 6), pady=(0, 14))
        ctk.CTkEntry(worker, textvariable=self.server_port, width=90).grid(row=1, column=3, padx=6, pady=(0, 14))
        ctk.CTkButton(worker, text="Ping Worker", command=self._start_ping, width=120).grid(
            row=1, column=4, padx=(8, 16), pady=(0, 14)
        )
        ctk.CTkLabel(worker, textvariable=self.latency, text_color="#8cc9b0").grid(
            row=2, column=0, columnspan=5, padx=16, pady=(0, 12), sticky="w"
        )

        video = ctk.CTkFrame(self, corner_radius=8)
        video.grid(row=2, column=0, padx=24, pady=8, sticky="ew")
        video.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(video, text="Input video", font=ctk.CTkFont(size=16, weight="bold")).grid(
            row=0, column=0, padx=16, pady=(12, 4), sticky="w"
        )
        ctk.CTkLabel(video, textvariable=self.video_path, anchor="w", wraplength=600).grid(
            row=1, column=0, padx=16, pady=(2, 12), sticky="ew"
        )
        ctk.CTkButton(video, text="Select Video", command=self._select_video, width=130).grid(
            row=0, column=1, rowspan=2, padx=16, pady=12
        )

        settings = ctk.CTkFrame(self, corner_radius=8)
        settings.grid(row=3, column=0, padx=24, pady=8, sticky="ew")
        for column in range(4):
            settings.grid_columnconfigure(column, weight=1)
        ctk.CTkLabel(settings, text="Render settings", font=ctk.CTkFont(size=16, weight="bold")).grid(
            row=0, column=0, columnspan=4, padx=16, pady=(12, 4), sticky="w"
        )
        choices = (
            ("Resolution", self.resolution, ["1920x1080", "1280x720", "3840x2160"]),
            ("Bitrate", self.bitrate, ["2M", "4M", "8M", "16M"]),
            ("Preset", self.preset, ["p1 (Fastest)", "p4 (Medium)", "p7 (Slowest/Quality)"]),
            ("Encoder", self.encoder, ["h264_nvenc", "libx264"]),
        )
        for column, (label, variable, values) in enumerate(choices):
            ctk.CTkLabel(settings, text=label).grid(row=1, column=column, padx=12, pady=(4, 4), sticky="w")
            ctk.CTkOptionMenu(settings, variable=variable, values=values).grid(
                row=2, column=column, padx=12, pady=(0, 14), sticky="ew"
            )

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=4, column=0, padx=24, pady=(6, 8), sticky="nsew")
        actions.grid_columnconfigure(0, weight=1)
        self.render_button = ctk.CTkButton(
            actions,
            text="Offload & Render on GPU",
            command=self._start_render,
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.render_button.grid(row=0, column=0, sticky="ew")
        progress_row = ctk.CTkFrame(actions, fg_color="transparent")
        progress_row.grid(row=1, column=0, pady=(12, 4), sticky="ew")
        progress_row.grid_columnconfigure(0, weight=1)
        self.progress_bar = ctk.CTkProgressBar(progress_row)
        self.progress_bar.set(0)
        self.progress_bar.grid(row=0, column=0, padx=(0, 12), sticky="ew")
        ctk.CTkLabel(progress_row, textvariable=self.progress_text, width=130, anchor="e").grid(row=0, column=1)
        ctk.CTkLabel(actions, text="Live log", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=2, column=0, pady=(12, 5), sticky="w"
        )
        self.log_console = ctk.CTkTextbox(actions, activate_scrollbars=True, wrap="word")
        self.log_console.grid(row=3, column=0, sticky="nsew")
        actions.grid_rowconfigure(3, weight=1)
        self._append_log("Client ready. Select a video and connect to a worker.")

    def _append_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_console.configure(state="normal")
        self.log_console.insert("end", f"[{timestamp}] {message}\n")
        self.log_console.see("end")
        self.log_console.configure(state="disabled")

    def _log(self, message: str) -> None:
        self.after(0, self._append_log, message)

    def _connection_target(self) -> tuple[str, int] | None:
        host = self.server_ip.get().strip()
        try:
            port = int(self.server_port.get())
            if not host or not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self._append_log("Enter a valid server IP/host and port (1-65535).")
            return None
        return host, port

    def _start_ping(self) -> None:
        target = self._connection_target()
        if target is None:
            return
        threading.Thread(target=self._ping_worker, args=target, daemon=True).start()

    def _ping_worker(self, host: str, port: int) -> None:
        try:
            started = time.perf_counter()
            with socket.create_connection((host, port), timeout=5) as connection:
                connection.settimeout(10)
                send_frame(connection, {"type": "PING"})
                header, _ = receive_frame(connection)
            elapsed_ms = (time.perf_counter() - started) * 1000
            if header.get("type") != "PONG":
                raise RuntimeError(header.get("message", "Unexpected response to PING"))
            self.after(0, self.latency.set, f"Latency: {elapsed_ms:.1f} ms")
            self._log(f"PING/PONG to {host}:{port}: {elapsed_ms:.1f} ms round trip")
        except Exception as exc:
            self.after(0, self.latency.set, "Latency: unavailable")
            self._log(f"Ping failed: {exc}")

    def _select_video(self) -> None:
        selected = filedialog.askopenfilename(filetypes=VIDEO_TYPES)
        if selected:
            self.selected_path = Path(selected)
            self.video_path.set(str(self.selected_path))
            self._log(f"Selected {self.selected_path.name}")

    def _start_render(self) -> None:
        if self.selected_path is None or not self.selected_path.is_file():
            self._append_log("Select an existing video file first.")
            return
        target = self._connection_target()
        if target is None:
            return
        host, port = target
        config = {
            "resolution": self.resolution.get(),
            "bitrate": self.bitrate.get(),
            "preset": self.preset.get().split(" ", 1)[0],
            "encoder": self.encoder.get(),
        }
        self.render_button.configure(state="disabled")
        self.progress_bar.set(0)
        self.progress_text.set("Uploading")
        threading.Thread(target=self._render_worker, args=(host, port, self.selected_path, config), daemon=True).start()

    def _render_worker(self, host: str, port: int, input_path: Path, config: dict[str, str]) -> None:
        try:
            payload = input_path.read_bytes()
            checksum = hashlib.sha256(payload).hexdigest()
            self._log(f"Uploading {input_path.name} ({len(payload):,} bytes)")
            self._log(f"Upload SHA-256: {checksum}")
            with socket.create_connection((host, port), timeout=15) as connection:
                connection.settimeout(600)
                send_frame(
                    connection,
                    {"type": "OFFLOAD_TASK", "filename": input_path.name, "sha256": checksum, "config": config},
                    payload,
                )
                self.after(0, self.progress_text.set, "Rendering")
                while True:
                    header, result_payload = receive_frame(connection)
                    message_type = header.get("type")
                    if message_type == "STATUS":
                        self._log(f"Server: {header.get('message', 'Status update')}")
                    elif message_type == "PROGRESS":
                        pct = max(0.0, min(100.0, float(header.get("percent", 0))))
                        self.after(0, self.progress_bar.set, pct / 100.0)
                        self.after(0, self.progress_text.set, f"{pct:.1f}%")
                        line = header.get("line")
                        if line:
                            self._log(f"FFmpeg: {line}")
                    elif message_type == "ERROR":
                        raise RuntimeError(header.get("message", "Server returned an error"))
                    elif message_type == "TASK_COMPLETE":
                        result_digest = hashlib.sha256(result_payload).hexdigest()
                        expected_digest = header.get("sha256", "")
                        if result_digest.lower() != str(expected_digest).lower():
                            raise RuntimeError("Rendered output SHA-256 verification failed")
                        output_name = header.get("filename")
                        if not isinstance(output_name, str) or Path(output_name).name != output_name:
                            raise RuntimeError("Server returned an unsafe output filename")
                        output_path = input_path.with_name(f"{input_path.stem}_rendered.mp4")
                        output_path.write_bytes(result_payload)
                        self.after(0, self.progress_bar.set, 1.0)
                        self.after(0, self.progress_text.set, "Complete")
                        self._log(f"Download SHA-256 verified: {result_digest}")
                        self._log(f"Saved output: {output_path}")
                        self._log(f"Encoder used: {header.get('encoder', 'unknown')}")
                        break
                    else:
                        raise RuntimeError(f"Unexpected server message type: {message_type}")
        except Exception as exc:
            self.after(0, self.progress_text.set, "Failed")
            self._log(f"Render failed: {exc}")
        finally:
            self.after(0, self.render_button.configure, {"state": "normal"})


if __name__ == "__main__":
    app = OffloadClient()
    app.mainloop()
