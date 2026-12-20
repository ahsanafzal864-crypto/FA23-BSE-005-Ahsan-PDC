"""
shared_engine.py
================
Zero-copy, in-memory data engine + Process Pool execution engine.

PDC concepts implemented here
-----------------------------
1. GIL bypass          : CPU-bound work runs in separate *processes* (multiprocessing.Pool),
                         each with its own interpreter and its own GIL.
2. Zero-copy sharing   : the image batch lives in a `multiprocessing.shared_memory` block.
                         Workers receive only the block *name* (a short string) and attach to
                         the same physical RAM pages -> no pickling, no IPC copy of pixel data.
3. In-memory chunking  : the batch is split into contiguous [start, end) index ranges, one task
                         per chunk. Each worker writes ONLY to its own output slice, so there
                         are no race conditions and no locks are needed.

Workload
--------
For every image: RGB -> grayscale -> N passes of 3x3 box blur -> Sobel edge magnitude.
It is a purely CPU-bound pipeline (numpy, single-threaded) so it scales with cores.
"""
from __future__ import annotations

import os

# Make sure numpy/BLAS never spawn their own threads: otherwise the "1 core" baseline (T1)
# would secretly use many cores and the speedup numbers would be wrong.
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
             "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_var, "1")

import multiprocessing as mp
import time
from multiprocessing import shared_memory
from typing import Callable, List, Optional, Tuple

import numpy as np

# --------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------
IMG_H = 512
IMG_W = 512
IMG_C = 3                      # RGB input
# One image costs: RGB input (H*W*3 bytes) + grayscale output (H*W bytes)
BYTES_PER_IMAGE = IMG_H * IMG_W * (IMG_C + 1)

# "spawn" works the same on Windows / Linux / macOS and is safe to use from a GUI process
# that already has threads running (fork + threads can deadlock).
CTX = mp.get_context("spawn")

ProgressCB = Optional[Callable[[float, str], None]]


