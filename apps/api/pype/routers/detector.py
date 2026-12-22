"""Bad-channel detector + topomap endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query

from pype.schemas.session import BadDetectionResult, ChannelDetectionRecord
from pype.services.bad_detector import (
    DetectBadResult,
    TopomapResponse,
    detect_bad_channels,
    topomap_for_metric,
)
from pype.services.sessions import (
    get_or_create_state,
    get_raw_at_event,
    get_raw_for,
    save_state,
)

router = APIRouter(prefix="/api/sessions", tags=["detector"])


@router.post("/{sid}/detect-bad-channels", response_model=DetectBadResult)
def post_detect_bad(
    sid: str,
    mad_k: Annotated[float, Query(gt=0, le=20)] = 4.0,
    pot_z_extreme: Annotated[float, Query(gt=0, le=200)] = 8.0,
    neighbor_corr_thr: Annotated[float, Query(ge=0, le=1)] = 0.4,
) -> DetectBadResult:
    try:
        raw = get_raw_for(sid)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    result = detect_bad_channels(
        raw,
        mad_k=mad_k,
        pot_z_extreme=pot_z_extreme,
        neighbor_corr_thr=neighbor_corr_thr,
    )
    # Persist the result ONLY if the session is still at the detection
    # point — i.e. no interpolation/ICA/epoching has happened yet. Running
    # auto-detect on an already-cleaned session computes different (and
    # meaningless) numbers over interpolated data; we must NOT let that
    # overwrite the historical detection captured right after filtering.
    # (This is exactly what happened when the button was clicked on a
    # finished session and the count dropped — guard against it.)
    _CLEANING_OPS = {"interpolate_bads", "apply_ica", "set_reference", "epoch", "reject_epochs"}
    try:
        state = get_or_create_state(sid)
        already_cleaned = any(ev.op in _CLEANING_OPS for ev in state.events)
        if already_cleaned:
            # Session is past the detection stage — return the fresh result
            # for display but leave the persisted historical detection intact.
            return result
        last_event_id = state.events[-1].id if state.events else None
        state.bad_detection = BadDetectionResult(
            detections=[
                ChannelDetectionRecord(
                    channel=d.channel,
                    reasons=list(d.reasons),
                    pot_z=d.pot_z,
                    shape_dev_db=d.shape_dev_db,
                    neighbor_corr=d.neighbor_corr,
                )
                for d in result.detections
            ],
            threshold_pot_z=result.threshold_pot_z,
            threshold_shape_db=result.threshold_shape_db,
            threshold_neighbor_corr=result.threshold_neighbor_corr,
            ran_after_event=last_event_id,
            created_at=datetime.now(tz=UTC),
        )
        save_state(state)
    except (KeyError, OSError):
        # Persisting is best-effort; the fresh result is still returned.
        pass
    return result


@router.get("/{sid}/topomap", response_model=TopomapResponse)
def get_topomap(
    sid: str,
    metric: Annotated[
        Literal["shape_dev", "power_50hz", "power_alpha", "power_gamma"],
        Query(),
    ] = "shape_dev",
) -> TopomapResponse:
    try:
        # If the detector was run and persisted, compute the topomap at the
        # SAME point in the pipeline (post-filter, pre-interpolation) so the
        # heatmap matches the detected/marked channels. Otherwise (live
        # work, no detection yet) use the current state.
        state = get_or_create_state(sid)
        bd = state.bad_detection
        if bd is not None and bd.ran_after_event is not None:
            raw = get_raw_at_event(sid, bd.ran_after_event)
        else:
            raw = get_raw_for(sid)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return topomap_for_metric(raw, metric)
