"""AutoCAN simulator: a virtual Alfa Romeo Giulia (simulation only) plus ELM327 and GVRET emulators.

    from autocan.sim import VirtualCar
    car = VirtualCar(seed=1, extended=False, buses=3)
    car = VirtualCar(car="golf")        # other simulated cars: golf, corolla, focus, ev, oude, x29 (registry.py, cars.py)

    from autocan.sim import CAR_REGISTRY      # [{name, label, make, model, fuel, vin, ...}], the Giulia first

Run the emulators: python -m autocan.sim --elm-tcp 35000 --gvret-tcp 2323 [--extended]

v3 test helpers: obdb_alfa (OBDb Alfa-Romeo answers), variety (extra broadcast + truth_table()), elm_clones (cheap
ELM327 clone behaviours), feed (ground-truth change feed, car.changes). `--v3`, `--elm-clone`, `--truth` on the command line.
"""
from .car import VirtualCar
from .registry import CAR_REGISTRY, PROFILES, names as car_names

__all__ = ["VirtualCar", "SimBus", "ElmEmulator", "GvretEmulator", "CAR_REGISTRY", "PROFILES", "car_names"]


def __getattr__(name: str):
    # lazy: importing autocan.sim must stay cheap for the simulator adapter
    if name == "SimBus":
        from .bus import SimBus
        return SimBus
    if name == "ElmEmulator":
        from .elm_emulator import ElmEmulator
        return ElmEmulator
    if name == "GvretEmulator":
        from .gvret_emulator import GvretEmulator
        return GvretEmulator
    raise AttributeError(name)
