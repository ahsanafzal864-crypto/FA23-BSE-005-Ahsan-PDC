"""
main.py - entry point.

    python main.py

Run the GUI. (Headless benchmark:  python benchmark.py --images 512 --cores 1 2 4 8)
"""
import multiprocessing as mp


def main() -> None:
    from gui import App          # imported here so spawned worker processes never load the GUI
    App().mainloop()


if __name__ == "__main__":
    mp.freeze_support()          # needed for frozen Windows executables
    main()
