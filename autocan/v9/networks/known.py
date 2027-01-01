"""Module addresses found before, per car: on DoIP every maker picks its own, so what was found once is asked first next time."""
from __future__ import annotations

import logging

from ...extras.common import JsonStore
from ...session import paths

log = logging.getLogger("autocan.v9.networks")

FILE = "doip_modules.json"
MAX_CARS = 200


def _store() -> JsonStore:
    store = JsonStore(paths.home() / FILE, dict)
    if not isinstance(store.data, dict):
        store.data = {}
    return store


def recall(vin: str | None) -> list[int]:
    got = _store().data.get(vin) if vin else None
    return [a for a in got if type(a) is int and 0 < a <= 0xFFFF] if isinstance(got, list) else []


def forget(vins: set[str]) -> None:
    store = _store()
    if vins & set(store.data):
        store.data = {k: v for k, v in store.data.items() if k not in vins}
        store.save()


def remember(vin: str | None, addresses: list[int]) -> None:
    """Adds to what was known: a module that sleeps today is asked again tomorrow."""
    if not vin or not addresses:
        return
    store = _store()
    both = sorted({*recall(vin), *addresses})
    store.data.pop(vin, None)
    store.data[vin] = both
    for old in list(store.data)[:-MAX_CARS]:
        del store.data[old]
    try:
        store.save()
    except Exception:  # noqa: BLE001 - a full disk must not fail the scan
        log.warning("moduleadressen niet bewaard", exc_info=True)
