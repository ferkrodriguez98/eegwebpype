"""Functional connectivity for resting-state EEG.

The test-retest question needs connectivity matrices that are comparable
across sessions. Every metric here returns an N x N matrix over the same
fixed EEG montage (channels are interpolated, never dropped, so the order is
identical across sessions — see export.py), per canonical band.

Metrics, following the TFG plan + EEG-Pype:
  - wPLI  (weighted Phase Lag Index)  — phase coupling, volume-conduction safe
  - AECc  (orthogonalised Amplitude Envelope Correlation) — amplitude coupling
  - JPE   (Joint Permutation Entropy) — ordinal-pattern coupling
  - MST   (Minimum Spanning Tree) network metrics, derived from a matrix

wPLI comes from mne-connectivity; AECc, JPE and MST are implemented here on
top of band-filtered analytic signals. All matrices are symmetric with a zero
diagonal so they can be compared edge-by-edge across sessions.
"""

# pyright: reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportArgumentType=false, reportMissingTypeStubs=false

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from mne import Epochs, read_epochs
from mne.filter import filter_data
from numpy.typing import NDArray
from scipy.signal import hilbert
from scipy.sparse.csgraph import minimum_spanning_tree, shortest_path

from pype.config import SESSIONS_DIR

# theta/alpha/beta/gamma — the four canonical bands (gamma capped at 45 Hz,
# the broadband filter's upper edge).
BANDS: dict[str, tuple[float, float]] = {
    "theta": (4.0, 8.0),
    "alpha": (8.0, 12.0),
    "beta": (13.0, 30.0),
    "gamma": (30.0, 45.0),
}

# Metrics whose matrix is a connectivity strength (higher = stronger edge).
CONNECTIVITY_METRICS = ("wpli", "aecc", "jpe")


# AECc and JPE work on the band-limited signal / its amplitude envelope, which
# carries no information above the band edge. So after band-pass filtering we
# can safely decimate to ~3x the upper edge before the O(n_ch^2) inner loops —
# at 128 channels this is the dominant cost and decimation cuts it ~4x with no
# loss of validity. wPLI is left on the full-rate epochs (multitaper handles
# its own spectral estimation).
_AECC_TARGET_SFREQ = 128.0


