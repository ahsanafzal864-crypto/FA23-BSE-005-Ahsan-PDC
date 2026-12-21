# Zero-Copy In-Memory Parallel Processing Studio
 
**CSC-334 Parallel and Distributed Computing - Assignment 04**
Author: Muhammad Ahsan (FA23-BSE-005)
 
This is a desktop app made with Python and CustomTkinter. It loads a big batch of images into **shared RAM**. Then it processes them on many CPU cores at the same time, and it **never copies the image data** between processes. The app also measures how much faster many cores are compared to one core, and shows live graphs.
 
---
 
## What the app can do
 
| Task | What it does | File |
|------|--------------|------|
| 1. GUI and resource allocator | A RAM slider (0.5-24 GB, with presets 4/8/16/24), a CPU core dropdown, a live RAM bar, and one live bar for every CPU core (updates every 500 ms with psutil) | `gui.py` |
| 2. Zero-copy shared data engine | The input images and output images live in `multiprocessing.shared_memory`. Workers open them by *name* and read and write them in place | `shared_engine.py` |
| 3. Parallel execution engine | `multiprocessing.Pool` with `map_async`. The work is split into chunks. Each image goes through a heavy CPU job (blur + Sobel edge detection). Works with 500+ images | `shared_engine.py` |
| 4. Benchmarking | Compares 1-core time (T1) with multi-core time (Tp). Shows Speedup `S = T1/Tp` and Efficiency `E = S/p` in live graphs inside the app | `benchmark.py`, `gui.py` |
| 5. Documentation | This README, a sample data script, and `requirements.txt` | repo root |
 
Extra features:
- A "Compare Zero-Copy vs Pickle" button. It shows how much time zero-copy saves.
- You can load your own images from any folder (using Pillow).
- A "Save preview" button to save some processed images.
- A command-line benchmark that runs without the GUI.
 
---
 
## Setup
 
You need Python 3.10 or newer with Tkinter. (The installer from python.org already includes Tkinter. On Ubuntu or Debian, run `sudo apt install python3-tk`.)
 
```bash
git clone <your-repo-url>
cd <repo>
python -m venv venv
# Windows: venv\Scripts\activate      Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
 
python main.py                      # start the app
python generate_sample_data.py      # (optional) make sample images in ./sample_data
```
 
Run the benchmark without the GUI:
 
```bash
python benchmark.py --images 512 --passes 4 --cores 1 2 4 8 --plot benchmark.png
```
 
### How to use the app
 
1. Choose the **RAM allocation**. The slider decides how many 512x512 images fit in memory. With 0.5 GB or more you get 500+ images. Also choose the **workload intensity** (how many blur passes each image gets).
2. Optional: click **Choose image folder** to use your own images (for example `sample_data/`). If you skip this, the app makes synthetic images.
3. Click **Allocate & Load Dataset in RAM**. This creates the shared memory blocks and fills them with images.
4. Click **Run on Selected Cores** to run on the number of cores you picked. If the 1-core time (T1) is missing, the app runs it first.
5. Click **Run Full Benchmark** to run on 1, 2, 4, 8 ... cores. The three graphs update live.
6. You can also use **Compare: Zero-Copy vs Pickle**, **Save preview**, and **Release RAM** (this frees the shared memory).
 
Hardware note: the RAM slider cannot go above 80% of your *free* RAM. This stops the computer from becoming slow because of swapping. The core dropdown shows 1, 2, 4, 8, 16 and the number of logical cores on your machine. If you pick more workers than logical cores, it still works, but it is slower per core.
 
---
 
## How it works
 
```
                        MAIN PROCESS (GUI + coordinator)
        +------------------------------------------------------------+
        |  CustomTkinter GUI  <--queue--  background thread          |
        |  psutil live stats                (benchmark / allocation) |
        |                                                            |
        |  Shared memory "input"  : uint8 [N, 512, 512, 3]           |
        |  Shared memory "output" : uint8 [N, 512, 512]              |
        +----------------------+-------------------------------------+
                               |  each task = (block names, shape, start, end, passes)
                               |  (a very small message, no image data)
              +----------------+----------------+
              v                v                v
        +-----------+    +-----------+    +-----------+
        | worker 0  |    | worker 1  | .. | worker p-1|   separate processes = separate GILs
        | open by   |    | open by   |    | open by   |
        | name      |    | name      |    | name      |
        | read  in[s:e]  | read  in[s:e]  | read  in[s:e]
        | write out[s:e] | write out[s:e] | write out[s:e]  <- different slices, no locks needed
        +-----------+    +-----------+    +-----------+
```
 
