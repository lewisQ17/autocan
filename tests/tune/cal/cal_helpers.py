"""Shared builders for the CAL tests: a synthetic definition and stock image written by the test itself."""
from __future__ import annotations

import hashlib

from autocan.tune.model import Axis, CalDef, CalImage, DataType, EcuIdent, TableDef
from autocan.tune.tables import encode_table

SIZE = 4096
RPM4 = Axis(name="Engine speed", unit="rpm", values=[1000.0, 2000.0, 3000.0, 4000.0], count=4)
RPM8 = Axis(name="Engine speed", unit="rpm", values=[1000.0, 1500.0, 2000.0, 2500.0, 3000.0, 4000.0, 5000.0, 6000.0],
            count=8)
PEDAL4 = Axis(name="Pedal position", unit="%", values=[0.0, 30.0, 60.0, 100.0], count=4)
LOAD4 = Axis(name="Relative load", unit="%", values=[20.0, 40.0, 60.0, 80.0], count=4)
GEAR4 = Axis(name="Gear", unit="", values=[1.0, 2.0, 3.0, 4.0], count=4)


def tables() -> list[TableDef]:
    return [
        TableDef("Torque limit", 0x000, 1, 8, DataType.U16, scale="X*0.1", unit="Nm", role="torque_limit", x_axis=RPM8),
        TableDef("Torque request", 0x040, 4, 4, DataType.U16, scale="X*0.1", unit="Nm", role="torque_request",
                 x_axis=RPM4, y_axis=PEDAL4),
        TableDef("Boost target", 0x080, 4, 4, DataType.U16, scale="X*0.1", unit="kPa", role="boost_target",
                 x_axis=RPM4, y_axis=LOAD4),
        TableDef("Lambda WOT target", 0x0C0, 1, 4, DataType.U16, scale="X*0.001", unit="lambda", role="lambda_wot",
                 x_axis=RPM4),
        TableDef("Ignition base", 0x100, 2, 2, DataType.S16, scale="X*0.5", unit="deg", role="ignition_base"),
        TableDef("Lambda sensor monitor enable", 0x140, 1, 1, DataType.U8, role=None),
        TableDef("EGR duty base", 0x150, 1, 2, DataType.U8, role=None),
        TableDef("Mystery table", 0x160, 1, 2, DataType.U16, role=None),
        TableDef("Rev limiter", 0x170, 1, 1, DataType.U16, unit="rpm", role="rev_limit"),
        TableDef("Torque cap scalar", 0x180, 1, 1, DataType.U16, scale="X*0.1", unit="Nm", role="torque_limit"),
        TableDef("Torque limit per gear", 0x190, 1, 4, DataType.U16, scale="X*0.1", unit="Nm", role="torque_limit",
                 x_axis=GEAR4),
        TableDef("Torque limit pct", 0x1A0, 1, 4, DataType.U16, scale="X*0.1", unit="%", role="torque_limit", x_axis=RPM4),
        TableDef("Throttle response", 0x1B0, 1, 4, DataType.U16, scale="X*0.1", unit="%", role="throttle_response",
                 x_axis=RPM4, phys_max=100.0),
        TableDef("Zero table", 0x1C0, 1, 2, DataType.U16, scale="X", unit="Nm", role="torque_limit", x_axis=Axis(
            name="Engine speed", unit="rpm", values=[3000.0, 4000.0], count=2)),
    ]


STOCK_VALUES = {
    "Torque limit": [[300.0, 320.0, 350.0, 380.0, 400.0, 400.0, 390.0, 360.0]],
    "Torque request": [[0.0, 0.0, 0.0, 0.0], [100.0, 120.0, 130.0, 130.0], [200.0, 250.0, 260.0, 260.0],
                       [300.0, 380.0, 400.0, 400.0]],
    "Boost target": [[100.0, 110.0, 120.0, 120.0], [110.0, 130.0, 140.0, 140.0], [130.0, 160.0, 180.0, 180.0],
                     [150.0, 190.0, 220.0, 220.0]],
    "Lambda WOT target": [[0.9, 0.88, 0.85, 0.82]],
    "Ignition base": [[10.0, 12.0], [-2.0, 4.0]],
    "Lambda sensor monitor enable": [[1.0]],
    "EGR duty base": [[10.0, 20.0]],
    "Mystery table": [[5.0, 6.0]],
    "Rev limiter": [[6500.0]],
    "Torque cap scalar": [[400.0]],
    "Torque limit per gear": [[350.0, 400.0, 400.0, 400.0]],
    "Torque limit pct": [[80.0, 90.0, 100.0, 100.0]],
    "Throttle response": [[20.0, 40.0, 60.0, 98.0]],
    "Zero table": [[0.0, 0.0]],
}


def caldef(tbls: list[TableDef] | None = None) -> CalDef:
    return CalDef(id="0" * 64, name="test", fmt="json", tables=tbls if tbls is not None else tables(), image_size=SIZE)


def stock_bytes() -> bytes:
    buf = bytearray(b"\xAA" * SIZE)
    for t in tables():
        encode_table(buf, t, STOCK_VALUES[t.name])
    return bytes(buf)


def image(data: bytes | None = None, stock: bool = True, ecu_key: str | None = "sim:hw:sw:1") -> CalImage:
    data = data if data is not None else stock_bytes()
    return CalImage(id=hashlib.sha256(data).hexdigest(), size=len(data), source="import", stock=stock, ecu_key=ecu_key,
                    data=data)


def ecu(serial: str = "SER1", software: str = "SW1") -> EcuIdent:
    return EcuIdent(address=0x7E0, hardware="HW1", software=software, serial=serial, family="sim")


def tdef(name: str, description: str = "", category: str = "overig", role: str | None = None,
         source_id: str = "") -> TableDef:
    return TableDef(name=name, address=0, description=description, category=category, role=role, source_id=source_id)
