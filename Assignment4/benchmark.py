"""
benchmark.py
============
Automated benchmarking suite:   T1 (1 core)  vs  Tp (p cores)

    Speedup     S = T1 / Tp
    Efficiency  E = S / p          (1.0 = perfect linear scaling)

Can be used from the GUI (gui.py) or from the command line:

    python benchmark.py --images 512 --passes 4 --cores 1 2 4 8 --plot results.png
"""
from __future__ import annotations

import argparse
import os
import threading
from typing import Callable, Dict, List, Optional

import shared_engine as eng

STANDARD_CORES = [1, 2, 4, 8, 16]


def default_core_counts(ncpu: Optional[int] = None) -> List[int]:
    """1,2,4,8,16 limited to the logical cores of this machine (+ the machine's own count)."""
    ncpu = ncpu or os.cpu_count() or 1
    counts = [c for c in STANDARD_CORES if c <= ncpu]
    if ncpu not in counts:
        counts.append(ncpu)
    return sorted(counts)


def speedup(t1: float, tp: float) -> float:
    return t1 / tp


def efficiency(s: float, p: int) -> float:
    return s / p


def compute_metrics(times: Dict[int, float]) -> List[dict]:
    """times = {cores: seconds}  ->  rows with Tp, S and E (S/E are None until T1 is known)."""
    t1 = times.get(1)
    rows = []
    for p in sorted(times):
        tp = times[p]
        s = speedup(t1, tp) if t1 else None
        e = efficiency(s, p) if s is not None else None
        rows.append({"cores": p, "time": tp, "speedup": s, "efficiency": e})
    return rows


def run_suite(ds: eng.SharedDataset, core_counts: List[int], passes: int,
              on_result: Optional[Callable[[int, float, list], None]] = None,
              on_status: Optional[Callable[[str], None]] = None,
              stop_event: Optional[threading.Event] = None,
              repeats: int = 1) -> Dict[int, float]:
    """Run the same workload once per core count (best of `repeats`) on the shared dataset."""
    times: Dict[int, float] = {}
    for i, p in enumerate(core_counts):
        if stop_event is not None and stop_event.is_set():
            if on_status:
                on_status("Benchmark stopped by user.")
            break
        if on_status:
            on_status(f"[{i + 1}/{len(core_counts)}] Running on {p} core(s) ...")
        best, best_stats = None, []
        with eng.WorkerPool(p) as wp:                    # pool start-up is excluded from timing
            for _ in range(max(1, repeats)):
                t, stats = eng.run_zero_copy(wp, ds, passes)
                if best is None or t < best:
                    best, best_stats = t, stats
        times[p] = best
        if on_result:
            on_result(p, best, best_stats)
    return times


# ------------------------------------------------------------------------------------
# Command-line interface (handy for testing without the GUI)
# ------------------------------------------------------------------------------------
def _print_table(times: Dict[int, float]) -> None:
    print(f"\n{'Cores':>5} | {'Tp (s)':>9} | {'Speedup':>8} | {'Efficiency':>10}")
    print("-" * 42)
    for r in compute_metrics(times):
        s = f"{r['speedup']:.2f}x" if r["speedup"] is not None else "-"
        e = f"{r['efficiency'] * 100:.1f}%" if r["efficiency"] is not None else "-"
        print(f"{r['cores']:>5} | {r['time']:>9.3f} | {s:>8} | {e:>10}")


def _save_plot(times: Dict[int, float], path: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = compute_metrics(times)
    cores = [r["cores"] for r in rows]
    fig, axes = plt.subplots(1, 3, figsize=(13, 4))
    axes[0].plot(cores, [r["time"] for r in rows], "o-", label="Measured Tp")
    if 1 in times:
        axes[0].plot(cores, [times[1] / c for c in cores], "--", label="Ideal T1/p")
    axes[0].set(title="Execution time", xlabel="cores", ylabel="seconds")
    if 1 in times:
        axes[1].plot(cores, [r["speedup"] for r in rows], "o-", label="Speedup S")
        axes[1].plot(cores, cores, "--", label="Ideal (S = p)")
        axes[2].plot(cores, [r["efficiency"] * 100 for r in rows], "o-", label="Efficiency E")
        axes[2].axhline(100, ls="--", color="gray", label="Ideal (100%)")
    axes[1].set(title="Speedup S = T1/Tp", xlabel="cores", ylabel="S")
    axes[2].set(title="Parallel efficiency E = S/p", xlabel="cores", ylabel="%")
    for ax in axes:
        ax.set_xticks(cores)
        ax.grid(alpha=0.3)
        ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    print(f"Graph saved to {path}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Headless T1/Tp benchmark of the zero-copy engine")
    ap.add_argument("--images", type=int, default=512, help="number of 512x512 images (>=500 for the assignment)")
    ap.add_argument("--passes", type=int, default=4, help="blur passes per image (workload intensity)")
    ap.add_argument("--cores", type=int, nargs="+", default=None, help="core counts, e.g. 1 2 4 8")
    ap.add_argument("--repeats", type=int, default=1, help="best-of-N runs per core count")
    ap.add_argument("--plot", type=str, default=None, help="save graph to this PNG path")
    args = ap.parse_args()

    cores = sorted(set(args.cores)) if args.cores else default_core_counts()
    if 1 not in cores:
        cores = [1] + cores
    gb = args.images * eng.BYTES_PER_IMAGE / 1024 ** 3
    print(f"Allocating {args.images} images ({gb:.2f} GB shared RAM) ...")
    ds = eng.SharedDataset(args.images)
    try:
        ds.fill_synthetic()
        times = run_suite(ds, cores, args.passes, repeats=args.repeats,
                          on_status=print,
                          on_result=lambda p, t, s: print(f"    p={p}: {t:.3f}s using {len({x[0] for x in s})} workers"))
        _print_table(times)
        if args.plot:
            _save_plot(times, args.plot)
    finally:
        ds.close()


if __name__ == "__main__":
    eng.mp.freeze_support()
    main()
