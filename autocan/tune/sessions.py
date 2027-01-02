"""Tune sessions ("werkboek", docs/V4.md v4.1): one tuning effort as a timeline that a human and an external agent both write.

A session has a goal, the computer it is about (ecu key) and steps. Step kinds:
    note      free text (mens or agent)
    log       a datalog was recorded or imported (ref = log id)
    health    a health/compare result was read (ref = log id; short summary in text)
    proposal  an edit proposal was made (ref = proposal id)
    applied   a human applied/flashed an image (ref = image id)  -- HUMAN ONLY
    verdict   a conclusion for this step: "goed" | "let_op" | "stop" | "onbekend" with text
Files: <home>/tune/sessions/<id>.json, each with an HMAC under the image store key (like manager.json). A file without a valid
signature is listed as untrusted and cannot be appended to; nothing in it is shown as if AutoCAN wrote it.
Steps are append-only: nobody (human or agent) edits or deletes a step; a correction is a new step.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable

from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound
from .image import ImageError, ImageStore

STEP_KINDS = ("note", "log", "health", "proposal", "applied", "verdict")
HUMAN_ONLY_KINDS = frozenset({"applied"})
VERDICTS = ("goed", "let_op", "stop", "onbekend")
MAX_SESSIONS = 200
MAX_STEPS = 1000
MAX_TEXT = 2000
SESSION_ID_RE = re.compile(r"^ts_[0-9a-f]{12}$")
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}$")
PURPOSE = "tune-session"
KIND_NL = {"note": "Notitie", "log": "Log", "health": "Gezondheid", "proposal": "Voorstel", "applied": "Toegepast (mens)",
           "verdict": "Oordeel"}


class SessionStore:
    def __init__(self, home: Path, images: ImageStore, clock: Callable[[], float] = time.time):
        self.dir = Path(home) / "tune" / "sessions"
        self._images = images
        self._clock = clock

    # ---- files ----
    def _path(self, sid: str) -> Path:
        if not isinstance(sid, str) or not SESSION_ID_RE.match(sid):
            raise BadRequest(_t("Ongeldige werkboek-id."))
        return self.dir / f"{sid}.json"

    def _read(self, sid: str) -> tuple[dict, bool]:
        p = self._path(sid)
        try:
            raw = safe_loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFound(_t("Dit werkboek bestaat niet.")) from None
        except (OSError, ValueError):
            raise BadRequest(_t("Dit werkboek is niet leesbaar.")) from None
        if not isinstance(raw, dict):
            raise BadRequest(_t("Dit werkboek is niet leesbaar."))
        body = {k: v for k, v in raw.items() if k != "mac"}
        return body, self._images.check_sig(PURPOSE, body, raw.get("mac"))

    def _write(self, s: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            mac = self._images.sign(PURPOSE, s)
        except ImageError as e:
            raise BadRequest(str(e)) from None
        write_text_durable(self._path(s["id"]), json.dumps({**s, "mac": mac}, ensure_ascii=False, indent=1))

    # ---- api ----
    def create(self, body: dict, *, author: str) -> dict:
        goal = str(body.get("goal") or "").strip()[:500]
        if not goal:
            raise BadRequest(_t("Geef het werkboek een doel (bv. 'meer koppel tussen 3000 en 4500 tpm, zelfde gezondheid')."))
        if self.dir.exists() and len(list(self.dir.glob("ts_*.json"))) >= MAX_SESSIONS:
            raise BadRequest(_t("Er zijn al {MAX_SESSIONS} werkboeken.", MAX_SESSIONS=MAX_SESSIONS))
        title = str(body.get("title") or goal).strip()[:120]
        ecu_key = body.get("ecu_key")
        if ecu_key is not None and (not isinstance(ecu_key, str) or len(ecu_key) > 200):
            raise BadRequest(_t("Ongeldige ECU-sleutel."))
        now = self._clock()
        s = {"id": "ts_" + secrets.token_hex(6), "title": title, "goal": goal, "ecu_key": ecu_key,
             "created": now, "updated": now, "author": str(author)[:80], "steps": [], "status": "open"}
        self._write(s)
        return self._json(s, True)

    def list(self) -> list[dict]:
        out = []
        if not self.dir.exists():
            return out
        for p in self.dir.glob("ts_*.json"):
            try:
                s, signed = self._read(p.stem)
            except (BadRequest, NotFound):
                continue
            out.append({"id": s.get("id"), "title": s.get("title"), "goal": s.get("goal"), "ecu_key": s.get("ecu_key"),
                        "created": s.get("created"), "updated": s.get("updated"), "steps": len(s.get("steps") or []),
                        "status": s.get("status"), "trusted": signed})
        out.sort(key=lambda x: x.get("updated") or 0, reverse=True)
        return out

    def get(self, sid: str) -> dict:
        s, signed = self._read(sid)
        return self._json(s, signed)

    @staticmethod
    def _json(s: dict, signed: bool) -> dict:
        out = dict(s)
        out["trusted"] = signed
        if not signed:
            out["warning"] = ("Dit werkboek heeft geen geldige handtekening: het is buiten AutoCAN gewijzigd. Vertrouw de "
                              "inhoud niet en voeg er niets aan toe; begin een nieuw werkboek.")
        return out

    def check_writable(self, sid: str) -> None:
        """Raise (BadRequest/NotFound) when add_step would refuse: unsigned or full. Call before storing anything."""
        s, signed = self._read(sid)
        if not signed:
            raise BadRequest(_t("Dit werkboek heeft geen geldige handtekening; er kan niets aan toegevoegd worden."))
        if len(s.get("steps", [])) >= MAX_STEPS:
            raise BadRequest(_t("Dit werkboek heeft al {MAX_STEPS} stappen; begin een nieuw.", MAX_STEPS=MAX_STEPS))

    def add_step(self, sid: str, body: dict, *, author: str, human: bool) -> dict:
        s, signed = self._read(sid)
        if not signed:
            raise BadRequest(_t("Dit werkboek heeft geen geldige handtekening; er kan niets aan toegevoegd worden."))
        kind = body.get("kind")
        if kind not in STEP_KINDS:
            raise BadRequest(_t("Onbekende stap. Kies uit: {v}.", v=', '.join(STEP_KINDS)))
        if kind in HUMAN_ONLY_KINDS and human is not True:
            raise BadRequest(_t("Een stap 'applied' (beeld toegepast of geschreven) zet alleen een mens, in de app zelf."))
        steps = s.setdefault("steps", [])
        if len(steps) >= MAX_STEPS:
            raise BadRequest(_t("Dit werkboek heeft al {MAX_STEPS} stappen; begin een nieuw.", MAX_STEPS=MAX_STEPS))
        text = str(body.get("text") or "").strip()[:MAX_TEXT]
        ref = body.get("ref")
        if ref is not None and (not isinstance(ref, str) or not _REF_RE.match(ref)):
            raise BadRequest(_t("Ongeldige verwijzing (ref): gebruik een log-, voorstel- of beeld-id."))
        if kind in ("log", "health", "proposal", "applied") and not ref:
            raise BadRequest(_t("Een stap '{kind}' heeft een verwijzing (ref) nodig.", kind=kind))
        verdict = body.get("verdict")
        if kind == "verdict":
            if verdict not in VERDICTS:
                raise BadRequest(_t("Oordeel moet een van deze zijn: {v}.", v=', '.join(VERDICTS)))
            if not text:
                raise BadRequest(_t("Zeg bij een oordeel waarop het steunt (gemeten in welke log)."))
        elif verdict is not None:
            raise BadRequest(_t("Een oordeel hoort in een stap 'verdict'."))
        if kind == "note" and not text:
            raise BadRequest(_t("Een notitie mag niet leeg zijn."))
        step: dict[str, Any] = {"n": len(steps) + 1, "at": self._clock(), "kind": kind, "author": str(author)[:80],
                                "text": text, "ref": ref}
        if verdict is not None:
            step["verdict"] = verdict
        steps.append(step)
        s["updated"] = step["at"]
        if body.get("close") is True and human is True:
            s["status"] = "gesloten"
        self._write(s)
        return step

    def markdown(self, sid: str) -> str:
        s, signed = self._read(sid)
        w: list[str] = []
        w.append(f"# Werkboek: {s.get('title') or s.get('id')}\n")
        if not signed:
            w.append("> **Let op:** dit werkboek heeft geen geldige handtekening; het is buiten AutoCAN gewijzigd.\n")
        w.append(f"- Doel: {s.get('goal')}")
        w.append(f"- Motorcomputer: {s.get('ecu_key') or 'onbekend'}")
        w.append(f"- Begonnen: {_ts(s.get('created'))} door {s.get('author')}")
        w.append(f"- Status: {s.get('status')}")
        w.append("- Niet getest op een echte auto, tenzij een stap hieronder een meting op de auto vermeldt.\n")
        w.append("## Stappen\n")
        for st in s.get("steps") or []:
            head = f"### {st.get('n')}. {KIND_NL.get(st.get('kind'), st.get('kind'))} ({_ts(st.get('at'))}, {st.get('author')})"
            w.append(head)
            if st.get("verdict"):
                w.append(f"**Oordeel: {st['verdict']}**")
            if st.get("ref"):
                w.append(f"Verwijzing: `{st['ref']}`")
            if st.get("text"):
                w.append("")
                w.append(str(st["text"]))
            w.append("")
        return "\n".join(w) + "\n"


def _ts(t: Any) -> str:
    if not isinstance(t, (int, float)):
        return "onbekend"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
