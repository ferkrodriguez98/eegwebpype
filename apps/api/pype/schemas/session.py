"""Session schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from pype.schemas.events import Event

Session = Literal["D1", "D2"]
SessionStatus = Literal["raw", "in_progress", "done", "exported", "needs_review"]


class SessionMetadata(BaseModel):
    sfreq_original: float
    sfreq_current: float
    n_channels_original: int
    n_channels_current: int
    duration_seconds: float
    channel_names: list[str]


class Snapshot(BaseModel):
    after_event: str
    fif_path: str
    created_at: datetime


class ChannelDetectionRecord(BaseModel):
    """One channel flagged by the bad-channel detector, with its metrics.
    Mirrors `ChannelDetection` from bad_detector but lives in the session
    state so the 'detected' table can be shown on reopen exactly as it was
    when the detector ran — no recompute over already-cleaned data."""

    channel: str
    reasons: list[str]
    pot_z: float
    shape_dev_db: float
    neighbor_corr: float


class BadDetectionResult(BaseModel):
    """Persisted result of the bad-channel detector, captured at the point
    in the pipeline where it was run (after filter, before interpolation).
    Re-running over the final state would compute different numbers; this is
    the historical view a reviewer should see."""

    detections: list[ChannelDetectionRecord]
    threshold_pot_z: float
    threshold_shape_db: float
    threshold_neighbor_corr: float
    ran_after_event: str | None = None
    created_at: datetime


class SessionState(BaseModel):
    id: str
    subject: str
    session: Session
    source_file: str
    created_at: datetime
    updated_at: datetime
    events: list[Event]
    snapshots: list[Snapshot] = Field(default_factory=lambda: [])
    metadata: SessionMetadata
    # Persisted detector output (if auto-detect has been run). Lets the UI
    # show the original 'detected' table on reopen instead of recomputing.
    bad_detection: BadDetectionResult | None = None


class SessionRef(BaseModel):
    id: str
    subject: str
    session: Session
    status: SessionStatus
    last_opened: datetime | None
    source_file: str
    has_export: bool = False
    # Recordings from different cohorts can use different caps, so cohort-level
    # statistics never pool them implicitly.
    cohort: str = "main"


class Workspace(BaseModel):
    version: Literal[1] = 1
    data_root: str
    sessions: list[SessionRef]
    # Recognized recordings left out of the last scan, with the reason.
    skipped: list[str] = Field(default_factory=lambda: [])
