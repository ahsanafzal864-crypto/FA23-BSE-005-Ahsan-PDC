# Zero-Copy In-Memory Parallel Processing Studio

**CSC-334 Parallel and Distributed Computing - Assignment 04**
Author: Muhammad Ahsan (FA23-BSE-005)

A desktop application (CustomTkinter) that loads a large batch of high-resolution images into
**shared RAM**, processes them with a **multiprocessing process pool** without ever copying the
pixel data between processes, and benchmarks **single-core vs multi-core** execution with live
telemetry and speedup / efficiency graphs.

> Screenshots and GIFs go in `screenshots/` (see [Screenshots](#screenshots)).

---

## Features

| Task | What it does | File |
|------|--------------|------|
| 1. GUI & resource allocator | RAM slider (0.5-24 GB, presets 4/8/16/24), CPU core dropdown, live RAM gauge and one gauge per logical core (psutil, 500 ms refresh) | `gui.py` |
| 2. Zero-copy shared data engine | Input and output image batches live in `multiprocessing.shared_memory`; workers attach by *name* and read/write in place | `shared_engine.py` |
| 3. Parallel execution engine | `multiprocessing.Pool` + `map_async`, contiguous chunking, CPU-bound blur + Sobel pipeline over 500+ images | `shared_engine.py` |
| 4. Benchmarking | T1 vs Tp, Speedup `S = T1/Tp`, Efficiency `E = S/p`, live matplotlib graphs embedded in the GUI | `benchmark.py`, `gui.py` |
| 5. Documentation | This README, sample data generator, requirements | repo root |

Extras: "Compare Zero-Copy vs Pickle" button (measures the IPC overhead zero-copy removes),
real-image loading from any folder (Pillow), "Save preview" of processed images, headless CLI benchmark.

---

## Setup

Requirements: Python 3.10+ with Tkinter (included in the python.org installers; on Debian/Ubuntu: `sudo apt install python3-tk`).

```bash
git clone <your-repo-url>
cd <repo>
python -m venv venv
# Windows: venv\Scripts\activate      Linux/macOS: source venv/bin/activate
pip install -r requirements.txt

python main.py                      # start the GUI
python generate_sample_data.py      # (optional) create sample test images in ./sample_data
```

Headless benchmark (no GUI):

```bash
python benchmark.py --images 512 --passes 4 --cores 1 2 4 8 --plot benchmark.png
```

### How to use the GUI

1. Pick the **RAM allocation** (the slider decides how many 512x512 images fit; >= 0.5 GB gives 500+ images) and the **workload intensity**.
2. Optional: **Choose image folder** to use your own images (e.g. `sample_data/`), otherwise synthetic images are generated.
3. **Allocate & Load Dataset in RAM** - creates the shared-memory blocks and fills them.
4. **Run on Selected Cores** - runs on the chosen core count (a 1-core baseline T1 is run automatically if missing).
5. **Run Full Benchmark** - runs 1, 2, 4, 8, ... cores and draws the three live graphs.
6. **Compare: Zero-Copy vs Pickle**, **Save preview**, **Release RAM** (close + unlink the shared blocks).

Hardware guide: the RAM slider is capped at 80% of the currently *free* RAM so the OS does not start swapping.
The dropdown offers 1, 2, 4, 8, 16 and your machine's own logical core count; choosing more workers than logical cores works but is oversubscribed (low efficiency).

---

## Architecture

```
                        MAIN PROCESS (GUI + coordinator)
        +------------------------------------------------------------+
        |  CustomTkinter GUI  <--queue--  background thread          |
        |  psutil telemetry                 (benchmark / allocation) |
        |                                                            |
        |  SharedMemory "psm_in"  : uint8 [N, 512, 512, 3]  (input)  |
        |  SharedMemory "psm_out" : uint8 [N, 512, 512]     (output) |
        +----------------------+-------------------------------------+
                               |  tasks = (names, shape, start, end, passes)   <- tiny messages
              +----------------+----------------+
              v                v                v
        +-----------+    +-----------+    +-----------+
        | worker 0  |    | worker 1  | .. | worker p-1|     separate processes = separate GILs
        | attach by |    | attach by |    | attach by |
        | name      |    | name      |    | name      |
        | read  in[s:e]  | read in[s:e]   | read in[s:e]
        | write out[s:e] | write out[s:e] | write out[s:e]    <- disjoint slices, no locks needed
        +-----------+    +-----------+    +-----------+
```

### Why it is zero-copy
A normal `Pool.map(func, images)` **pickles** every image, pushes the bytes through a pipe, and the worker
**unpickles** them (copy 1 and 2), then pickles the result back (copy 3 and 4). For hundreds of MB this costs
CPU time and memory bandwidth.

Here the pixels are written *once* into a shared-memory block. Each task only contains the block's **name**
(a short string) and an index range. A worker calls `SharedMemory(name=...)`, which maps the *same physical RAM pages*
into its address space, and wraps them with `np.ndarray(..., buffer=shm.buf)` - a view, not a copy.

### Why no locks / race conditions
The batch is split into contiguous `[start, end)` chunks. Each chunk is processed by exactly one worker and
written to the matching slice of the output buffer. Slices never overlap, so concurrent access is safe without
synchronisation. The input buffer is read-only during the run.

### GIL bypass
Python threads cannot run CPU-bound bytecode in parallel (GIL). `multiprocessing.Pool` starts real OS processes,
each with its own interpreter and GIL, so all cores can work simultaneously.

### Chunking and load balancing
`p x 4` contiguous chunks are created for `p` workers; the pool hands out a new chunk whenever a worker is free
(dynamic scheduling), which absorbs small speed differences between cores.

### Fair benchmarking details
* `spawn` start method on every OS; the pool is created **and warmed up** before the timer starts, so process start-up is not counted.
* BLAS/OpenMP thread env vars are forced to 1, so the "1 core" run really uses one core.
* The same dataset and same code run for every core count; T1 uses `Pool(1)`.
* Workload: RGB to gray, N x 3x3 box blur, Sobel edge magnitude (NumPy, CPU-bound).

---

## Benchmark results

> Fill in with **your own machine's numbers** (run *Run Full Benchmark* and copy the table, then add the graph screenshot).

Machine: `<CPU model>, <cores/threads>, <RAM>`  |  Dataset: `<N images, X GB>`  |  Passes: `<n>`

| Cores (p) | Tp (s) | Speedup S = T1/Tp | Efficiency E = S/p |
|-----------|--------|-------------------|--------------------|
| 1 | | 1.00x | 100% |
| 2 | | | |
| 4 | | | |
| 8 | | | |

![benchmark](screenshots/benchmark_graph.png)

### Analysis (what to expect and why)
* **Speedup grows with cores but stays below the ideal `S = p`.** Parts of the job are serial (allocating/filling the dataset, task dispatch, result collection) - **Amdahl's law**: `S <= 1 / (f + (1-f)/p)`, where `f` is the serial fraction.
* **Efficiency drops as p grows.** More workers compete for the same memory bandwidth and shared last-level cache, and scheduling overhead rises.
* **Beyond the physical cores** (hyper-threads) the gain is small: two logical threads share one core's execution units.
* **Beyond the logical cores** (oversubscription) speedup stops or gets worse because of context switching.
* **Zero-copy vs pickle**: the comparison button shows the pickling approach is slower for the same workload, since pixel data has to be serialised and copied through pipes.
* A heavier workload (more blur passes) raises the compute-to-overhead ratio and therefore improves speedup and efficiency (Gustafson's law: bigger problems scale better).

---

## Project structure

```
.
├── main.py                 # entry point
├── gui.py                  # CustomTkinter UI, telemetry, live graphs
├── shared_engine.py        # shared-memory dataset, worker kernel, Pool wrapper
├── benchmark.py            # T1/Tp, S, E calculation + CLI
├── generate_sample_data.py # creates sample images
├── requirements.txt
├── sample_data/            # sample test images
├── screenshots/            # UI screenshots + GIFs
└── README.md
```

## Screenshots

Add to `screenshots/` and reference them here:
* https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/Assignment4/Pictures/1.png?raw=true - full window with telemetry gauges
* https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/Assignment4/Pictures/2.png?raw=true - final Tp / S / E graphs
* `multicore_usage.gif` - screen recording showing all CPU core gauges and RAM rising during a run

## Troubleshooting
* **`ModuleNotFoundError: tkinter`** - install Tk (`sudo apt install python3-tk`).
* **Leaked shared memory** (`/dev/shm/psm_*` on Linux) after a crash - delete those files manually; normally *Release RAM* / closing the window unlinks them.
* **Speedup ~1.0x** - your machine may have few cores, or the workload is too light: raise *blur passes* or allocate more RAM.
* **Windows**: run with `python main.py`; the entry point is guarded with `if __name__ == "__main__"` as required by `spawn`.
