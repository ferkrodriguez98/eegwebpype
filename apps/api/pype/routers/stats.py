"""Cohort-level test-retest statistics.

Where /compare answers "is this one subject's D1 like their D2?", this answers
the TFG's central question across the whole cohort: are the EEG quality and
connectivity measures stable between sessions? The first metric here is the
alpha-peak SNR — paired across subjects who have both sessions.

The pairing of tests is deliberate:
  - paired t-test  → is there a systematic BIAS between sessions (does D2
    differ from D1 on average)? We WANT this non-significant: SNR is a quality
    read, not an experimental effect, so a clean recording protocol should
    show no session-to-session drift.
  - ICC(2,1)       → is the measure CONSISTENT (does a subject's D1 SNR predict
    their own D2 SNR)? This is the actual test-retest reliability metric; the
    TFG threshold is >= 0.7. A non-significant t-test alone does NOT prove
    stability (absence of evidence != evidence of absence) — the ICC does.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel
from scipy import stats

from pype.routers.compare import alpha_snr_db
from pype.services.connectivity import (
    BANDS,
    CONNECTIVITY_METRICS,
    get_session_connectivity,
    is_session_cached,
    read_cached_connectivity,
)
from pype.services.mne_engine import DEFAULT_COHORT
from pype.services.workspace import has_clean_export, load_workspace, session_id

router = APIRouter(prefix="/api/stats", tags=["stats"])


class SubjectPair(BaseModel):
    subject: str
    d1_db: float
    d2_db: float
    diff_db: float  # d2 - d1


class SnrRetest(BaseModel):
    metric: str = "alpha_peak_snr_db"
    n: int  # subjects included: both sessions preprocessed (clean .fif) + SNR ok
    # subjects that have both D1+D2 raw but are NOT yet fully preprocessed
    # (missing a clean-epo.fif export in one or both sessions) — excluded so
    # raw, un-cleaned recordings don't contaminate the test.
    n_excluded_unprocessed: int = 0
    excluded_subjects: list[str] = []
    pairs: list[SubjectPair]
    # descriptives (dB)
    mean_d1: float | None = None
    mean_d2: float | None = None
    mean_diff: float | None = None  # d2 - d1
    sd_diff: float | None = None
    # paired t-test (d2 vs d1)
    t: float | None = None
    p_value: float | None = None
    dof: int | None = None
    cohens_d: float | None = None  # paired (mean_diff / sd_diff)
    significant: bool | None = None  # p < 0.05
    # test-retest reliability
    icc: float | None = None  # ICC(2,1), two-way random, absolute agreement
    # plain-language read of the result
    interpretation: str


def _icc_2_1(d1: np.ndarray, d2: np.ndarray) -> float | None:
    """ICC(2,1): two-way random effects, single rater, absolute agreement
    (Shrout & Fleiss 1979). Targets are subjects, the two "raters" are the
    sessions. Absolute-agreement (not consistency) because a systematic
    session bias should count against retest reliability."""
    n = len(d1)
    if n < 2:
        return None
    m = np.column_stack([d1, d2]).astype(np.float64)  # n x k, k=2
    k = m.shape[1]
    grand = m.mean()
    row_means = m.mean(axis=1)
    col_means = m.mean(axis=0)
    # Mean squares
    ss_rows = k * np.sum((row_means - grand) ** 2)
    ms_rows = ss_rows / (n - 1)
    ss_cols = n * np.sum((col_means - grand) ** 2)
    ms_cols = ss_cols / (k - 1)
    ss_total = np.sum((m - grand) ** 2)
    ss_err = ss_total - ss_rows - ss_cols
    ms_err = ss_err / ((n - 1) * (k - 1))
    denom = ms_rows + (k - 1) * ms_err + (k / n) * (ms_cols - ms_err)
    if denom == 0:
        return None
    return float((ms_rows - ms_err) / denom)


def _icc_2_1_columns(d1: np.ndarray, d2: np.ndarray) -> np.ndarray:
    """ICC(2,1) computed independently for every column (edge) of two
    (n_subjects, n_edges) arrays. Vectorised version of `_icc_2_1` so the
    ~8000 edges of a connectivity matrix are done in one pass. Columns with a
    zero denominator (no between-subject variance) return NaN."""
    n = d1.shape[0]
    k = 2
    m = np.stack([d1, d2], axis=1).astype(np.float64)  # (n, 2, n_edges)
    grand = m.mean(axis=(0, 1))  # (n_edges,)
    row_means = m.mean(axis=1)  # (n, n_edges)
    col_means = m.mean(axis=0)  # (2, n_edges)
    ss_rows = k * np.sum((row_means - grand) ** 2, axis=0)
    ms_rows = ss_rows / (n - 1)
    ss_cols = n * np.sum((col_means - grand) ** 2, axis=0)
    ms_cols = ss_cols / (k - 1)
    ss_total = np.sum((m - grand) ** 2, axis=(0, 1))
    ss_err = ss_total - ss_rows - ss_cols
    ms_err = ss_err / ((n - 1) * (k - 1))
    denom = ms_rows + (k - 1) * ms_err + (k / n) * (ms_cols - ms_err)
    with np.errstate(divide="ignore", invalid="ignore"):
        icc = (ms_rows - ms_err) / denom
    icc[denom == 0] = np.nan
    return icc


def _interpret(res: dict[str, Any]) -> str:
    n = res["n"]
    if n < 3:
        return f"Only {n} paired subject(s) with a computable SNR — too few for a meaningful test."
    sig = res["significant"]
    icc = res["icc"]
    parts: list[str] = []
    if sig:
        parts.append(
            f"Significant session bias (p={res['p_value']:.3f}): SNR shifts by "
            f"{res['mean_diff']:+.2f} dB on average from D1 to D2 — investigate a "
            "systematic recording/preprocessing difference between sessions."
        )
    else:
        parts.append(
            f"No significant session bias (p={res['p_value']:.3f}): SNR does not drift "
            "systematically between sessions, as expected for a stable protocol."
        )
    if icc is not None:
        if icc >= 0.7:
            parts.append(f"ICC={icc:.2f} (>=0.7): SNR is reliable test-retest.")
        else:
            parts.append(
                f"ICC={icc:.2f} (<0.7): SNR consistency is below the reliability threshold — "
                "subjects don't keep their relative SNR ranking across sessions."
            )
    return " ".join(parts)


class Cohort(BaseModel):
    name: str
    n_paired: int  # subjects with both sessions on disk


def _sessions_by_subject(cohort: str | None) -> dict[str, set[str]]:
    """Sessions per subject for one cohort, or several joined with "+".

    Without a cohort, falls back to the default one (or the first available).
    Cohorts are never pooled implicitly: caps differ between them, so their
    edge vectors have different lengths and meanings."""
    sessions = load_workspace().sessions
    available = {s.cohort for s in sessions}
    if cohort is not None:
        wanted = set(cohort.split("+"))
        unknown = wanted - available
        if unknown:
            raise HTTPException(status_code=404, detail=f"unknown cohort: {sorted(unknown)}")
    elif DEFAULT_COHORT in available:
        wanted = {DEFAULT_COHORT}
    else:
        wanted = set(sorted(available)[:1])
    subjects: dict[str, set[str]] = {}
    for s in sessions:
        if s.cohort in wanted:
            subjects.setdefault(s.subject, set()).add(s.session)
    return subjects


@router.get("/cohorts", response_model=list[Cohort])
def cohorts() -> list[Cohort]:
    names = sorted({s.cohort for s in load_workspace().sessions})
    return [
        Cohort(
            name=name,
            n_paired=sum({"D1", "D2"} <= x for x in _sessions_by_subject(name).values()),
        )
        for name in names
    ]


@router.get("/snr-retest", response_model=SnrRetest)
def snr_retest(cohort: str | None = None) -> SnrRetest:
    subjects = _sessions_by_subject(cohort)

    pairs: list[SubjectPair] = []
    excluded: list[str] = []
    for subject in sorted(subjects):
        if not {"D1", "D2"} <= subjects[subject]:
            continue  # needs both sessions
        d1_id = session_id(subject, "D1")
        d2_id = session_id(subject, "D2")
        # Both sessions must be fully preprocessed (clean-epo.fif on disk).
        # SNR off a raw, un-cleaned recording isn't comparable to a cleaned
        # one, so a half-processed subject would bias the test.
        if not (has_clean_export(d1_id) and has_clean_export(d2_id)):
            excluded.append(subject)
            continue
        snr1 = alpha_snr_db(d1_id)
        snr2 = alpha_snr_db(d2_id)
        if snr1 is None or snr2 is None:
            excluded.append(subject)
            continue
        pairs.append(SubjectPair(subject=subject, d1_db=snr1, d2_db=snr2, diff_db=snr2 - snr1))

    n = len(pairs)
    res: dict[str, Any] = {
        "n": n,
        "significant": None,
        "p_value": None,
        "icc": None,
        "mean_diff": None,
    }
    out = SnrRetest(
        n=n,
        pairs=pairs,
        n_excluded_unprocessed=len(excluded),
        excluded_subjects=excluded,
        interpretation="",
    )
    if n < 2:
        out.interpretation = _interpret(res)
        return out

    d1 = np.array([p.d1_db for p in pairs], dtype=np.float64)
    d2 = np.array([p.d2_db for p in pairs], dtype=np.float64)
    diff = d2 - d1

    out.mean_d1 = float(d1.mean())
    out.mean_d2 = float(d2.mean())
    out.mean_diff = float(diff.mean())
    out.sd_diff = float(diff.std(ddof=1)) if n > 1 else None
    out.icc = _icc_2_1(d1, d2)

    if n >= 3 and out.sd_diff and out.sd_diff > 0:
        ttest_rel: Any = stats.ttest_rel  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        t_stat, p_value = ttest_rel(d2, d1)
        out.t = float(t_stat)
        out.p_value = float(p_value)
        out.dof = n - 1
        out.cohens_d = float(out.mean_diff / out.sd_diff)
        out.significant = out.p_value < 0.05

    res.update(
        n=n,
        significant=out.significant,
        p_value=out.p_value,
        icc=out.icc,
        mean_diff=out.mean_diff,
    )
    out.interpretation = _interpret(res)
    return out


# ---- connectivity test-retest ---------------------------------------------


class ConnCell(BaseModel):
    """Test-retest reliability of one connectivity metric in one band, across
    the cohort: every edge of the N x N matrix is treated as a measurement and
    its D1-vs-D2 ICC computed, then summarised."""

    metric: str
    band: str
    median_icc: float | None = None  # median per-edge ICC(2,1)
    frac_reliable: float | None = None  # fraction of edges with ICC >= 0.7
    matrix_r: float | None = None  # mean within-subject Pearson r of the matrices


class ConnRetest(BaseModel):
    n: int  # subjects with cached connectivity in both sessions
    n_excluded_unprocessed: int = 0
    excluded_subjects: list[str] = []
    # preprocessed in both sessions but connectivity not yet computed — these
    # show up once a precompute pass reaches them (the heavy part is async).
    n_pending: int = 0
    pending_subjects: list[str] = []
    n_edges: int | None = None
    cells: list[ConnCell] = []
    interpretation: str = ""


def _matrix_r(d1: np.ndarray, d2: np.ndarray) -> float | None:
    """Mean within-subject Pearson r between each subject's D1 and D2 edge
    vectors — how well a subject's whole connectivity pattern reproduces."""
    rs: list[float] = []
    for a, b in zip(d1, d2, strict=True):
        if a.std() == 0 or b.std() == 0:
            continue
        rs.append(float(np.corrcoef(a, b)[0, 1]))
    return float(np.mean(rs)) if rs else None


