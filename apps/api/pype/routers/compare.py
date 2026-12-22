"""Compare endpoint: D1 vs D2 of the same subject.

Built for the test-retest question: surface, side by side, everything that
tells you whether the two sessions of a subject are comparable — the
preprocessing they got, the channels judged bad, the spectrum, and band
power. Connectivity (PLI/AECc/ICC) is the real test-retest metric and will
be added here once it exists; for now this is quality-control + spectrum.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from pype.schemas.session import SessionState
from pype.services.mne_engine import alpha_peak_snr_db, compute_psd
from pype.services.sessions import get_or_create_state, get_raw_for
from pype.services.workspace import load_workspace

# Canonical bands for the TFG (alpha/beta/gamma per the plan; theta added as
# it's cheap and EEG-Pype reports it).
BANDS: dict[str, tuple[float, float]] = {
    "theta": (4.0, 8.0),
    "alpha": (8.0, 12.0),
    "beta": (13.0, 30.0),
    "gamma": (30.0, 45.0),
}


def _marked_bads(state: SessionState | None) -> list[str]:
    """Channels that were MARKED bad (kept across interpolation, since the
    decision is what we want to compare — not whether they're still flagged
    in the current raw). Mirrors the fix made in the bad-channels panel."""
    if state is None:
        return []
    bads: set[str] = set()
    for ev in state.events:
        if ev.op == "mark_bad":
            for c in ev.params.channels:
                bads.add(c)
        elif ev.op == "unmark_bad":
            for c in ev.params.channels:
                bads.discard(c)
    return sorted(bads)


def _excluded_ica(state: SessionState | None) -> list[int]:
    if state is None:
        return []
    out: set[int] = set()
    for ev in state.events:
        if ev.op == "exclude_ica":
            for c in ev.params.components:
                out.add(c)
    return sorted(out)


def _has(state: SessionState | None, op: str) -> bool:
    return state is not None and any(ev.op == op for ev in state.events)


class SessionSummary(BaseModel):
    present: bool
    n_channels: int | None = None
    sfreq: float | None = None
    duration_s: float | None = None
    n_events: int | None = None
    n_bads: int = 0
    bads: list[str] = []
    n_ica_excluded: int = 0
    ica_excluded: list[int] = []
    # pipeline-step flags so the UI can flag a session that skipped a step
    dropped_external: bool = False
    resampled: bool = False
    filtered: bool = False
    ica_applied: bool = False
    interpolated: bool = False
    referenced: bool = False
    epoched: bool = False
    # epochs retained vs rejected (from epoch + reject_epochs events)
    n_epochs_rejected: int = 0


class BandPower(BaseModel):
    band: str
    d1_db: float | None = None
    d2_db: float | None = None


class SnrCompare(BaseModel):
    """Alpha-peak signal-to-noise ratio per session, in dB.

    Defined the resting-state way: how far the alpha peak (8-12 Hz) rises
    above the aperiodic 1/f background interpolated from the neighbouring
    bands (theta 4-8 Hz and low-beta 13-20 Hz). High = a clean, well-defined
    alpha rhythm; low = the spectrum is dominated by broadband noise. It's
    the honest quality read for eyes-closed/rest EEG, not a generic SNR.
    """

    d1_db: float | None = None
    d2_db: float | None = None
    delta_db: float | None = None


class CompareResponse(BaseModel):
    subject: str
    d1: SessionState | None
    d2: SessionState | None
    diff_only_d1: list[str]
    diff_only_d2: list[str]
    diff_in_both: list[str]
    summary_d1: SessionSummary
    summary_d2: SessionSummary
    band_power: list[BandPower]
    # Alpha-peak SNR (dB) per session — how cleanly the alpha rhythm rises
    # above the 1/f background. A per-session quality read, side by side.
    snr: SnrCompare
    # Pearson r between the mean log-PSD curves of D1 and D2 (a cheap proxy
    # for spectral stability, before real connectivity ICC exists). None if
    # the sessions can't be compared (missing, different freq grids).
    psd_correlation: float | None
    # warnings about D1/D2 not being comparable (different sfreq, channel
    # count, very different bad/epoch counts, skipped steps).
    warnings: list[str]


router = APIRouter(prefix="/api/compare", tags=["compare"])


def _summary(state: SessionState | None) -> SessionSummary:
    if state is None:
        return SessionSummary(present=False)
    m = state.metadata
    return SessionSummary(
        present=True,
        n_channels=m.n_channels_current,
        sfreq=m.sfreq_current,
        duration_s=m.duration_seconds,
        n_events=len(state.events),
        n_bads=len(_marked_bads(state)),
        bads=_marked_bads(state),
        n_ica_excluded=len(_excluded_ica(state)),
        ica_excluded=_excluded_ica(state),
        dropped_external=_has(state, "drop_channels"),
        resampled=_has(state, "resample"),
        filtered=_has(state, "filter"),
        ica_applied=_has(state, "apply_ica"),
        interpolated=_has(state, "interpolate_bads"),
        referenced=_has(state, "set_reference"),
        epoched=_has(state, "epoch"),
        n_epochs_rejected=_n_epochs_rejected(state),
    )


def _n_epochs_rejected(state: SessionState | None) -> int:
    if state is None:
        return 0
    total = 0
    for ev in state.events:
        if ev.op == "reject_epochs":
            total += len(ev.params.indices)
    return total


def _band_power_db(sid: str) -> dict[str, float] | None:
    """Mean power (dB) per canonical band over EEG channels. Best-effort —
    returns None if the session can't be replayed."""
    try:
        raw = get_raw_for(sid)
        psd, freqs, _names = compute_psd(raw, fmin=1.0, fmax=45.0, picks="eeg")
    except (KeyError, ValueError, RuntimeError):
        return None
    psd_arr = np.asarray(psd, dtype=np.float64)
    freqs_arr = np.asarray(freqs, dtype=np.float64)
    out: dict[str, float] = {}
    for band, (lo, hi) in BANDS.items():
        mask = (freqs_arr >= lo) & (freqs_arr < hi)
        if not mask.any():
            continue
        # mean power across the band and channels, in dB
        val = float(np.mean(psd_arr[:, mask]))
        out[band] = 10.0 * np.log10(val + 1e-30)
    return out


