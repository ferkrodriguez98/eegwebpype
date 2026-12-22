"""Session state CRUD with append-only event log + replay caching."""

# pyright: reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false

from __future__ import annotations

import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

from mne.io import BaseRaw  # pyright: ignore[reportMissingTypeStubs]

from pype.schemas.events import (
    Event,
    EventInput,
    LoadEvent,
    LoadEventParams,
)
from pype.schemas.session import SessionState
from pype.services.event_log import (
    append_event as _append,
)
from pype.services.event_log import (
    is_heavy,
    new_event_id,
    now,
    replay_log,
)
from pype.services.event_log import (
    pop_last_event as _pop,
)
from pype.services.mne_engine import load_raw, metadata_from_raw
from pype.services.snapshots import (
    invalidate_after,
    save_snapshot,
    snapshots_dir,
)
from pype.services.workspace import load_workspace, session_dir, state_file


def get_or_create_state(sid: str) -> SessionState:
    sf = state_file(sid)
    if sf.exists():
        return SessionState.model_validate_json(sf.read_text())

    ws = load_workspace()
    ref = next((s for s in ws.sessions if s.id == sid), None)
    if ref is None:
        raise KeyError(f"session not found in workspace: {sid}")

    raw = load_raw(ref.source_file)
    meta = metadata_from_raw(raw)

    # A fresh session starts RAW — only the load event. Montage, dropping
    # non-EEG channels, and resampling are explicit steps the user applies
    # from the setup panel (so reset truly returns to the crude recording
    # and nothing is silently pre-applied).
    initial_events: list[Event] = [
        LoadEvent(
            id=new_event_id(),
            ts=now(),
            params=LoadEventParams(source_file=ref.source_file),
        ),
    ]

    state = SessionState(
        id=sid,
        subject=ref.subject,
        session=ref.session,
        source_file=ref.source_file,
        created_at=datetime.now(tz=UTC),
        updated_at=datetime.now(tz=UTC),
        events=initial_events,
        metadata=meta,
    )
    save_state(state)
    return state


def save_state(state: SessionState) -> None:
    sf = state_file(state.id)
    sf.parent.mkdir(parents=True, exist_ok=True)
    # Atomic write: a plain write_text is NOT atomic, so two near-simultaneous
    # saves (the UI fires several event POSTs back-to-back) could interleave
    # and leave two JSON documents concatenated in one file — corrupting it so
    # the session fails to load (500). Write to a temp file in the same dir,
    # then os.replace() it into place, which is atomic on POSIX.
    tmp = sf.with_suffix(f".json.tmp.{os.getpid()}")
    tmp.write_text(state.model_dump_json(indent=2))
    os.replace(tmp, sf)


def append_event_and_save(sid: str, payload: EventInput) -> SessionState:
    state = get_or_create_state(sid)
    state = _append(state, payload)
    save_state(state)

    # Take a snapshot if this was a heavy op. Replay to get the up-to-date raw.
    if is_heavy(payload.op):
        sd = session_dir(sid)
        raw = replay_log(state, snapshots_dir=snapshots_dir(sd))
        last_id = state.events[-1].id
        save_snapshot(state, raw, last_id, sd)
        _refresh_current_metadata(state, raw)
        save_state(state)
    elif payload.op in ("drop_channels", "resample"):
        # Not heavy (no snapshot), but these change the channel count /
        # sampling rate, so the cached "current" metadata would otherwise go
        # stale (showing the raw 137ch / 2048Hz forever). Replay just to
        # refresh those numbers.
        sd = session_dir(sid)
        raw = replay_log(state, snapshots_dir=snapshots_dir(sd))
        _refresh_current_metadata(state, raw)
        save_state(state)
    return state


def _refresh_current_metadata(state: SessionState, raw: BaseRaw) -> None:
    """Sync the cached `*_current` metadata fields with the replayed raw, so
    the UI shows the actual channel count and sampling rate (not the values
    from the original file). `channel_names` must track drops too, otherwise
    the setup panel keeps offering already-dropped non-EEG channels."""
    info: object = raw.info
    state.metadata.n_channels_current = len(raw.ch_names)  # type: ignore[arg-type]
    state.metadata.sfreq_current = float(info["sfreq"])  # type: ignore[index]
    state.metadata.channel_names = list(raw.ch_names)


def pop_last_event_and_save(sid: str) -> tuple[SessionState, Event | None]:
    state = get_or_create_state(sid)
    state, popped = _pop(state)
    if popped is not None:
        invalidate_after(state, popped.id, session_dir(sid))
    save_state(state)
    return state, popped


def get_raw_for(sid: str) -> BaseRaw:
    state = get_or_create_state(sid)
    sd = session_dir(sid)
    return replay_log(state, snapshots_dir=snapshots_dir(sd))


def get_raw_at_event(sid: str, after_event_id: str) -> BaseRaw:
    """Replay only up to and including `after_event_id`. Used to view the
    recording at the point the detector ran (post-filter, pre-interpolation)
    so the topomap matches the persisted detection instead of the final,
    already-cleaned state. Falls back to the full replay if the id is not
    found in the log."""
    import copy

    state = get_or_create_state(sid)
    ids = [e.id for e in state.events]
    if after_event_id not in ids:
        return get_raw_for(sid)
    idx = ids.index(after_event_id)
    truncated = copy.deepcopy(state)
    truncated.events = state.events[: idx + 1]
    sd = session_dir(sid)
    return replay_log(truncated, snapshots_dir=snapshots_dir(sd))


def reset_session(sid: str) -> SessionState:
    """Wipe the session's event log and any cached snapshots, then
    re-create it from scratch. The on-disk recording is never touched.
    Returns the freshly created state (load only — raw)."""
    sd = session_dir(sid)
    sf = state_file(sid)
    if sf.exists():
        sf.unlink()
    snap_dir = sd / "snapshots"
    if snap_dir.exists():
        for f in snap_dir.iterdir():
            if f.is_file():
                f.unlink()
    # The fitted ICA + its labels describe the recording at the state they
    # were fitted on. After wiping the log they'd be stale, so drop them too.
    from pype.services.ica import clear_ica_artifacts

    clear_ica_artifacts(sd)
    # Clean exports too: a reset undoes everything, so the previously exported
    # clean epochs no longer correspond to this session. Removing them also
    # clears the "clean export" badge on the home screen (computed from disk).
    exports = sd / "exports"
    if exports.exists():
        shutil.rmtree(exports, ignore_errors=True)
    return get_or_create_state(sid)


def state_path(sid: str) -> Path:
    return state_file(sid)
