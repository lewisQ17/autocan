"""v3.1 fixer: the restore path of an agent works. list_coding_backups hands out ids that the restore tool accepts (the stored id starts
with the VIN, which the tool layer masks and the input schema rejects)."""
from autocan.agent.tools import opaque_backup_id

from .fakes import VIN, Spy

REAL = f"{VIN}__1700000000000_740_2023_abc123"


def _with_backups(session, items):
    async def backups():
        return items
    session.coding = Spy(session.calls, "coding.", backups=backups)


async def test_listed_backup_ids_are_opaque_and_restore_accepts_them(svc, token, session):
    svc.set_level(4)
    _with_backups(session, [{"id": REAL, "vin": VIN, "did": 0x2023, "reason": "voor schrijven", "created": 1.0}])
    listed = await svc.call(token, "list_coding_backups", {})
    assert listed["status"] == "uitgevoerd"
    shown = listed["data"]["backups"][0]["id"]
    assert shown == opaque_backup_id(REAL) and VIN not in shown and "*" not in shown
    assert VIN not in listed["content"] and VIN[3:9] not in listed["content"].replace(shown, "")
    res = await svc.call(token, "restore_coding_backup", {"id": shown, "confirm": True})
    assert res["status"] == "uitgevoerd", res["data"]
    (_, args, _kw), = [c for c in session.calls if c[0] == "coding_restore"]
    assert args[0] == REAL                                              # mapped back to the stored id on the server side


async def test_an_unknown_opaque_id_is_refused_not_passed_on(svc, token, session):
    svc.set_level(4)
    _with_backups(session, [{"id": REAL, "did": 0x2023}])
    res = await svc.call(token, "restore_coding_backup", {"id": "bk_" + "0" * 20, "confirm": True})
    assert res["status"] == "geweigerd" and not [c for c in session.calls if c[0] == "coding_restore"]


async def test_the_backup_ids_in_apply_and_read_results_are_the_same_opaque_ids(svc, token, session):
    svc.set_level(4)

    async def read(ecu, did):
        return {"ecu": ecu, "did": did, "backup": REAL}
    session.coding = Spy(session.calls, "coding.", read=read)
    res = await svc.call(token, "coding_read", {"ecu": "740", "did": "2023"})
    assert res["data"]["backup"] == opaque_backup_id(REAL)