# --------------------------------------------------------------------------------------
# Shared dataset (lives in RAM, owned by the main process)
# --------------------------------------------------------------------------------------
class SharedDataset:
    """
    Two shared-memory blocks:
        input  : uint8  (N, H, W, 3)   - source images
        output : uint8  (N, H, W)      - processed (edge-map) images
    The main process and ALL worker processes see the same physical memory.
    """

    def __init__(self, n_images: int, height: int = IMG_H, width: int = IMG_W):
        if n_images < 1:
            raise ValueError("n_images must be >= 1")
        self.n, self.h, self.w = int(n_images), int(height), int(width)
        self.in_shape = (self.n, self.h, self.w, IMG_C)
        self.out_shape = (self.n, self.h, self.w)
        in_bytes = int(np.prod(self.in_shape))
        out_bytes = int(np.prod(self.out_shape))

        self._closed = False
        self.in_shm = shared_memory.SharedMemory(create=True, size=in_bytes)
        try:
            self.out_shm = shared_memory.SharedMemory(create=True, size=out_bytes)
        except Exception:
            self.in_shm.close()
            self.in_shm.unlink()
            raise

        # NumPy arrays that are *views* on the shared buffers (no copy is made).
        self.input = np.ndarray(self.in_shape, dtype=np.uint8, buffer=self.in_shm.buf)
        self.output = np.ndarray(self.out_shape, dtype=np.uint8, buffer=self.out_shm.buf)
        self.output[:] = 0

    # ---- sizing helpers ------------------------------------------------------------
    @staticmethod
    def images_for_budget(gb: float, height: int = IMG_H, width: int = IMG_W) -> int:
        """How many images fit in `gb` GiB of RAM (input + output buffers together)."""
        return max(1, int(gb * 1024 ** 3 // (height * width * (IMG_C + 1))))

    @property
    def nbytes(self) -> int:
        return self.in_shm.size + self.out_shm.size

    # ---- filling the input buffer --------------------------------------------------
    def fill_synthetic(self, progress: ProgressCB = None, seed: int = 42) -> None:
        """Generate synthetic 'high-resolution' images directly inside shared RAM."""
        rng = np.random.default_rng(seed)
        yy, xx = np.mgrid[0:self.h, 0:self.w]
        base = ((np.sin(xx / 17.0) + np.cos(yy / 23.0) + 2.0) * 50.0).astype(np.uint8)  # 0..200
        block = 16
        for s in range(0, self.n, block):
            e = min(s + block, self.n)
            noise = rng.integers(0, 56, size=(e - s, self.h, self.w, IMG_C), dtype=np.uint8)
            self.input[s:e] = base[None, :, :, None] + noise           # max 255, no overflow
            if progress:
                progress(e / self.n, f"Generating images in shared RAM: {e}/{self.n}")

    def fill_from_folder(self, folder: str, progress: ProgressCB = None, max_unique: int = 200) -> None:
        """Load real images (Pillow), resize to H x W and write into shared RAM.
        If the folder has fewer images than the RAM budget needs, images are cycled."""
        from PIL import Image
        exts = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
        files = sorted(f for f in os.listdir(folder) if f.lower().endswith(exts))
        if not files:
            raise ValueError("No image files found in the selected folder.")
        loaded = []
        for i, f in enumerate(files[:max_unique]):
            img = Image.open(os.path.join(folder, f)).convert("RGB").resize((self.w, self.h))
            loaded.append(np.asarray(img, dtype=np.uint8))
            if progress:
                progress(0.3 * (i + 1) / min(len(files), max_unique), f"Reading {f}")
        for i in range(self.n):
            self.input[i] = loaded[i % len(loaded)]
            if progress and i % 64 == 0:
                progress(0.3 + 0.7 * (i + 1) / self.n, f"Copying into shared RAM: {i + 1}/{self.n}")

    # ---- misc ----------------------------------------------------------------------
    def preview(self, index: int) -> np.ndarray:
        return np.array(self.output[index])          # real copy, safe to keep

    def close(self) -> None:
        """Release the shared RAM. Must be called (otherwise the blocks can leak)."""
        if self._closed:
            return
        self._closed = True
        self.input = None                            # drop views first, or close() raises BufferError
        self.output = None
        for shm in (self.in_shm, self.out_shm):
            try:
                shm.close()
            except BufferError:
                pass
            try:
                shm.unlink()
            except FileNotFoundError:
                pass


# --------------------------------------------------------------------------------------
# The CPU-bound kernel and the worker entry points (module level => picklable for spawn)
# --------------------------------------------------------------------------------------
def _kernel(img: np.ndarray, passes: int) -> np.ndarray:
    """RGB image (H,W,3) -> blurred -> Sobel edge magnitude (H,W) uint8."""
    g = (0.299 * img[..., 0] + 0.587 * img[..., 1] + 0.114 * img[..., 2]).astype(np.float32)
    for _ in range(passes):                                          # 3x3 box blur
        p = np.pad(g, 1, mode="edge")
        g = (p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:] +
             p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:] +
             p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]) / 9.0
    p = np.pad(g, 1, mode="edge")                                    # Sobel
    gx = (p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[1:-1, :-2] + p[2:, :-2])
    gy = (p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[:-2, 1:-1] + p[:-2, 2:])
    mag = np.sqrt(gx * gx + gy * gy)
    return np.clip(mag * 2.0, 0, 255).astype(np.uint8)


def _attach(name: str) -> shared_memory.SharedMemory:
    """Attach to an existing shared block by name (zero-copy: just maps the same pages)."""
    try:
        return shared_memory.SharedMemory(name=name, track=False)    # Python 3.13+
    except TypeError:
        return shared_memory.SharedMemory(name=name)