def _band_data(
    epochs: Epochs, lo: float, hi: float, *, target_sfreq: float | None = None
) -> NDArray[np.float64]:
    """(n_epochs, n_channels, n_times) band-filtered EEG data, float64.
    When `target_sfreq` is given and below the data rate, decimate to roughly
    that rate after filtering (integer factor; envelope/ordinal metrics only)."""
    data = np.asarray(epochs.get_data(picks="eeg", copy=True), dtype=np.float64)
    sfreq = float(epochs.info["sfreq"])
    n_ep, n_ch, n_t = data.shape
    flat = data.reshape(n_ep * n_ch, n_t)
    filtered = filter_data(flat, sfreq, lo, hi, verbose="ERROR")
    out = filtered.reshape(n_ep, n_ch, n_t)
    if target_sfreq is not None and target_sfreq < sfreq:
        factor = int(sfreq // target_sfreq)
        if factor > 1:
            out = out[:, :, ::factor]
    return out


def _wpli(epochs: Epochs, lo: float, hi: float) -> NDArray[np.float64]:
    """Weighted Phase Lag Index, band-averaged, as a symmetric N x N matrix."""
    from mne_connectivity import spectral_connectivity_epochs

    con = spectral_connectivity_epochs(
        epochs,
        method="wpli",
        mode="multitaper",
        fmin=lo,
        fmax=hi,
        faverage=True,
        verbose="ERROR",
    )
    n = len(epochs.ch_names)
    mat = np.asarray(con.get_data(output="dense"), dtype=np.float64).reshape(n, n)
    # mne fills the lower triangle; mirror it into a symmetric matrix.
    mat = mat + mat.T
    np.fill_diagonal(mat, 0.0)
    return np.abs(mat)


def _aecc(epochs: Epochs, lo: float, hi: float) -> NDArray[np.float64]:
    """Orthogonalised Amplitude Envelope Correlation (Hipp 2012 / Colclough
    2015). For each ordered pair (i, j) regress out the part of signal j that
    shares i's phase, take the envelope of the residual, correlate with i's
    envelope; symmetrise by averaging the two directions. Correlations are
    Fisher-z averaged over epochs."""
    band = _band_data(epochs, lo, hi, target_sfreq=_AECC_TARGET_SFREQ)
    analytic: NDArray[np.complex128] = np.asarray(hilbert(band, axis=-1))  # (n_ep, n_ch, n_t)
    n_ep, n_ch, n_t = analytic.shape
    acc = np.zeros((n_ch, n_ch), dtype=np.float64)
    for e in range(n_ep):
        a = analytic[e]  # (n_ch, n_t)
        env_z = _zscore_rows(np.log(np.abs(a) + 1e-30))  # (n_ch, n_t)
        unit = a / (np.abs(a) + 1e-30)  # (n_ch, n_t)
        r = np.empty((n_ch, n_ch), dtype=np.float64)
        # Loop over the reference channel i (keeps memory to one n_ch x n_t
        # tensor instead of n_ch^2 x n_t — much faster than full vectorisation
        # at 128 channels). Orthogonalise every j against i, z-score, correlate.
        for i in range(n_ch):
            ortho = np.imag(a * np.conj(unit[i]))  # (n_ch, n_t)
            ortho_env_z = _zscore_rows(np.log(np.abs(ortho) + 1e-30))
            r[i] = ortho_env_z @ env_z[i] / n_t
        acc += _fisher_z(0.5 * (r + r.T))
    mat = np.tanh(acc / max(n_ep, 1))  # inverse Fisher-z of the mean
    np.fill_diagonal(mat, 0.0)
    return np.abs(mat)


def _jpe(
    epochs: Epochs, lo: float, hi: float, order: int = 3, delay: int = 1
) -> NDArray[np.float64]:
    """Joint Permutation Entropy coupling. Encode each channel's band signal as
    a sequence of ordinal patterns (Bandt-Pompe), then for each pair measure
    how much the joint pattern entropy falls below the sum of marginals —
    normalised mutual information of the ordinal dynamics, in [0, 1]."""
    band = _band_data(epochs, lo, hi)
    n_ep, n_ch, _ = band.shape
    n_patterns = _factorial(order)
    acc = np.zeros((n_ch, n_ch), dtype=np.float64)
    for e in range(n_ep):
        codes = np.stack(
            [_ordinal_codes(band[e, c], order, delay) for c in range(n_ch)]
        )  # (n_ch, n_win), values in [0, n_patterns)
        # Marginal pattern distributions per channel → marginal entropies.
        marg = np.stack([np.bincount(codes[c], minlength=n_patterns) for c in range(n_ch)]).astype(
            np.float64
        )  # (n_ch, n_patterns)
        h = _entropy_rows(marg)  # (n_ch,)
        # Joint entropy per pair. Loop over reference channel i; for each i,
        # build the joint code (i, j) for all j at once as a single integer
        # i*P + j-pattern, and histogram every j-row with one bincount per j.
        # This keeps memory to O(n_ch * P^2) instead of materialising the full
        # (n_ch, n_ch, P, P) tensor, which is what made the einsum slow.
        h_joint = np.zeros((n_ch, n_ch), dtype=np.float64)
        for i in range(n_ch):
            joint_codes = codes[i] * n_patterns + codes  # (n_ch, n_win)
            for j in range(i + 1, n_ch):
                counts = np.bincount(joint_codes[j], minlength=n_patterns * n_patterns)
                h_joint[i, j] = h_joint[j, i] = _entropy_counts(counts)
        mi = h[:, None] + h[None, :] - h_joint
        denom = np.minimum(h[:, None], h[None, :])
        with np.errstate(divide="ignore", invalid="ignore"):
            mat = np.where(denom > 1e-12, mi / denom, 0.0)
        np.fill_diagonal(mat, 0.0)
        np.clip(mat, 0.0, 1.0, out=mat)
        acc += mat
    out = acc / max(n_ep, 1)
    np.fill_diagonal(out, 0.0)
    return out


def mst_metrics(mat: NDArray[np.float64]) -> dict[str, float]:
    """Minimum Spanning Tree of a connectivity matrix and its network metrics.
    Edge distance = 1 - normalised strength, so stronger connections are
    shorter and survive into the tree. Metrics (Stam 2014): leaf fraction,
    diameter, mean eccentricity, max degree, tree hierarchy."""
    n = mat.shape[0]
    if n < 2:
        return {}
    w = mat.copy()
    np.fill_diagonal(w, 0.0)
    mx = w.max()
    if mx <= 0:
        return {}
    dist = 1.0 - w / mx
    np.fill_diagonal(dist, 0.0)
    mst = minimum_spanning_tree(dist).toarray()
    adj = (mst + mst.T) > 0
    degree = adj.sum(axis=0)
    n_edges = int(adj.sum() // 2)
    leaf_fraction = float(np.mean(degree == 1))
    max_degree = int(degree.max())
    # diameter / eccentricity over the tree (unweighted hop distance)
    hop = shortest_path(adj.astype(float), method="D", directed=False)
    hop[~np.isfinite(hop)] = 0.0
    ecc = hop.max(axis=0)
    diameter = float(ecc.max())
    mean_ecc = float(ecc.mean())
    # tree hierarchy: Th = L / (2 * m * d_max), L = #leaves, m = #nodes
    leaves = int(np.sum(degree == 1))
    th = leaves / (2.0 * n * max_degree) if max_degree > 0 else 0.0
    return {
        "leaf_fraction": leaf_fraction,
        "diameter": diameter,
        "mean_eccentricity": mean_ecc,
        "max_degree": float(max_degree),
        "tree_hierarchy": float(th),
        "n_edges": float(n_edges),
    }


def connectivity_matrix(epochs: Epochs, metric: str, band: str) -> NDArray[np.float64]:
    """Dispatch to the requested metric for a single band. Returns a symmetric
    N x N matrix with zero diagonal."""
    lo, hi = BANDS[band]
    if metric == "wpli":
        return _wpli(epochs, lo, hi)
    if metric == "aecc":
        return _aecc(epochs, lo, hi)
    if metric == "jpe":
        return _jpe(epochs, lo, hi)
    raise ValueError(f"unknown connectivity metric: {metric}")


# ---- helpers ---------------------------------------------------------------


def _zscore_rows(x: NDArray[np.float64]) -> NDArray[np.float64]:
    mu = x.mean(axis=-1, keepdims=True)
    sd = x.std(axis=-1, keepdims=True)
    return (x - mu) / (sd + 1e-30)


def _fisher_z(r: NDArray[np.float64]) -> NDArray[np.float64]:
    r = np.clip(r, -0.999999, 0.999999)
    return np.arctanh(r)


def _factorial(n: int) -> int:
    out = 1
    for k in range(2, n + 1):
        out *= k
    return out


def _ordinal_codes(x: NDArray[np.float64], order: int, delay: int) -> NDArray[np.int64]:
    """Bandt-Pompe ordinal pattern code for each embedding window."""
    n = len(x) - (order - 1) * delay
    if n <= 0:
        return np.zeros(0, dtype=np.int64)
    idx = np.arange(order) * delay
    windows = x[np.arange(n)[:, None] + idx[None, :]]  # (n, order)
    perms = np.argsort(windows, axis=1, kind="stable")  # ranking per window
    # map each permutation to a unique dense index in [0, order!) via Lehmer
    return _lehmer(perms, order)


def _lehmer(perms: NDArray[np.int64], order: int) -> NDArray[np.int64]:
    """Map each permutation row to a unique index in [0, order!)."""
    n = perms.shape[0]
    codes = np.zeros(n, dtype=np.int64)
    fact = [_factorial(order - 1 - k) for k in range(order)]
    for k in range(order):
        smaller = np.sum(perms[:, k + 1 :] < perms[:, k, None], axis=1)
        codes += smaller * fact[k]
    return codes


def _entropy_counts(counts: NDArray[np.int64]) -> float:
    total = counts.sum()
    if total == 0:
        return 0.0
    p = counts[counts > 0] / total
    return float(-np.sum(p * np.log(p)))


def _entropy_rows(counts: NDArray[np.float64]) -> NDArray[np.float64]:
    """Shannon entropy of each row of a (n, n_patterns) count/probability
    matrix. Rows are normalised to sum 1; zero-probability terms drop out."""
    total = counts.sum(axis=-1, keepdims=True)
    p = np.where(total > 0, counts / np.where(total == 0, 1, total), 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        terms = np.where(p > 0, -p * np.log(p), 0.0)
    return terms.sum(axis=-1)


# ---- per-session compute + disk cache --------------------------------------
#
# A full subject sweep (4 metrics x 4 bands over ~50 epochs x 128 channels) is
# minutes of work, so it is computed once per session and cached to disk —
# same idea as the ICLabel cache. The cache stores, per metric x band, the
# upper-triangle of the N x N matrix (the matrix is symmetric, so half the
# floats) plus its MST network metrics. Keyed/invalidated by the export's
# mtime so re-exporting a session forces a recompute.


def _export_path(sid: str) -> Path:
    return SESSIONS_DIR / sid / "exports" / f"{sid}_clean-epo.fif"


def _cache_path(sid: str) -> Path:
    return SESSIONS_DIR / sid / "connectivity.json"


def _triu(mat: NDArray[np.float64]) -> list[float]:
    iu = np.triu_indices(mat.shape[0], 1)
    return [float(x) for x in mat[iu]]


def compute_session_connectivity(sid: str) -> dict[str, Any]:
    """Compute every metric x band for one session from its clean epochs.
    Returns a JSON-able dict: {n_channels, ch_names, metrics: {metric: {band:
    {edges: [...upper triangle...], mst: {...}}}}}. Heavy — callers should go
    through `get_session_connectivity` to hit the cache."""
    epochs = read_epochs(_export_path(sid), preload=True, verbose="ERROR")
    ch_names = [str(c) for c in epochs.copy().pick("eeg").ch_names]
    n = len(ch_names)
    metrics: dict[str, Any] = {}
    for metric in CONNECTIVITY_METRICS:
        per_band: dict[str, Any] = {}
        for band in BANDS:
            mat = connectivity_matrix(epochs, metric, band)
            per_band[band] = {"edges": _triu(mat), "mst": mst_metrics(mat)}
        metrics[metric] = per_band
    return {"n_channels": n, "ch_names": ch_names, "metrics": metrics}


def is_session_cached(sid: str) -> bool:
    """True if a fresh connectivity cache exists for this session (present and
    not older than its export). Cheap — no compute, no file parse."""
    export = _export_path(sid)
    cache = _cache_path(sid)
    return export.exists() and cache.exists() and cache.stat().st_mtime >= export.stat().st_mtime


def read_cached_connectivity(sid: str) -> dict[str, Any] | None:
    """Return the cached connectivity for a session, or None if there is no
    fresh cache. Never computes — used by the cohort endpoint, which only
    aggregates sessions that were precomputed."""
    if not is_session_cached(sid):
        return None
    try:
        return json.loads(_cache_path(sid).read_text())
    except (ValueError, OSError):
        return None


def get_session_connectivity(sid: str, *, recompute: bool = False) -> dict[str, Any] | None:
    """Cached per-session connectivity. None if the session has no clean
    export. Recomputes when the cache is missing, stale (export newer than
    cache), or `recompute` is set.

    The cache is written atomically (temp file + rename) so a crash or power
    loss mid-write can never leave a corrupt JSON — the previous cache stays
    intact and the session is simply recomputed next time. This is what makes
    a long cohort sweep safely resumable: each finished session is durably
    persisted the instant it completes."""
    export = _export_path(sid)
    if not export.exists():
        return None
    if not recompute and is_session_cached(sid):
        cached = read_cached_connectivity(sid)
        if cached is not None:
            return cached
    result = compute_session_connectivity(sid)
    cache = _cache_path(sid)
    tmp = cache.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(result))
    tmp.replace(cache)  # atomic on POSIX
    return result
