"""Compare local CPU rendering with remote task offloading."""
from __future__ import annotations

import argparse
import hashlib
import json
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

MAX_HEADER_BYTES = 1024 * 1024
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024 * 1024
DEFAULT_RESOLUTIONS = ["1280x720", "1920x1080", "3840x2160"]


def recv_exact(connection: socket.socket, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        chunk = connection.recv(min(1024 * 1024, count - len(data)))
        if not chunk:
            raise ConnectionError("Server closed the connection before the response was complete")
        data.extend(chunk)
    return bytes(data)


def receive_frame(connection: socket.socket) -> tuple[dict[str, Any], bytes, float]:
    header_size = struct.unpack(">I", recv_exact(connection, 4))[0]
    if not 1 <= header_size <= MAX_HEADER_BYTES:
        raise ValueError("Server sent an invalid header length")
    header = json.loads(recv_exact(connection, header_size).decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("Server header must be a JSON object")
    payload_size = header.get("payload_length", 0)
    if not isinstance(payload_size, int) or not 0 <= payload_size <= MAX_PAYLOAD_BYTES:
        raise ValueError("Server sent an invalid payload length")
    download_started = time.perf_counter()
    payload = recv_exact(connection, payload_size) if payload_size else b""
    download_seconds = time.perf_counter() - download_started if payload_size else 0.0
    return header, payload, download_seconds


def send_frame(connection: socket.socket, header: dict[str, Any], payload: bytes = b"") -> float:
    outgoing = dict(header)
    outgoing["payload_length"] = len(payload)
    encoded = json.dumps(outgoing, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_HEADER_BYTES:
        raise ValueError("Request header exceeds the maximum size")
    started = time.perf_counter()
    connection.sendall(struct.pack(">I", len(encoded)) + encoded)
    if payload:
        connection.sendall(payload)
    return time.perf_counter() - started


def render_locally(input_path: Path, resolution: str, bitrate: str, preset: str) -> float:
    width, height = (int(part) for part in resolution.split("x"))
    with tempfile.TemporaryDirectory(prefix="local-render-") as temporary_dir:
        output_path = Path(temporary_dir) / "local_render.mp4"
        command = [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-y",
            "-i",
            str(input_path),
            "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-b:v",
            bitrate,
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        started = time.perf_counter()
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        elapsed = time.perf_counter() - started
        if result.returncode != 0:
            raise RuntimeError(f"Local FFmpeg failed: {result.stderr.strip()[-2000:]}")
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise RuntimeError("Local FFmpeg produced no output")
        return elapsed


def render_remotely(
    input_path: Path,
    payload: bytes,
    server_ip: str,
    port: int,
    resolution: str,
    bitrate: str,
    preset: str,
    encoder: str,
) -> dict[str, float | str]:
    checksum = hashlib.sha256(payload).hexdigest()
    overall_started = time.perf_counter()
    with socket.create_connection((server_ip, port), timeout=15) as connection:
        connection.settimeout(900)
        upload_seconds = send_frame(
            connection,
            {
                "type": "OFFLOAD_TASK",
                "filename": input_path.name,
                "sha256": checksum,
                "config": {"resolution": resolution, "bitrate": bitrate, "preset": preset, "encoder": encoder},
            },
            payload,
        )
        download_seconds = 0.0
        gpu_seconds = 0.0
        actual_encoder = "unknown"
        while True:
            header, output, received_seconds = receive_frame(connection)
            message_type = header.get("type")
            if message_type == "ERROR":
                raise RuntimeError(header.get("message", "Remote render failed"))
            if message_type == "TASK_COMPLETE":
                download_seconds = received_seconds
                expected = str(header.get("sha256", "")).lower()
                actual = hashlib.sha256(output).hexdigest()
                if actual != expected:
                    raise RuntimeError("Remote output checksum verification failed")
                gpu_seconds = float(header.get("gpu_elapsed_sec", 0.0))
                actual_encoder = str(header.get("encoder", "unknown"))
                break
            if message_type not in {"STATUS", "PROGRESS"}:
                raise RuntimeError(f"Unexpected remote message type: {message_type}")
    return {
        "upload": upload_seconds,
        "download": download_seconds,
        "gpu": gpu_seconds,
        "total": time.perf_counter() - overall_started,
        "encoder": actual_encoder,
    }


def print_table(rows: list[dict[str, float | str]]) -> None:
    headings = ("Resolution", "Local CPU", "Upload", "Remote GPU", "Download", "Offload total", "Speedup")
    widths = (12, 12, 10, 12, 10, 14, 9)
    line = "+" + "+".join("-" * (width + 2) for width in widths) + "+"
    print(line)
    print("|" + "|".join(f" {heading:<{width}} " for heading, width in zip(headings, widths)) + "|")
    print(line)
    for row in rows:
        values = (
            str(row["resolution"]),
            f"{float(row['local']):.2f}s",
            f"{float(row['upload']):.2f}s",
            f"{float(row['gpu']):.2f}s",
            f"{float(row['download']):.2f}s",
            f"{float(row['total']):.2f}s",
            f"{float(row['speedup']):.2f}x",
        )
        print("|" + "|".join(f" {value:<{width}} " for value, width in zip(values, widths)) + "|")
    print(line)
    print("Speedup = local CPU time / end-to-end offload time. Transfer columns are measured separately.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Source video (.mp4, .mkv, .mov, or .avi)")
    parser.add_argument("--server-ip", default="127.0.0.1", help="Offload server address")
    parser.add_argument("--port", default=5000, type=int, help="Offload server TCP port")
    parser.add_argument("--resolutions", nargs="+", default=DEFAULT_RESOLUTIONS, choices=DEFAULT_RESOLUTIONS)
    parser.add_argument("--bitrate", default="4M", choices=["2M", "4M", "8M", "16M"])
    parser.add_argument("--preset", default="p4", choices=["p1", "p4", "p7"])
    parser.add_argument("--encoder", default="h264_nvenc", choices=["h264_nvenc", "libx264"])
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.input.is_file():
        raise SystemExit(f"Input file does not exist: {args.input}")
    if args.input.suffix.lower() not in {".mp4", ".mkv", ".mov", ".avi"}:
        raise SystemExit("Input must be an MP4, MKV, MOV, or AVI video")
    payload = args.input.read_bytes()
    rows: list[dict[str, float | str]] = []
    print(f"Benchmark input: {args.input} ({len(payload):,} bytes)")
    for resolution in args.resolutions:
        print(f"Running {resolution}: local CPU render, then remote offload ...", flush=True)
        local_seconds = render_locally(args.input, resolution, args.bitrate, args.preset)
        remote = render_remotely(
            args.input, payload, args.server_ip, args.port, resolution, args.bitrate, args.preset, args.encoder
        )
        offload_seconds = float(remote["total"])
        rows.append(
            {
                "resolution": resolution,
                "local": local_seconds,
                "upload": float(remote["upload"]),
                "gpu": float(remote["gpu"]),
                "download": float(remote["download"]),
                "total": offload_seconds,
                "speedup": local_seconds / offload_seconds if offload_seconds else 0.0,
            }
        )
        print(f"  Remote encoder actually used: {remote['encoder']}")
    print_table(rows)


if __name__ == "__main__":
    main()