@router.get("/connectivity-retest", response_model=ConnRetest)
def connectivity_retest(cohort: str | None = None) -> ConnRetest:
    subjects = _sessions_by_subject(cohort)

    # Gather edge vectors per metric/band: edges[metric][band] -> list of
    # (d1_vec, d2_vec) per subject. One disk-cached read per session.
    edges: dict[str, dict[str, list[tuple[list[float], list[float]]]]] = {
        m: {b: [] for b in BANDS} for m in CONNECTIVITY_METRICS
    }
    excluded: list[str] = []  # not preprocessed in both sessions
    pending: list[str] = []  # preprocessed but connectivity not yet computed
    n = 0
    n_edges: int | None = None
    for subject in sorted(subjects):
        if not {"D1", "D2"} <= subjects[subject]:
            continue
        d1_id = session_id(subject, "D1")
        d2_id = session_id(subject, "D2")
        if not (has_clean_export(d1_id) and has_clean_export(d2_id)):
            excluded.append(subject)
            continue
        # Read-only: never compute inside the GET. Uncomputed subjects are
        # "pending" until a precompute pass fills their cache.
        c1 = read_cached_connectivity(d1_id)
        c2 = read_cached_connectivity(d2_id)
        if c1 is None or c2 is None:
            pending.append(subject)
            continue
        n += 1
        for m in CONNECTIVITY_METRICS:
            for b in BANDS:
                e1 = c1["metrics"][m][b]["edges"]
                e2 = c2["metrics"][m][b]["edges"]
                edges[m][b].append((e1, e2))
                n_edges = len(e1)

    out = ConnRetest(
        n=n,
        n_excluded_unprocessed=len(excluded),
        excluded_subjects=excluded,
        n_pending=len(pending),
        pending_subjects=pending,
        n_edges=n_edges,
    )
    if n < 2:
        pend = f" {len(pending)} subject(s) still pending compute." if pending else ""
        out.interpretation = (
            f"Only {n} subject(s) with cached connectivity in both sessions — "
            f"too few for test-retest ICC.{pend}"
        )
        return out

    cells: list[ConnCell] = []
    for m in CONNECTIVITY_METRICS:
        for b in BANDS:
            pairs = edges[m][b]
            d1 = np.array([p[0] for p in pairs], dtype=np.float64)  # (n, n_edges)
            d2 = np.array([p[1] for p in pairs], dtype=np.float64)
            icc = _icc_2_1_columns(d1, d2)
            valid = icc[np.isfinite(icc)]
            cells.append(
                ConnCell(
                    metric=m,
                    band=b,
                    median_icc=float(np.median(valid)) if valid.size else None,
                    frac_reliable=float(np.mean(valid >= 0.7)) if valid.size else None,
                    matrix_r=_matrix_r(d1, d2),
                )
            )
    out.cells = cells

    # Headline: which metric/band reproduces best, and overall reliability.
    rated = [c for c in cells if c.median_icc is not None]
    if rated:
        best = max(rated, key=lambda c: c.median_icc or -1.0)
        n_good = sum(1 for c in rated if (c.median_icc or 0) >= 0.7)
        pend = (
            f" {len(pending)} subject(s) still computing — numbers will update as they finish."
            if pending
            else ""
        )
        out.interpretation = (
            f"Most reliable: {best.metric} / {best.band} (median edge "
            f"ICC={best.median_icc:.2f}). {n_good}/{len(rated)} metric-band "
            f"combinations reach the ICC>=0.7 reliability threshold (median edge).{pend}"
        )
    return out