def process_chunk(task: Tuple) -> Tuple[int, int, float]:
    """
    ZERO-COPY worker. `task` contains only small things: block names, shape ints, index range.
    The pixel data itself is never pickled - it is read from / written to shared RAM.
    """
    in_name, out_name, n, h, w, start, end, passes = task
    t0 = time.perf_counter()
    in_shm, out_shm = _attach(in_name), _attach(out_name)
    try:
        src = np.ndarray((n, h, w, IMG_C), dtype=np.uint8, buffer=in_shm.buf)
        dst = np.ndarray((n, h, w), dtype=np.uint8, buffer=out_shm.buf)
        for i in range(start, end):                  # this worker owns [start, end) exclusively
            dst[i] = _kernel(src[i], passes)
        del src, dst
    finally:
        in_shm.close()
        out_shm.close()
    return os.getpid(), end - start, time.perf_counter() - t0


def process_chunk_pickled(args: Tuple) -> np.ndarray:
    """BASELINE worker (for comparison only): receives a *pickled copy* of the images and
    returns a *pickled copy* of the result - exactly the overhead zero-copy avoids."""
    chunk, passes = args
    out = np.empty(chunk.shape[:3], dtype=np.uint8)
    for i in range(len(chunk)):
        out[i] = _kernel(chunk[i], passes)
    return out


# --------------------------------------------------------------------------------------
# Process pool wrapper
# --------------------------------------------------------------------------------------
def _init_worker(barrier) -> None:
    barrier.wait(120)          # every worker must be alive before timing starts


def _noop(_x: int) -> int:
    return 0


def chunk_bounds(n_items: int, n_chunks: int) -> List[Tuple[int, int]]:
    """Split [0, n_items) into n_chunks contiguous, (almost) equal-sized [start, end) ranges."""
    n_chunks = max(1, min(n_chunks, n_items))
    base, rem = divmod(n_items, n_chunks)
    bounds, s = [], 0
    for i in range(n_chunks):
        e = s + base + (1 if i < rem else 0)
        bounds.append((s, e))
        s = e
    return bounds


class WorkerPool:
    """A multiprocessing.Pool with exactly `p` workers, fully started ('warm') before use,
    so that process start-up time is not counted in the benchmark."""

    def __init__(self, p: int):
        self.p = int(p)
        barrier = CTX.Barrier(self.p)
        self.pool = CTX.Pool(self.p, initializer=_init_worker, initargs=(barrier,))
        self.pool.map(_noop, range(self.p), chunksize=1)

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


CHUNKS_PER_WORKER = 4      # >1 chunk per worker => dynamic load balancing via the pool's queue


def run_zero_copy(wp: WorkerPool, ds: SharedDataset, passes: int,
                  n_images: Optional[int] = None) -> Tuple[float, List[Tuple[int, int, float]]]:
    """Process `n_images` (default: all) with the zero-copy engine. Returns (Tp seconds, worker stats)."""
    n_use = min(n_images or ds.n, ds.n)
    bounds = chunk_bounds(n_use, wp.p * CHUNKS_PER_WORKER)
    tasks = [(ds.in_shm.name, ds.out_shm.name, ds.n, ds.h, ds.w, s, e, passes) for s, e in bounds]
    t0 = time.perf_counter()
    result = wp.pool.map_async(process_chunk, tasks, chunksize=1)
    stats = result.get()
    return time.perf_counter() - t0, stats


def run_pickled(wp: WorkerPool, ds: SharedDataset, passes: int, n_images: int) -> float:
    """Same workload, but data is pickled to/from the workers (the slow, classic way)."""
    n_use = min(n_images, ds.n)
    bounds = chunk_bounds(n_use, wp.p * CHUNKS_PER_WORKER)
    tasks = [(ds.input[s:e], passes) for s, e in bounds]
    t0 = time.perf_counter()
    result = wp.pool.map_async(process_chunk_pickled, tasks, chunksize=1)
    outs = result.get()
    elapsed = time.perf_counter() - t0
    del tasks, outs
    return elapsed
