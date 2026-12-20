"""Re-export of the RAW test doubles (tests/raw/fakes.py) for the protocol tests."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "raw"))
from fakes import FakeEcu, FakeRawAdapter   # noqa: E402,F401