# ---- MST network-metric test-retest ----------------------------------------
#
# Per-edge ICC is the strictest possible view (8000 noisy edges, each on its
# own). The question the TFG actually asks — "is the brain network stable
# between sessions?" — is better answered by the topology of the network as a
# whole. The MST collapses each connectivity matrix to a handful of scalar
# network descriptors (leaf fraction, diameter, eccentricity, max degree, tree
# hierarchy); averaging over the graph cancels much of the per-edge noise, so
# these typically reach far higher test-retest ICC than single edges.

# n_edges is constant (always n_channels - 1), so it carries no test-retest
# signal — exclude it from the reliability table.
MST_FEATURES = (
    "leaf_fraction",
    "diameter",
    "mean_eccentricity",
    "max_degree",
    "tree_hierarchy",
)


class MstCell(BaseModel):
    """Test-retest ICC(2,1) of one MST network feature, for one connectivity
    metric in one band, across the cohort."""

    metric: str
    band: str
    feature: str
    icc: float | None = None
    mean_d1: float | None = None
    mean_d2: float | None = None


class MstRetest(BaseModel):
    n: int
    n_pending: int = 0
    pending_subjects: list[str] = []
    cells: list[MstCell] = []
    interpretation: str = ""


@router.get("/connectivity-mst-retest", response_model=MstRetest)
def connectivity_mst_retest(cohort: str | None = None) -> MstRetest:
    subjects = _sessions_by_subject(cohort)

    # mst[metric][band][feature] -> list of (d1, d2) scalars per subject.
    mst: dict[str, dict[str, dict[str, list[tuple[float, float]]]]] = {
        m: {b: {f: [] for f in MST_FEATURES} for b in BANDS} for m in CONNECTIVITY_METRICS
    }
    pending: list[str] = []
    n = 0
    for subject in sorted(subjects):
        if not {"D1", "D2"} <= subjects[subject]:
            continue
        d1_id, d2_id = session_id(subject, "D1"), session_id(subject, "D2")
        if not (has_clean_export(d1_id) and has_clean_export(d2_id)):
            continue
        c1 = read_cached_connectivity(d1_id)
        c2 = read_cached_connectivity(d2_id)
        if c1 is None or c2 is None:
            pending.append(subject)
            continue
        n += 1
        for m in CONNECTIVITY_METRICS:
            for b in BANDS:
                mst1 = c1["metrics"][m][b]["mst"]
                mst2 = c2["metrics"][m][b]["mst"]
                for f in MST_FEATURES:
                    if f in mst1 and f in mst2:
                        mst[m][b][f].append((float(mst1[f]), float(mst2[f])))

    out = MstRetest(n=n, n_pending=len(pending), pending_subjects=pending)
    if n < 2:
        out.interpretation = f"Only {n} subject(s) with cached connectivity — too few for ICC."
        return out

    cells: list[MstCell] = []
    for m in CONNECTIVITY_METRICS:
        for b in BANDS:
            for f in MST_FEATURES:
                pairs = mst[m][b][f]
                if len(pairs) < 2:
                    continue
                d1 = np.array([p[0] for p in pairs], dtype=np.float64)
                d2 = np.array([p[1] for p in pairs], dtype=np.float64)
                cells.append(
                    MstCell(
                        metric=m,
                        band=b,
                        feature=f,
                        icc=_icc_2_1(d1, d2),
                        mean_d1=float(d1.mean()),
                        mean_d2=float(d2.mean()),
                    )
                )
    out.cells = cells

    rated = [c for c in cells if c.icc is not None]
    if rated:
        best = max(rated, key=lambda c: c.icc or -1.0)
        n_good = sum(1 for c in rated if (c.icc or 0) >= 0.7)
        out.interpretation = (
            f"Most reliable network feature: {best.feature} from {best.metric}/{best.band} "
            f"(ICC={best.icc:.2f}). {n_good}/{len(rated)} feature combinations reach the "
            "ICC>=0.7 reliability threshold."
        )
    return out


