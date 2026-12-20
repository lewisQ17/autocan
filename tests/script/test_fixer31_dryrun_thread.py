"""v3.1 fixer: a dry run without a recording reads the live buffer while the SignalBus thread keeps appending to it
("deque mutated during iteration" gave a random HTTP 500)."""
import threading

from helpers import Rig


def test_dry_run_survives_a_writer_thread():
    r = Rig()
    engine = r.engine
    stop = threading.Event()
    errors = []

    def writer():
        t = 1000.0
        while not stop.is_set():
            t += 0.001
            engine._on_signal(type("S", (), {"t": t, "key": "snelheid", "value": 10.0})())

    th = threading.Thread(target=writer, daemon=True)
    for i in range(3000):                                              # fill the buffer so every dry run iterates a long deque
        engine._on_signal(type("S", (), {"t": 900.0 + i * 0.001, "key": "snelheid", "value": 10.0})())
    th.start()
    try:
        for _ in range(60):
            try:
                rep = engine.dry_run('als snelheid > 50\n  melding "x"\n')
                assert rep["source"] == "recente live-signalen"
            except RuntimeError as e:                                  # pragma: no cover - the bug
                errors.append(str(e))
    finally:
        stop.set()
        th.join(2)
    assert errors == []
