#!/bin/sh
# Replay of the recordings against the Rust extension. Needs a venv with the extension built (cd native && maturin develop --release).
set -e
cd "$(dirname "$0")/../.."
exec "${PYTHON:-.venv/bin/python}" -m pytest -q tests/native