# ---- diagnostics: why isn't test-retest higher? ----------------------------
#
# Aggregate ICC hides two things a thesis needs to report: (1) whether a few
# outlier subjects drag the cohort down, and (2) whether reproducibility tracks
# recording quality (SNR). Both run off the cache, so they are instant. The
# diagnostic fixes a reference metric/band (the most reliable edge combination,
# JPE/alpha) and reports each subject's D1-vs-D2 matrix correlation alongside
# their mean alpha-peak SNR.

DIAG_METRIC = "jpe"
DIAG_BAND = "alpha"


class SubjectDiag(BaseModel):
    subject: str
    matrix_r: float  # D1 vs D2 edge-vector Pearson r (JPE/alpha)
    mean_snr_db: float | None = None  # mean of D1/D2 alpha-peak SNR
    outlier: bool = False  # matrix_r below the low-reproducibility cutoff


class ConnDiagnostics(BaseModel):
    metric: str = DIAG_METRIC
    band: str = DIAG_BAND
    n: int
    subjects: list[SubjectDiag] = []
    median_matrix_r: float | None = None
    # Pearson r between per-subject reproducibility and per-subject SNR — a
    # positive value means cleaner recordings reproduce better.
    repro_vs_snr_r: float | None = None
    interpretation: str = ""


