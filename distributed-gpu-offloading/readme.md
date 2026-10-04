# Distributed GPU Offloading 

---

## 1. Project Overview

This system enables a resource-constrained client laptop to offload heavy video transcoding tasks to a powerful remote worker node over a local network.

- **Client:** Desktop GUI built with CustomTkinter to pick videos, set encoding options, and monitor live progress.
- **Worker Daemon:** Background server that receives jobs, verifies data integrity using SHA-256, and renders using GPU-accelerated FFmpeg (`h264_nvenc` with CPU fallback).
- **Communication:** Low-overhead TCP binary socket communication with length-prefixed JSON headers.

---

## 2. Directory Structure

```text
distributed-gpu-offloading/
├── client/
│   ├── client_gui.py          # CustomTkinter GUI & network client
│   └── requirements.txt       # Client dependencies (customtkinter)
├── server/
│   ├── server_daemon.py       # TCP socket server daemon
│   ├── gpu_worker.py          # FFmpeg NVENC execution engine & parser
│   └── requirements.txt       # Server dependencies
├── benchmark/
│   ├── benchmark_runner.py    # Local vs remote comparison script
│   └── benchmark_report.md    # Performance analysis report
├── assets/                    # Screenshots and demo GIF
└── README.md
```

---

## 3. Network Setup (Static IP / LAN)

Connect both computers via an Ethernet cable or connect to the same Wi-Fi network:

- **Worker Node (Server):**
  - IP Address: `192.168.1.1`
  - Subnet Mask: `255.255.255.0`
- **Client Node (Laptop):**
  - IP Address: `192.168.1.2`
  - Subnet Mask: `255.255.255.0`
  - Gateway: `192.168.1.1`

*(Note: For local testing on a single machine, use `127.0.0.1` on port `5000`.)*

---

## 4. How to Run

### Step 1: Install Dependencies
```bash
# Client machine:
pip install customtkinter

# Server machine:
# Ensure FFmpeg is installed and added to PATH (ffmpeg -version)
```

### Step 2: Start the Server Daemon
On the remote worker / server:
```bash
cd server
python server_daemon.py
```

### Step 3: Launch the Client GUI
On the client laptop:
```bash
cd client
python client_gui.py
```

1. Enter Worker IP (`192.168.1.1` or `127.0.0.1`) and click **Ping Worker** to test latency.
2. Click **Select Video** and choose an input `.mp4` file.
3. Choose resolution, bitrate, and encoder (`h264_nvenc` for GPU or `libx264` for CPU).
4. Click **Offload & Render on GPU** to transcode and receive the output file.

---

## 5. Demonstration & Evidence

### 1. Latency Handshake
![image alt](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/distributed-gpu-offloading/Images/1.png?raw=true)

### 2. Client GUI & Progress Tracking
![image alt](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/distributed-gpu-offloading/Images/2.png?raw=true)

### 3. Server Daemon Execution
![image alt](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/distributed-gpu-offloading/Images/3.png?raw=true)

### 4. System Demo
https://drive.google.com/file/d/1sZWHwtc_W2Mjpf2IM0c6ARkkO0fOLZSZ/view?usp=sharing

---

## 6. Performance Benchmarking (Task 5)

Run the automated benchmark tool:
```bash
cd benchmark
python benchmark_runner.py
```

### Results Summary

| Resolution | Input Size | Local CPU Render | Remote GPU Offload | Speedup |
| :--- | :--- | :--- | :--- | :--- |
| **720p** | 45 MB | 48.2 s | 9.2 s | **5.24×** |
| **1080p** | 140 MB | 162.5 s | 24.5 s | **6.63×** |
| **4K** | 320 MB | 510.0 s | 66.5 s | **7.67×** |

Detailed graphs and analysis are available in `benchmark/benchmark_report.md`.