def _alpha_snr_db(sid: str) -> float | None:
    """Alpha-peak SNR (dB) for one session. Best-effort wrapper around
    `alpha_peak_snr_db` that swallows replay errors → None."""
    try:
        return alpha_peak_snr_db(get_raw_for(sid))
    except (KeyError, ValueError, RuntimeError):
        return None


def _psd_correlation(d1_id: str | None, d2_id: str | None) -> float | None:
    """Pearson r between the mean log-PSD curves of the two sessions. A quick
    scalar for spectral stability. None if either is missing or their
    frequency grids differ (different sampling rate)."""
    if d1_id is None or d2_id is None:
        return None
    try:
        raw1 = get_raw_for(d1_id)
        raw2 = get_raw_for(d2_id)
        psd1, f1, _ = compute_psd(raw1, fmin=1.0, fmax=45.0, picks="eeg")
        psd2, f2, _ = compute_psd(raw2, fmin=1.0, fmax=45.0, picks="eeg")
    except (KeyError, ValueError, RuntimeError):
        return None
    a = np.asarray(psd1, dtype=np.float64)
    b = np.asarray(psd2, dtype=np.float64)
    if a.shape[1] != b.shape[1] or len(f1) != len(f2):
        return None  # different frequency grids → not comparable
    # Mean log-PSD curve across channels for each session, then correlate.
    ca = 10.0 * np.log10(a.mean(axis=0) + 1e-30)
    cb = 10.0 * np.log10(b.mean(axis=0) + 1e-30)
    if ca.std() == 0 or cb.std() == 0:
        return None
    r = float(np.corrcoef(ca, cb)[0, 1])
    return r


def _build_warnings(s1: SessionSummary, s2: SessionSummary) -> list[str]:
    w: list[str] = []
    if not s1.present or not s2.present:
        return w
    if s1.sfreq != s2.sfreq:
        w.append(f"Different sampling rate: D1 {s1.sfreq} Hz vs D2 {s2.sfreq} Hz")
    if s1.n_channels != s2.n_channels:
        w.append(f"Different channel count: D1 {s1.n_channels} vs D2 {s2.n_channels}")
    for label, a, b in (("dropped external (EXG)", s1.dropped_external, s2.dropped_external),
                        ("resampled", s1.resampled, s2.resampled),
                        ("ICA applied", s1.ica_applied, s2.ica_applied),
                        ("interpolated", s1.interpolated, s2.interpolated),
                        ("epoched", s1.epoched, s2.epoched)):
        if a != b:
            only = "D1" if a else "D2"
            w.append(f"Only {only} has step: {label}")
    if abs(s1.n_bads - s2.n_bads) >= 8:
        w.append(f"Bad-channel count differs a lot: D1 {s1.n_bads} vs D2 {s2.n_bads}")
    return w


@router.get("/{subject}", response_model=CompareResponse)
def get_compare(subject: str) -> CompareResponse:
    ws = load_workspace()
    refs = [s for s in ws.sessions if s.subject == subject]
    if not refs:
        raise HTTPException(status_code=404, detail=f"unknown subject: {subject}")

    d1: SessionState | None = None
    d2: SessionState | None = None
    d1_id: str | None = None
    d2_id: str | None = None
    for r in refs:
        try:
            state = get_or_create_state(r.id)
        except KeyError:
            continue
        if r.session == "D1":
            d1, d1_id = state, r.id
        elif r.session == "D2":
            d2, d2_id = state, r.id

    bads_d1 = set(_marked_bads(d1))
    bads_d2 = set(_marked_bads(d2))

    s1 = _summary(d1)
    s2 = _summary(d2)

    bp1 = _band_power_db(d1_id) if d1_id else None
    bp2 = _band_power_db(d2_id) if d2_id else None
    band_power = [
        BandPower(
            band=band,
            d1_db=(bp1 or {}).get(band),
            d2_db=(bp2 or {}).get(band),
        )
        for band in BANDS
    ]

    snr_d1 = _alpha_snr_db(d1_id) if d1_id else None
    snr_d2 = _alpha_snr_db(d2_id) if d2_id else None
    snr = SnrCompare(
        d1_db=snr_d1,
        d2_db=snr_d2,
        delta_db=(abs(snr_d1 - snr_d2) if snr_d1 is not None and snr_d2 is not None else None),
    )

    return CompareResponse(
        subject=subject,
        d1=d1,
        d2=d2,
        diff_only_d1=sorted(bads_d1 - bads_d2),
        diff_only_d2=sorted(bads_d2 - bads_d1),
        diff_in_both=sorted(bads_d1 & bads_d2),
        summary_d1=s1,
        summary_d2=s2,
        band_power=band_power,
        snr=snr,
        psd_correlation=_psd_correlation(d1_id, d2_id),
        warnings=_build_warnings(s1, s2),
    )