@router.get("/connectivity-diagnostics", response_model=ConnDiagnostics)
def connectivity_diagnostics(cohort: str | None = None) -> ConnDiagnostics:
    subjects = _sessions_by_subject(cohort)

    rows: list[SubjectDiag] = []
    for subject in sorted(subjects):
        if not {"D1", "D2"} <= subjects[subject]:
            continue
        d1_id, d2_id = session_id(subject, "D1"), session_id(subject, "D2")
        c1 = read_cached_connectivity(d1_id)
        c2 = read_cached_connectivity(d2_id)
        if c1 is None or c2 is None:
            continue
        e1 = np.asarray(c1["metrics"][DIAG_METRIC][DIAG_BAND]["edges"], dtype=np.float64)
        e2 = np.asarray(c2["metrics"][DIAG_METRIC][DIAG_BAND]["edges"], dtype=np.float64)
        if e1.std() == 0 or e2.std() == 0:
            continue
        r = float(np.corrcoef(e1, e2)[0, 1])
        snrs = [s for s in (alpha_snr_db(d1_id), alpha_snr_db(d2_id)) if s is not None]
        rows.append(
            SubjectDiag(
                subject=subject,
                matrix_r=r,
                mean_snr_db=(float(np.mean(snrs)) if snrs else None),
            )
        )

    out = ConnDiagnostics(n=len(rows))
    if not rows:
        out.interpretation = "No cached subjects to diagnose."
        return out

    rs = np.array([x.matrix_r for x in rows], dtype=np.float64)
    out.median_matrix_r = float(np.median(rs))
    # Outlier = reproducibility more than ~1 robust-SD below the median.
    mad = float(np.median(np.abs(rs - np.median(rs)))) or 1e-9
    cutoff = float(np.median(rs) - 2.0 * 1.4826 * mad)
    for x in rows:
        x.outlier = x.matrix_r < cutoff

    have_snr = [(x.matrix_r, x.mean_snr_db) for x in rows if x.mean_snr_db is not None]
    if len(have_snr) >= 3:
        a = np.array([h[0] for h in have_snr])
        b = np.array([h[1] for h in have_snr])
        if a.std() > 0 and b.std() > 0:
            out.repro_vs_snr_r = float(np.corrcoef(a, b)[0, 1])

    n_out = sum(1 for x in rows if x.outlier)
    snr_msg = ""
    if out.repro_vs_snr_r is not None:
        direction = (
            "higher SNR → better reproducibility" if out.repro_vs_snr_r > 0 else "no clean SNR link"
        )
        snr_msg = f" Reproducibility-vs-SNR r={out.repro_vs_snr_r:.2f} ({direction})."
    out.interpretation = (
        f"Median D1-D2 matrix correlation {out.median_matrix_r:.2f} ({DIAG_METRIC}/{DIAG_BAND}). "
        f"{n_out} outlier subject(s) below the reproducibility cutoff.{snr_msg}"
    )
    out.subjects = sorted(rows, key=lambda x: x.matrix_r)
    return out


