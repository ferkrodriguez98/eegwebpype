"""BrainVision (.vhdr) recordings: identification, scan, loading, batch, cohorts."""

# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownVariableType=false

from __future__ import annotations

import importlib
from pathlib import Path

import mne  # pyright: ignore[reportMissingTypeStubs]
import numpy as np
import pytest
from fastapi import HTTPException

from pype.services.mne_engine import identify_recording, load_raw
from pype.services.montage_detect import detect_montage

CH_NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4"]


@pytest.fixture
def data_dir(isolated_data_dir: Path) -> Path:
    """Data dir with the modules that copy its paths at import time reloaded."""
    from pype.routers import compare, stats
    from pype.services import batch, sessions, workspace

    for mod in (workspace, sessions, batch, compare, stats):
        importlib.reload(mod)
    return isolated_data_dir


def write_brainvision(folder: Path, stem: str, *, with_data: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    channels = "\n".join(f"Ch{i}={n},,1,\u00b5V" for i, n in enumerate(CH_NAMES, 1))
    vhdr = folder / f"{stem}.vhdr"
    vhdr.write_text(
        "Brain Vision Data Exchange Header File Version 1.0\n\n[Common Infos]\nCodepage=UTF-8\n"
        f"DataFile={stem}.eeg\nMarkerFile={stem}.vmrk\nDataFormat=BINARY\n"
        f"DataOrientation=MULTIPLEXED\nNumberOfChannels={len(CH_NAMES)}\nSamplingInterval=4000\n\n"
        f"[Binary Infos]\nBinaryFormat=IEEE_FLOAT_32\n\n[Channel Infos]\n{channels}\n",
        encoding="utf-8",
    )
    (folder / f"{stem}.vmrk").write_text(
        "Brain Vision Data Exchange Marker File, Version 1.0\n\n[Common Infos]\nCodepage=UTF-8\n"
        f"DataFile={stem}.eeg\n\n[Marker Infos]\nMk1=New Segment,,1,1,0,20230101000000000000\n",
        encoding="utf-8",
    )
    if with_data:
        rng = np.random.default_rng(0)
        samples = rng.standard_normal((1000, len(CH_NAMES))) * 10
        (folder / f"{stem}.eeg").write_bytes(samples.astype("<f4").tobytes())
    return vhdr


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("Rest/AB11_MEV_D1_REST.bdf", ("AB11", "D1", "main")),
        ("SI-Pre-rest/01pre-rest.vhdr", ("SI001", "D1", "SI")),
        ("SI-Post-rest/029post-rest.vhdr", ("SI029", "D2", "SI")),
        ("CT-Pre-rest/016zpre-rest.vhdr", ("CT016", "D1", "CT")),
        ("CT-Post-rest/005z-post-rest.vhdr", ("CT005", "D2", "CT")),
        ("CT-Post-rest/06zpost-rest.vhdr", ("CT006", "D2", "CT")),
        # Folder and filename disagree: refuse to guess.
        ("CT-Pre-rest/002post-rest.vhdr", None),
        # No group folder: the subject number alone is ambiguous.
        ("somewhere/002post-rest.vhdr", None),
    ],
)
def test_identify_recording(path: str, expected: tuple[str, str, str] | None) -> None:
    rec = identify_recording(Path(path))
    assert (rec and (rec.subject, rec.session, rec.cohort)) == expected


def test_scan_registers_complete_and_reports_incomplete(data_dir: Path) -> None:
    from pype.services.workspace import load_workspace, scan_sources

    src = data_dir / "sources"
    write_brainvision(src / "SI-Pre-rest", "002pre-rest")
    write_brainvision(src / "SI-Post-rest", "002post-rest", with_data=False)
    write_brainvision(src / "CT-Pre-rest", "002zpre-rest")

    ws = scan_sources()
    assert [(s.id, s.cohort) for s in ws.sessions] == [("CT002_D1", "CT"), ("SI002_D1", "SI")]
    assert ws.skipped == ["SI002_D2: missing 002post-rest.eeg"]
    assert load_workspace().skipped == ws.skipped


def test_load_raw_scales_to_volts(tmp_path: Path) -> None:
    raw = load_raw(str(write_brainvision(tmp_path / "SI-Pre-rest", "003pre-rest")))
    assert raw.ch_names == CH_NAMES
    assert raw.info["sfreq"] == 250.0
    assert np.std(raw.get_data()) == pytest.approx(10e-6, rel=0.1)


def test_batch_auto_montage_resolves_per_recording(data_dir: Path) -> None:
    from pype.services.batch import BatchRecipe, BatchStep, run_batch
    from pype.services.sessions import get_or_create_state
    from pype.services.workspace import scan_sources

    write_brainvision(data_dir / "sources" / "SI-Pre-rest", "002pre-rest")
    scan_sources()
    recipe = BatchRecipe(
        steps=[BatchStep(op="set_montage", params={"montage": "auto"})], auto_detect_bads=False
    )
    assert run_batch(["SI002_D1"], recipe).results[0].status == "done"
    event = get_or_create_state("SI002_D1").events[-1]
    assert event.op == "set_montage"
    assert event.params.montage == detect_montage(CH_NAMES)


def test_stats_never_pool_cohorts_implicitly(data_dir: Path) -> None:
    from pype.routers.stats import (
        _sessions_by_subject,  # pyright: ignore[reportPrivateUsage]
        cohorts,
    )
    from pype.services.workspace import scan_sources

    src = data_dir / "sources"
    for group, z in (("SI", ""), ("CT", "z")):
        write_brainvision(src / f"{group}-Pre-rest", f"002{z}pre-rest")
        write_brainvision(src / f"{group}-Post-rest", f"002{z}post-rest")
    (src / "AB11_MEV_D1_REST.bdf").touch()
    scan_sources()

    assert [(c.name, c.n_paired) for c in cohorts()] == [("CT", 1), ("SI", 1), ("main", 0)]
    assert set(_sessions_by_subject(None)) == {"AB11"}
    assert set(_sessions_by_subject("SI")) == {"SI002"}
    assert set(_sessions_by_subject("CT+SI")) == {"CT002", "SI002"}
    with pytest.raises(HTTPException):
        _sessions_by_subject("nope")


def test_detect_montage_prefers_full_coverage() -> None:
    biosemi64 = list(mne.channels.make_standard_montage("biosemi64").ch_names)
    assert detect_montage(biosemi64) == "biosemi64"
    ten_ten = [c for c in biosemi64 if c not in ("P9", "P10", "Iz")] + [
        "FT9",
        "FT10",
        "TP9",
        "TP10",
    ]
    assert detect_montage(ten_ten) == "standard_1020"
    biosemi128 = [f"{bank}{i}" for bank in "ABCD" for i in range(1, 33)]
    externals = [f"EXG{i}" for i in range(1, 9)]
    assert detect_montage([*biosemi128, *externals, "Status"]) == "biosemi128"
