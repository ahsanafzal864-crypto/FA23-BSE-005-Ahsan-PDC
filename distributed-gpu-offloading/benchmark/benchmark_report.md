# CSC-334 Benchmark Report

## Objective

Compare local CPU transcoding with end-to-end remote rendering, including video upload, server queue/render time, and rendered video download. The benchmark reports:

- $T_{local}$: local `libx264` command wall time.
- $T_{upload}$: client time spent sending the framed request and source bytes.
- $T_{gpu}$: server-side FFmpeg command wall time (reported by the worker; this includes FFmpeg startup and finalization).
- $T_{download}$: time to receive the rendered payload.
- $T_{offload}$: end-to-end wall time from connection attempt through verified output receipt.
- $S = T_{local} / T_{offload}$: end-to-end speedup; values above 1 indicate offloading was faster.

## Test Environment

No benchmark video, reachable remote server, or hardware inventory was supplied with this workspace. Accordingly, no hardware-dependent result is represented as a measurement here. Record the actual values on the machines used for the run.

| Component | Record for the measured run |
|---|---|
| Client CPU / core count | Obtain with Windows `Get-CimInstance Win32_Processor` or Linux `lscpu` |
| Client RAM | Obtain with Windows `Get-CimInstance Win32_ComputerSystem` or Linux `free -h` |
| Client OS / Python / FFmpeg | Record OS version, `python --version`, and `ffmpeg -version` |
| Server CPU / RAM | Record the same CPU and memory details on the server |
| Server GPU / VRAM / driver | Record `nvidia-smi` output; note “CPU fallback” when no supported NVIDIA GPU is available |
| Network | Record link type, negotiated Ethernet/Wi-Fi speed, and observed RTT |
| Source video | Record filename, codec, duration, frame size, and file size |

## Comparative Results

The following is the run sheet for the three rubric resolutions. Cells are intentionally marked **Not measured** rather than filled with fabricated timings. The executable benchmark prints measured values and the encoder actually selected; copy one run's output here together with the environment above.

| Output resolution | $T_{local}$ | $T_{upload}$ | $T_{gpu}$ | $T_{download}$ | $T_{offload}$ | Speedup $S$ | Encoder used |
|---|---:|---:|---:|---:|---:|---:|---|
| 1280x720 | Not measured | Not measured | Not measured | Not measured | Not measured | Not measured | Not measured |
| 1920x1080 | Not measured | Not measured | Not measured | Not measured | Not measured | Not measured | Not measured |
| 3840x2160 | Not measured | Not measured | Not measured | Not measured | Not measured | Not measured | Not measured |

Run the full set from the project root after starting the server:

```powershell
python benchmark/benchmark_runner.py --input C:\path\to\sample.mp4 --server-ip 192.168.1.1
```

For a defensible comparison, use the same source file, bitrate, and FFmpeg versions for each resolution. Run each case at least three times, report the median, and keep the source and output settings fixed. The script performs one local and one remote run for each requested resolution; repeat the command for repeated trials. The remote `$T_{offload}$` includes connection setup and queueing, so it is the correct value for the speedup calculation. `T_upload + T_gpu + T_download` is a useful component breakdown but may not exactly equal the total due to queueing and protocol overhead.

## Analysis

Offloading pays a fixed transfer cost before GPU throughput can help. For short clips, small input files, fast local CPUs, or constrained networks, upload and download can exceed the GPU time saved; speedup may then be below 1. As source duration and file size grow, a substantially faster GPU can process frames quickly enough to amortize those transfer costs, especially when the client has a slower CPU and a high-throughput wired link. Output size matters too: a high-bitrate render can make the download leg a significant fraction of total time.

Resolution alone does not establish that offloading is beneficial. A 4K render has more computation per frame, which can favor GPU execution, but it may also increase input/output sizes and encoding work. The actual break-even point depends on codec, duration, bitrate, network bandwidth, GPU model, CPU model, and concurrent queue load. Use the measured end-to-end speedup and transfer columns above rather than extrapolating from GPU-only time.

## Reproducibility Notes

- The local baseline uses FFmpeg `libx264` with the `medium` preset.
- Remote runs request the selected encoder and use `h264_nvenc` when available; the server falls back to `libx264` otherwise and returns the encoder actually used.
- Server render time is measured around the FFmpeg process and does not include upload, queue wait, or result transfer.
- The client and server verify SHA-256 checksums; a run fails rather than recording corrupted output.
- The benchmark is a single-shot comparison, not a statistically controlled performance study. Record warm/cold run conditions and use medians for a report-ready result.