# ---- spatial map: which channels are most reliable? ------------------------
#
# Collapse the per-edge ICC back onto channels: a channel's reliability is the
# median ICC of all edges that touch it. Surfaces which scalp regions carry the
# stable signal — useful as a topomap and as a sanity check (frontal/eye-prone
# channels usually reproduce worse).

SPATIAL_METRIC = "jpe"
SPATIAL_BAND = "alpha"


class ChannelReliability(BaseModel):
    channel: str
    median_icc: float | None = None


class SpatialReliability(BaseModel):
    metric: str = SPATIAL_METRIC
    band: str = SPATIAL_BAND
    n: int
    channels: list[ChannelReliability] = []
    interpretation: str = ""


@router.get("/connectivity-spatial", response_model=SpatialReliability)
def connectivity_spatial(cohort: str | None = None) -> SpatialReliability:
    subjects = _sessions_by_subject(cohort)

    d1_rows: list[list[float]] = []
    d2_rows: list[list[float]] = []
    ch_names: list[str] | None = None
    for subject in sorted(subjects):
        if not {"D1", "D2"} <= subjects[subject]:
            continue
        c1 = read_cached_connectivity(session_id(subject, "D1"))
        c2 = read_cached_connectivity(session_id(subject, "D2"))
        if c1 is None or c2 is None:
            continue
        d1_rows.append(c1["metrics"][SPATIAL_METRIC][SPATIAL_BAND]["edges"])
        d2_rows.append(c2["metrics"][SPATIAL_METRIC][SPATIAL_BAND]["edges"])
        ch_names = c1["ch_names"]

    out = SpatialReliability(n=len(d1_rows))
    if len(d1_rows) < 2 or ch_names is None:
        out.interpretation = "Too few cached subjects for a spatial reliability map."
        return out

    d1 = np.array(d1_rows, dtype=np.float64)  # (n, n_edges)
    d2 = np.array(d2_rows, dtype=np.float64)
    icc = _icc_2_1_columns(d1, d2)  # (n_edges,)

    n_ch = len(ch_names)
    iu = np.triu_indices(n_ch, 1)  # same order used to flatten the matrix
    # Per channel: median ICC over the edges incident to it.
    per_ch: list[ChannelReliability] = []
    for ci in range(n_ch):
        mask = (iu[0] == ci) | (iu[1] == ci)
        vals = icc[mask]
        vals = vals[np.isfinite(vals)]
        per_ch.append(
            ChannelReliability(
                channel=ch_names[ci],
                median_icc=(float(np.median(vals)) if vals.size else None),
            )
        )
    out.channels = per_ch

    rated = [c for c in per_ch if c.median_icc is not None]
    if rated:
        best = max(rated, key=lambda c: c.median_icc or -1.0)
        worst = min(rated, key=lambda c: c.median_icc or 2.0)
        out.interpretation = (
            f"Most reliable channel: {best.channel} (ICC={best.median_icc:.2f}); "
            f"least: {worst.channel} (ICC={worst.median_icc:.2f}). "
            f"{SPATIAL_METRIC}/{SPATIAL_BAND}, n={out.n}."
        )
    return out


