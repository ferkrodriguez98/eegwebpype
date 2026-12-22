"""Workspace management: scan source files, list sessions."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from pype.config import (
    SESSIONS_DIR,
    SOURCES_DIR,
    WORKSPACE_FILE,
    ensure_dirs,
    load_external_roots,
)
from pype.schemas.session import SessionRef, Workspace
from pype.services.mne_engine import (
    RECORDING_SUFFIXES,
    identify_recording,
    missing_companions,
)


def session_id(subject: str, session: str) -> str:
    return f"{subject}_{session}"


def has_clean_export(sid: str) -> bool:
    """True if a clean-epo.fif export exists on disk for this session.

    Computed fresh from disk so the badge reflects reality even when a
    session's cached status in workspace.json is stale.
    """
    return (SESSIONS_DIR / sid / "exports" / f"{sid}_clean-epo.fif").exists()


def load_workspace() -> Workspace:
    ensure_dirs()
    if not WORKSPACE_FILE.exists():
        return Workspace(data_root=str(SOURCES_DIR), sessions=[])
    raw = json.loads(WORKSPACE_FILE.read_text())
    ws = Workspace.model_validate(raw)
    for s in ws.sessions:
        s.has_export = has_clean_export(s.id)
    return ws


def save_workspace(ws: Workspace) -> None:
    ensure_dirs()
    WORKSPACE_FILE.write_text(ws.model_dump_json(indent=2))


def scan_sources(extra_root: Path | None = None) -> Workspace:
    """Scan SOURCES_DIR + configured external roots for recordings.

    Registers a SessionRef for each file `identify_recording` recognizes.
    BrainVision headers whose data file is missing are listed in `skipped`.
    External roots are read-only — files there are referenced in place,
    never copied or modified.
    Preserves status of existing entries.
    """
    ensure_dirs()
    existing = {s.id: s for s in load_workspace().sessions}

    discovered: dict[str, SessionRef] = {}
    skipped: list[str] = []
    roots: list[Path] = [SOURCES_DIR, *load_external_roots()]
    if extra_root:
        roots.append(extra_root)

    for root in roots:
        if not root.exists():
            continue
        for fp in sorted(root.rglob("*")):
            if not fp.is_file():
                continue
            if fp.suffix.lower() not in RECORDING_SUFFIXES:
                continue
            rec = identify_recording(fp)
            if rec is None:
                continue
            sid = session_id(rec.subject, rec.session)
            missing = missing_companions(fp)
            if missing:
                skipped.append(f"{sid}: missing {', '.join(missing)}")
                continue
            prev = existing.get(sid)
            discovered[sid] = SessionRef(
                id=sid,
                subject=rec.subject,
                session=rec.session,  # type: ignore[arg-type]
                status=prev.status if prev else "raw",
                last_opened=prev.last_opened if prev else None,
                source_file=str(fp),
                cohort=rec.cohort,
            )

    sessions = sorted(discovered.values(), key=lambda s: s.id)
    ws = Workspace(data_root=str(SOURCES_DIR), sessions=sessions, skipped=skipped)
    save_workspace(ws)
    return ws


def session_dir(sid: str) -> Path:
    p = SESSIONS_DIR / sid
    p.mkdir(parents=True, exist_ok=True)
    return p


def state_file(sid: str) -> Path:
    return session_dir(sid) / "state.json"


def now_iso() -> datetime:
    return datetime.now(tz=UTC)
