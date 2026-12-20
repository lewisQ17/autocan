"""PyInstaller entry point of AutoCAN.app / AutoCAN.exe."""
import multiprocessing
import sys

from autocan.desktop.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
