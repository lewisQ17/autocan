"""PyInstaller entry point of the Linux packages: the same program as `autocan` (server plus your own browser)."""
import multiprocessing
import sys

from autocan.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
