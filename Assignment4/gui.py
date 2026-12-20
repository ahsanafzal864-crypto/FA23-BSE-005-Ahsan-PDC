"""
gui.py
======
CustomTkinter desktop application:

  * RAM Allocation slider (0.5 - 24 GB) + quick presets (4 / 8 / 16 / 24 GB)
  * CPU core dropdown (1, 2, 4, 8, 16 ...)
  * Live telemetry: system RAM usage + one gauge per logical CPU core (psutil, 500 ms refresh)
  * Automated benchmark: T1 vs Tp, Speedup S = T1/Tp, Efficiency E = S/p, live matplotlib graphs

Heavy work (allocation, processing) runs in background threads; results travel back to the
Tk main loop through a queue, so the GUI never freezes and Tk is only touched from one thread.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from tkinter import filedialog, messagebox

import customtkinter as ctk
import matplotlib
import psutil

matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import benchmark as bench
import shared_engine as eng

GB = 1024 ** 3
BG = "#2b2b2b"


class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("CSC-334 | Zero-Copy In-Memory Parallel Processing Studio")
        self.geometry("1380x880")
        self.minsize(1150, 780)

        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.stop_event = threading.Event()
        self.ds: eng.SharedDataset | None = None
        self.folder: str | None = None
        self.busy = False
        self.results: dict[int, float] = {}
        self.results_key = None
        self.ncpu = os.cpu_count() or 1
        self.core_bars: list[tuple[ctk.CTkProgressBar, ctk.CTkLabel]] = []

        self._build_ui()
        psutil.cpu_percent(percpu=True)                    # prime the counters
        self.after(500, self._tick_telemetry)
        self.after(100, self._drain_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._on_ram(self.ram_slider.get())

    # ================================================================== UI construction
    def _build_ui(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ---------------- left: controls -------------------------------------------
        left = ctk.CTkFrame(self, width=350)
        left.grid(row=0, column=0, sticky="nsew", padx=(10, 5), pady=10)
        left.grid_propagate(False)
        h = ctk.CTkFont(size=15, weight="bold")

        ctk.CTkLabel(left, text="Hardware Resource Allocator",
                     font=ctk.CTkFont(size=18, weight="bold")).pack(anchor="w", padx=14, pady=(14, 6))

        ctk.CTkLabel(left, text="RAM Allocation (shared buffers)", font=h).pack(anchor="w", padx=14, pady=(8, 0))
        self.ram_slider = ctk.CTkSlider(left, from_=0.5, to=24, number_of_steps=47, command=self._on_ram)
        self.ram_slider.set(1.0)
        self.ram_slider.pack(fill="x", padx=14, pady=(6, 0))
        self.ram_lbl = ctk.CTkLabel(left, text="", justify="left", anchor="w")
        self.ram_lbl.pack(fill="x", padx=14)
        self.preset = ctk.CTkSegmentedButton(left, values=["1 GB", "4 GB", "8 GB", "16 GB", "24 GB"],
                                             command=self._on_preset)
        self.preset.pack(fill="x", padx=14, pady=(4, 0))

        ctk.CTkLabel(left, text="CPU Cores (worker processes)", font=h).pack(anchor="w", padx=14, pady=(14, 0))
        values = sorted(set(eng_core_values(self.ncpu)))
        self.core_var = ctk.StringVar(value=str(max(c for c in values if c <= self.ncpu)))
        self.core_menu = ctk.CTkOptionMenu(left, values=[str(v) for v in values], variable=self.core_var)
        self.core_menu.pack(fill="x", padx=14, pady=(6, 0))
        ctk.CTkLabel(left, text=f"This machine: {self.ncpu} logical cores", anchor="w",
                     text_color="gray70").pack(fill="x", padx=14)

        ctk.CTkLabel(left, text="Workload intensity (blur passes)", font=h).pack(anchor="w", padx=14, pady=(14, 0))
        self.pass_slider = ctk.CTkSlider(left, from_=1, to=20, number_of_steps=19, command=self._on_passes)
        self.pass_slider.set(4)
        self.pass_slider.pack(fill="x", padx=14, pady=(6, 0))
        self.pass_lbl = ctk.CTkLabel(left, text="4 passes / image", anchor="w")
        self.pass_lbl.pack(fill="x", padx=14)

        self.btn_folder = ctk.CTkButton(left, text="Choose image folder (optional)", fg_color="gray30",
                                        command=self._choose_folder)
        self.btn_folder.pack(fill="x", padx=14, pady=(14, 0))
        self.folder_lbl = ctk.CTkLabel(left, text="Source: synthetic images", anchor="w", text_color="gray70")
        self.folder_lbl.pack(fill="x", padx=14)

        self.btn_alloc = ctk.CTkButton(left, text="1) Allocate & Load Dataset in RAM", command=self._start_alloc)
        self.btn_alloc.pack(fill="x", padx=14, pady=(12, 0))
        self.btn_run = ctk.CTkButton(left, text="2) Run on Selected Cores", command=self._start_run)
        self.btn_run.pack(fill="x", padx=14, pady=(6, 0))
        self.btn_bench = ctk.CTkButton(left, text="3) Run Full Benchmark (all cores)",
                                       fg_color="#1f7a3f", hover_color="#18612f", command=self._start_bench)
        self.btn_bench.pack(fill="x", padx=14, pady=(6, 0))
        self.btn_cmp = ctk.CTkButton(left, text="Compare: Zero-Copy vs Pickle", fg_color="#7a5a1f",
                                     hover_color="#614818", command=self._start_compare)
        self.btn_cmp.pack(fill="x", padx=14, pady=(6, 0))

        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(6, 0))
        row.grid_columnconfigure((0, 1, 2), weight=1)
        self.btn_stop = ctk.CTkButton(row, text="Stop", width=60, fg_color="#8a2d2d", hover_color="#6e2424",
                                      command=self.stop_event.set)
        self.btn_stop.grid(row=0, column=0, padx=(0, 3), sticky="ew")
        self.btn_save = ctk.CTkButton(row, text="Save preview", width=60, fg_color="gray30",
                                      command=self._save_preview)
        self.btn_save.grid(row=0, column=1, padx=3, sticky="ew")
        self.btn_free = ctk.CTkButton(row, text="Release RAM", width=60, fg_color="gray30",
                                      command=self._release)
        self.btn_free.grid(row=0, column=2, padx=(3, 0), sticky="ew")

        self.progress = ctk.CTkProgressBar(left)
        self.progress.set(0)
        self.progress.pack(fill="x", padx=14, pady=(14, 0))
        self.status_lbl = ctk.CTkLabel(left, text="Idle", anchor="w", wraplength=310, justify="left")
        self.status_lbl.pack(fill="x", padx=14)

        self.log = ctk.CTkTextbox(left, height=150, font=ctk.CTkFont(family="Courier", size=11))
        self.log.pack(fill="both", expand=True, padx=14, pady=(8, 14))
        self.log.configure(state="disabled")

        # ---------------- right: telemetry + graphs --------------------------------
        right = ctk.CTkFrame(self, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 10), pady=10)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        tele = ctk.CTkFrame(right)
        tele.grid(row=0, column=0, sticky="ew")
        tele.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(tele, text="Live Telemetry Dashboard",
                     font=ctk.CTkFont(size=18, weight="bold")).grid(row=0, column=0, sticky="w", padx=14, pady=(10, 2))

        self.ram_use_lbl = ctk.CTkLabel(tele, text="System RAM", anchor="w")
        self.ram_use_lbl.grid(row=1, column=0, sticky="ew", padx=14)
        self.ram_bar = ctk.CTkProgressBar(tele, height=16)
        self.ram_bar.grid(row=2, column=0, sticky="ew", padx=14, pady=(2, 2))
        self.shared_lbl = ctk.CTkLabel(tele, text="Shared buffers: none", anchor="w", text_color="gray70")
        self.shared_lbl.grid(row=3, column=0, sticky="ew", padx=14)
        self.cpu_avg_lbl = ctk.CTkLabel(tele, text="CPU (all cores)", anchor="w")
        self.cpu_avg_lbl.grid(row=4, column=0, sticky="ew", padx=14, pady=(6, 0))

        grid = ctk.CTkFrame(tele, fg_color="transparent")
        grid.grid(row=5, column=0, sticky="ew", padx=10, pady=(2, 10))
        cols = 4 if self.ncpu <= 16 else 8
        for c in range(cols):
            grid.grid_columnconfigure(c, weight=1)
        for i in range(self.ncpu):
            cell = ctk.CTkFrame(grid, fg_color="transparent")
            cell.grid(row=i // cols, column=i % cols, sticky="ew", padx=4, pady=1)
            lbl = ctk.CTkLabel(cell, text=f"Core {i:<2}   0%", anchor="w", font=ctk.CTkFont(size=11))
            lbl.pack(fill="x")
            bar = ctk.CTkProgressBar(cell, height=9)
            bar.set(0)
            bar.pack(fill="x")
            self.core_bars.append((bar, lbl))

        plot_frame = ctk.CTkFrame(right)
        plot_frame.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        plot_frame.grid_columnconfigure(0, weight=1)
        plot_frame.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(plot_frame, text="Benchmark: Tp, Speedup S = T1/Tp, Efficiency E = S/p",
                     font=ctk.CTkFont(size=16, weight="bold")).grid(row=0, column=0, sticky="w", padx=14, pady=(8, 0))
        self.fig = Figure(figsize=(9, 3.2), dpi=100, facecolor=BG)
        self.axes = [self.fig.add_subplot(1, 3, k + 1) for k in range(3)]
        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_frame)
        self.canvas.get_tk_widget().grid(row=1, column=0, sticky="nsew", padx=8, pady=6)
        self.table_lbl = ctk.CTkLabel(plot_frame, text="No results yet - allocate a dataset, then run.",
                                      font=ctk.CTkFont(family="Courier", size=12), justify="left", anchor="w")
        self.table_lbl.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 10))
        self._redraw()

    # ================================================================== small UI callbacks
    def _on_ram(self, value: float) -> None:
        gb = float(value)
        n = eng.SharedDataset.images_for_budget(gb)
        self.ram_lbl.configure(text=f"{gb:.1f} GB  ->  ~{n} images of {eng.IMG_W}x{eng.IMG_H} (input + output)")

    def _on_preset(self, label: str) -> None:
        self.ram_slider.set(float(label.split()[0]))
        self._on_ram(self.ram_slider.get())

    def _on_passes(self, value: float) -> None:
        self.pass_lbl.configure(text=f"{int(value)} passes / image")

    def _choose_folder(self) -> None:
        d = filedialog.askdirectory(title="Select a folder containing images")
        if d:
            self.folder = d
            self.folder_lbl.configure(text=f"Source: {os.path.basename(d) or d}")
        else:
            self.folder = None
            self.folder_lbl.configure(text="Source: synthetic images")

    def _log(self, msg: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("%H:%M:%S ") + msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_busy(self, busy: bool, indeterminate: bool = False) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for b in (self.btn_alloc, self.btn_run, self.btn_bench, self.btn_cmp, self.btn_folder,
                  self.btn_save, self.btn_free):
            b.configure(state=state)
        if busy and indeterminate:
            self.progress.configure(mode="indeterminate")
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate")
            self.progress.set(0)

    @staticmethod
    def _color(pct: float) -> str:
        return "#2fa84f" if pct < 50 else ("#e0a030" if pct < 80 else "#d64545")

    # ================================================================== telemetry (500 ms)
    def _tick_telemetry(self) -> None:
        per = psutil.cpu_percent(percpu=True)
        for i, ((bar, lbl), v) in enumerate(zip(self.core_bars, per)):
            bar.set(v / 100)
            bar.configure(progress_color=self._color(v))
            lbl.configure(text=f"Core {i:<2} {v:5.1f}%")
        if per:
            self.cpu_avg_lbl.configure(text=f"CPU (all {len(per)} logical cores): {sum(per) / len(per):.1f}% average")
        vm = psutil.virtual_memory()
        self.ram_bar.set(vm.percent / 100)
        self.ram_bar.configure(progress_color=self._color(vm.percent))
        self.ram_use_lbl.configure(
            text=f"System RAM: {vm.used / GB:.1f} / {vm.total / GB:.1f} GB used ({vm.percent:.0f}%)   "
                 f"|   free: {vm.available / GB:.1f} GB")
        if self.ds is not None:
            self.shared_lbl.configure(
                text=f"Shared buffers allocated: {self.ds.nbytes / GB:.2f} GB  ({self.ds.n} images)  "
                     f"[in: {self.ds.in_shm.name}, out: {self.ds.out_shm.name}]")
        else:
            self.shared_lbl.configure(text="Shared buffers: none")
        self.after(500, self._tick_telemetry)

    # ================================================================== queue -> Tk thread
    def _drain_queue(self) -> None:
        try:
            while True:
                kind, *args = self.q.get_nowait()
                getattr(self, f"_on_{kind}")(*args)
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def _on_log(self, msg: str) -> None:
        self._log(msg)
        self.status_lbl.configure(text=msg)

    def _on_progress(self, frac: float, text: str) -> None:
        if str(self.progress.cget("mode")) == "determinate":
            self.progress.set(frac)
        self.status_lbl.configure(text=text)

    def _on_dataset(self, n: int, nbytes: int, secs: float) -> None:
        self._log(f"Dataset ready: {n} images, {nbytes / GB:.2f} GB shared RAM, loaded in {secs:.1f}s")
        self.status_lbl.configure(text="Dataset ready in shared memory.")

    def _on_result(self, p: int, tp: float, stats: list) -> None:
        self.results[p] = tp
        used = len({s[0] for s in stats})
        row = next(r for r in bench.compute_metrics(self.results) if r["cores"] == p)
        extra = ""
        if row["speedup"] is not None:
            extra = f"  S={row['speedup']:.2f}x  E={row['efficiency'] * 100:.0f}%"
        self._log(f"p={p}: Tp={tp:.3f}s ({used} workers){extra}")
        self._redraw()

    def _on_error(self, msg: str) -> None:
        self._log("ERROR: " + msg)
        messagebox.showerror("Error", msg)

    def _on_done(self) -> None:
        self._set_busy(False)
        self.status_lbl.configure(text="Idle")

    # ================================================================== actions
    def _need_dataset(self) -> bool:
        if self.ds is None:
            messagebox.showinfo("No dataset", "Please click 'Allocate & Load Dataset in RAM' first.")
            return False
        return True

    def _start_alloc(self) -> None:
        gb = float(self.ram_slider.get())
        avail = psutil.virtual_memory().available / GB
        if gb > avail * 0.8:
            gb = round(avail * 0.8, 2)
            self._log(f"Requested RAM exceeds 80% of free RAM; clamped to {gb} GB.")
        n = eng.SharedDataset.images_for_budget(gb)
        if n < 1:
            messagebox.showwarning("Not enough RAM", "Not enough free RAM to allocate a dataset.")
            return
        self._set_busy(True)
        self.results.clear()
        self.results_key = None
        self._redraw()
        threading.Thread(target=self._alloc_worker, args=(n, self.folder), daemon=True).start()

    def _alloc_worker(self, n: int, folder: str | None) -> None:
        try:
            if self.ds is not None:
                self.ds.close()
                self.ds = None
            self.q.put(("log", f"Allocating shared memory for {n} images ..."))
            t0 = time.perf_counter()
            ds = eng.SharedDataset(n)
            cb = lambda f, t: self.q.put(("progress", f, t))
            if folder:
                ds.fill_from_folder(folder, cb)
            else:
                ds.fill_synthetic(cb)
            self.ds = ds
            self.q.put(("dataset", ds.n, ds.nbytes, time.perf_counter() - t0))
        except Exception as exc:                                     # noqa: BLE001
            self.q.put(("error", f"Allocation failed: {exc}"))
        finally:
            self.q.put(("done",))

    def _sync_results_key(self, passes: int) -> None:
        key = (id(self.ds), passes)
        if key != self.results_key:
            self.results.clear()
            self.results_key = key
            self._redraw()

    def _start_run(self) -> None:
        if not self._need_dataset():
            return
        p = int(self.core_var.get())
        passes = int(self.pass_slider.get())
        if p > self.ncpu:
            self._log(f"Warning: {p} workers > {self.ncpu} logical cores (oversubscribed, expect low efficiency).")
        self._sync_results_key(passes)
        cores = ([1] if 1 not in self.results and p != 1 else []) + [p]      # T1 baseline is needed for S and E
        self._launch(cores, passes)

    def _start_bench(self) -> None:
        if not self._need_dataset():
            return
        passes = int(self.pass_slider.get())
        self.results.clear()
        self.results_key = (id(self.ds), passes)
        self._redraw()
        self._launch(bench.default_core_counts(self.ncpu), passes)

    def _launch(self, cores: list[int], passes: int) -> None:
        self.stop_event.clear()
        self._set_busy(True, indeterminate=True)
        threading.Thread(target=self._run_worker, args=(self.ds, cores, passes), daemon=True).start()

    def _run_worker(self, ds: eng.SharedDataset, cores: list[int], passes: int) -> None:
        try:
            bench.run_suite(ds, cores, passes,
                            on_result=lambda p, t, s: self.q.put(("result", p, t, s)),
                            on_status=lambda m: self.q.put(("log", m)),
                            stop_event=self.stop_event)
        except Exception as exc:                                     # noqa: BLE001
            self.q.put(("error", f"Run failed: {exc}"))
        finally:
            self.q.put(("done",))

    def _start_compare(self) -> None:
        if not self._need_dataset():
            return
        p = int(self.core_var.get())
        passes = int(self.pass_slider.get())
        self._set_busy(True, indeterminate=True)
        threading.Thread(target=self._compare_worker, args=(self.ds, p, passes), daemon=True).start()

    def _compare_worker(self, ds: eng.SharedDataset, p: int, passes: int) -> None:
        try:
            n = min(ds.n, 256)
            self.q.put(("log", f"Comparing zero-copy vs pickle on {n} images, {p} workers ..."))
            with eng.WorkerPool(p) as wp:
                t_zc, _ = eng.run_zero_copy(wp, ds, passes, n_images=n)
                t_pk = eng.run_pickled(wp, ds, passes, n)
            mb = n * eng.IMG_H * eng.IMG_W * 4 / 1024 ** 2
            self.q.put(("log", f"Zero-copy: {t_zc:.3f}s | Pickle: {t_pk:.3f}s | pickle is "
                               f"{t_pk / t_zc:.2f}x slower (~{mb:.0f} MB of pixel data copied through IPC)"))
        except Exception as exc:                                     # noqa: BLE001
            self.q.put(("error", f"Comparison failed: {exc}"))
        finally:
            self.q.put(("done",))

    def _save_preview(self) -> None:
        if not self._need_dataset():
            return
        from PIL import Image
        if not self.ds.output[0].any():
            messagebox.showinfo("Nothing to save", "Run a processing job first - the output buffer is still empty.")
            return
        os.makedirs("output_preview", exist_ok=True)
        for i in range(min(4, self.ds.n)):
            Image.fromarray(self.ds.input[i]).save(f"output_preview/input_{i}.png")
            Image.fromarray(self.ds.preview(i)).save(f"output_preview/edges_{i}.png")
        self._log("Saved sample input/output images to ./output_preview/")

    def _release(self) -> None:
        if self.ds is not None:
            self.ds.close()
            self.ds = None
            self.results.clear()
            self._redraw()
            self._log("Shared memory released (close + unlink).")

    def _on_close(self) -> None:
        self.stop_event.set()
        try:
            if self.ds is not None:
                self.ds.close()
        finally:
            self.destroy()

    # ================================================================== plotting
    def _style(self, ax) -> None:
        ax.set_facecolor("#1e1e1e")
        ax.tick_params(colors="white", labelsize=8)
        for sp in ax.spines.values():
            sp.set_color("#666")
        ax.grid(alpha=0.25)

    def _redraw(self) -> None:
        for ax in self.axes:
            ax.clear()
            self._style(ax)
        a1, a2, a3 = self.axes
        rows = bench.compute_metrics(self.results)
        cores = [r["cores"] for r in rows]
        if rows:
            a1.plot(cores, [r["time"] for r in rows], "o-", color="#4cc9f0", label="Measured Tp")
            if 1 in self.results:
                a1.plot(cores, [self.results[1] / c for c in cores], "--", color="#aaaaaa", label="Ideal T1/p")
                a2.plot(cores, [r["speedup"] for r in rows], "o-", color="#80ed99", label="Speedup S")
                a2.plot(cores, cores, "--", color="#aaaaaa", label="Ideal S = p")
                a3.plot(cores, [r["efficiency"] * 100 for r in rows], "o-", color="#ffb703", label="Efficiency E")
                a3.axhline(100, ls="--", color="#aaaaaa", label="Ideal 100%")
            for ax in self.axes:
                ax.set_xticks(cores)
        for ax, title, yl in zip(self.axes, ("Execution time", "Speedup  S = T1 / Tp", "Efficiency  E = S / p"),
                                 ("seconds", "S", "%")):
            ax.set_title(title, color="white", fontsize=10)
            ax.set_xlabel("CPU cores", color="white", fontsize=9)
            ax.set_ylabel(yl, color="white", fontsize=9)
            if ax.get_legend_handles_labels()[0]:
                ax.legend(fontsize=7, facecolor="#2b2b2b", labelcolor="white", edgecolor="#666")
        self.fig.tight_layout()
        self.canvas.draw_idle()

        if rows:
            lines = [f"{'Cores':>5} | {'Tp (s)':>8} | {'Speedup':>8} | {'Efficiency':>10}"]
            for r in rows:
                s = f"{r['speedup']:.2f}x" if r["speedup"] is not None else "-"
                e = f"{r['efficiency'] * 100:.0f}%" if r["efficiency"] is not None else "-"
                lines.append(f"{r['cores']:>5} | {r['time']:>8.3f} | {s:>8} | {e:>10}")
            self.table_lbl.configure(text="\n".join(lines))
        else:
            self.table_lbl.configure(text="No results yet - allocate a dataset, then run.")


def eng_core_values(ncpu: int) -> list[int]:
    """Dropdown entries: the assignment's 1/2/4/8/16 plus this machine's own core count."""
    return sorted(set(bench.STANDARD_CORES + [ncpu]))