# ---- background precompute (resumable) -------------------------------------
#
# The cohort sweep is ~1.5h of CPU on a cold cache, far too long for a request.
# So computing is decoupled from reading: POST /connectivity-precompute kicks
# off a background pass that computes every not-yet-cached session and writes
# each result to disk the moment it finishes (atomic write). It is naturally
# resumable — already-cached sessions are skipped, so if the machine sleeps or
# the process restarts mid-sweep, POSTing again continues from where it left
# off. GET /connectivity-progress reports cached vs total without computing.


def _connectivity_session_ids() -> list[str]:
    """All session ids whose subject has BOTH sessions preprocessed — the
    sessions eligible for the test-retest sweep."""
    ws = load_workspace()
    by_subject: dict[str, set[str]] = {}
    for s in ws.sessions:
        by_subject.setdefault(s.subject, set()).add(s.session)
    ids: list[str] = []
    for subject, sess in sorted(by_subject.items()):
        if not {"D1", "D2"} <= sess:
            continue
        d1, d2 = session_id(subject, "D1"), session_id(subject, "D2")
        if has_clean_export(d1) and has_clean_export(d2):
            ids.extend([d1, d2])
    return ids


def _precompute_pass() -> None:
    """Compute connectivity for every eligible session that isn't cached yet.
    Each session is persisted as it finishes, so this is safe to interrupt."""
    for sid in _connectivity_session_ids():
        if is_session_cached(sid):
            continue
        try:
            get_session_connectivity(sid)
        except (KeyError, ValueError, RuntimeError, OSError):
            continue  # skip a bad session, keep going


class PrecomputeStarted(BaseModel):
    started: bool
    total_sessions: int
    already_cached: int
    to_compute: int


@router.post("/connectivity-precompute", response_model=PrecomputeStarted)
def connectivity_precompute(background: BackgroundTasks) -> PrecomputeStarted:
    ids = _connectivity_session_ids()
    cached = [s for s in ids if is_session_cached(s)]
    todo = [s for s in ids if not is_session_cached(s)]
    if todo:
        background.add_task(_precompute_pass)
    return PrecomputeStarted(
        started=bool(todo),
        total_sessions=len(ids),
        already_cached=len(cached),
        to_compute=len(todo),
    )


class ConnProgress(BaseModel):
    total_sessions: int
    cached_sessions: int
    done: bool


@router.get("/connectivity-progress", response_model=ConnProgress)
def connectivity_progress() -> ConnProgress:
    ids = _connectivity_session_ids()
    cached = sum(1 for s in ids if is_session_cached(s))
    return ConnProgress(
        total_sessions=len(ids),
        cached_sessions=cached,
        done=(cached == len(ids) and len(ids) > 0),
    )