### Why it is "zero-copy"
With a normal `Pool.map(func, images)`, Python **pickles** every image (turns it into bytes), sends the bytes through a pipe, and the worker **unpickles** them. The result goes back the same way. That is four copies of the data. For hundreds of MB this wastes CPU time and memory speed.
 
In this app the pixels are written **only once** into a shared memory block. A task only carries the block's **name** (a short text) and a range of image numbers. The worker calls `SharedMemory(name=...)`, which opens the *same RAM* the main process uses. Then `np.ndarray(..., buffer=shm.buf)` wraps it as a NumPy array. This is a view, not a copy.
 
### Why there are no locks and no race conditions
The images are split into chunks `[start, end)`. Each chunk is handled by only one worker, and it writes only to its own part of the output. The parts never overlap, so workers cannot disturb each other. The input is only read during a run.
 
### How it gets around the GIL
Python's GIL lets only one thread run Python code at a time. So threads cannot speed up CPU-heavy work. `multiprocessing.Pool` starts real separate processes. Each process has its own GIL, so all cores can work together.
 
### Chunks and load balancing
For `p` workers the app makes `p x 4` chunks. When a worker finishes a chunk, it takes the next free one. This keeps all cores busy even if some are a little slower.
 
### How the benchmark is kept fair
- The app uses the `spawn` start method on every operating system. The worker pool is created and warmed up **before** the timer starts, so start-up time is not counted.
- BLAS/OpenMP thread settings are forced to 1. This makes sure the "1 core" run really uses one core.
- Every core count runs the same data and the same code. T1 uses `Pool(1)`.
- The job on each image: convert to gray, apply a 3x3 box blur several times, then Sobel edge detection (NumPy, CPU-heavy).
 
---
 
## Benchmark results
 
Machine: `<your CPU model>, 8 logical cores, 15.7 GB RAM` | Dataset: `1024 images (512x512), 1.0 GB` | Passes: `4`
 
| Cores (p) | Tp (s) | Speedup S = T1/Tp | Efficiency E = S/p |
|-----------|--------|-------------------|--------------------|
| 1 | ~70 | 1.00x | 100% |
| 2 | ~54 | 1.28x | 64% |
| 4 | ~16 | 4.4x | 109% |
| 8 | 14.36 | 4.8x | 61% |
 
### What the results mean
- **Speedup goes up with more cores, but it stays below the ideal `S = p`.** Some parts of the job cannot be split: filling the dataset, sending tasks, and collecting results. This is **Amdahl's law**: `S <= 1 / (f + (1-f)/p)`, where `f` is the part that cannot be split.
- **Efficiency goes down as cores increase.** More workers fight for the same memory speed and the same CPU cache. Managing more workers also costs more time.
- **After the physical cores are used up (hyper-threading), the gain is small.** Two logical threads share one real core.
- **If you use more workers than logical cores, there is no gain.** It can even get slower, because the system keeps switching between workers.
- **Zero-copy vs pickle:** the compare button shows that pickle is slower on the same job, because the image data must be turned into bytes and copied through pipes.
- **A heavier job gives a better speedup.** More blur passes means more real work compared to the fixed overhead (Gustafson's law: bigger problems scale better).
- **About the 109% at 4 cores:** efficiency above 100% is unusual. It is most likely caused by timing noise or CPU cache effects. Running the benchmark again with other apps closed gives cleaner numbers.
 
---
 
## Project structure
 
```
.
├── main.py                 # starts the app
├── gui.py                  # window, live stats, graphs
├── shared_engine.py        # shared memory data, worker job, process pool
├── benchmark.py            # T1/Tp, S, E calculation + command line
├── generate_sample_data.py # makes sample images
├── requirements.txt
├── sample_data/            # sample test images
├── screenshots/            # screenshots and GIFs
└── README.md
```
 
## Screenshots
 
Full window with live CPU and RAM bars:
 
![Full window with live telemetry](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/Assignment4/Pictures/1.png?raw=true)
 
Final graphs for time (Tp), speedup (S) and efficiency (E):
 
![Final Tp, S and E graphs](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/Assignment4/Pictures/2.png?raw=true)
 
---
 
## Troubleshooting
 
- **`ModuleNotFoundError: tkinter`**: install Tk (`sudo apt install python3-tk` on Ubuntu/Debian).
- **Shared memory left behind after a crash** (`/dev/shm/psm_*` on Linux): delete those files by hand. Normally the *Release RAM* button or closing the window frees them.
- **Speedup is about 1.0x**: your computer may have few cores, or the job is too light. Increase the *blur passes* or allocate more RAM.
- **Windows**: start the app with `python main.py`. The entry point is protected with `if __name__ == "__main__"`, which `spawn` needs.
 
