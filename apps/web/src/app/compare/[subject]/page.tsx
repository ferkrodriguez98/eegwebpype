"use client";

import { PSDPlot } from "@/components/viz/PSDPlot";
import { Topomap } from "@/components/viz/Topomap";
import { api } from "@/lib/api/client";
import type { CompareResponse, SessionState, SessionSummary } from "@eegwebpype/shared";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeftRight, Check, X } from "lucide-react";
import Link from "next/link";
import { use } from "react";

type ParamsP = Promise<{ subject: string }>;

export default function ComparePage({ params }: { params: ParamsP }) {
  const { subject } = use(params);
  const cmp = useQuery({
    queryKey: ["compare", subject],
    queryFn: () => api.compare(subject),
    retry: false,
  });

  return (
    <main className="mx-auto flex min-h-screen max-w-7xl flex-col gap-6 p-6">
      <header>
        <Link href="/" className="text-xs text-zinc-500 hover:text-zinc-300">
          ← workspace
        </Link>
        <div className="flex items-center gap-2">
          <ArrowLeftRight size={20} className="text-zinc-400" />
          <h1 className="font-mono text-xl">{subject} · compare D1 vs D2</h1>
        </div>
      </header>

      {cmp.isError && (
        <div className="rounded border border-red-900 bg-red-950/40 p-3 text-sm text-red-300">
          {String(cmp.error)}
        </div>
      )}

      {cmp.data && (
        <>
          {cmp.data.warnings.length > 0 && <WarningsPanel warnings={cmp.data.warnings} />}
          {/* Left column: pipeline summary (tall). Right column: band power
           * with bad-channels diff stacked underneath. Both columns are the
           * same height (items-stretch + h-full on the panels). */}
          <div className="grid grid-cols-1 items-stretch gap-4 lg:grid-cols-2">
            <PipelineTable data={cmp.data} />
            <div className="flex flex-col gap-4">
              <BandPowerPanel data={cmp.data} />
              <SnrPanel data={cmp.data} />
              <DiffPanel data={cmp.data} />
            </div>
          </div>
          <PSDOverlay subject={subject} data={cmp.data} />
          <TopomapCompare subject={subject} data={cmp.data} />
        </>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <SessionColumn label="D1" subject={subject} state={cmp.data?.d1 ?? null} sessionTag="D1" />
        <SessionColumn label="D2" subject={subject} state={cmp.data?.d2 ?? null} sessionTag="D2" />
      </div>
    </main>
  );
}

function WarningsPanel({ warnings }: { warnings: string[] }) {
  return (
    <section className="rounded border border-amber-900/60 bg-amber-950/30 p-4">
      <h2 className="mb-2 flex items-center gap-1.5 text-xs uppercase tracking-wider text-amber-400">
        <AlertTriangle size={13} /> sessions may not be comparable
      </h2>
      <ul className="flex flex-col gap-1 text-sm text-amber-100/90">
        {warnings.map((w) => (
          <li key={w}>· {w}</li>
        ))}
      </ul>
    </section>
  );
}

type TextRow = { label: string; kind: "text"; d1: string; d2: string; differ: boolean };
type BoolRow = { label: string; kind: "bool"; d1: boolean; d2: boolean; differ: boolean };
type Row = TextRow | BoolRow;

/** Side-by-side pipeline summary. Each metric as a row, D1 / D2 as columns;
 * text values for numbers, tick/cross for pipeline steps. Values that differ
 * between the two sessions are highlighted. */
function PipelineTable({ data }: { data: CompareResponse }) {
  const a = data.summary_d1;
  const b = data.summary_d2;

  const rows: Row[] = [
    textRow("channels", a, b, (s) => fmt(s.n_channels)),
    textRow("sampling rate", a, b, (s) => (s.sfreq != null ? `${s.sfreq} Hz` : "—")),
    textRow("duration", a, b, (s) => (s.duration_s != null ? `${s.duration_s.toFixed(0)} s` : "—")),
    textRow("bad channels", a, b, (s) => String(s.n_bads)),
    textRow("ICA excluded", a, b, (s) => String(s.n_ica_excluded)),
    textRow("epochs rejected", a, b, (s) => String(s.n_epochs_rejected)),
    boolRow("dropped non-EEG", a, b, (s) => s.dropped_external),
    boolRow("resampled", a, b, (s) => s.resampled),
    boolRow("ICA applied", a, b, (s) => s.ica_applied),
    boolRow("interpolated", a, b, (s) => s.interpolated),
    boolRow("epoched", a, b, (s) => s.epoched),
  ];

  return (
    <section className="h-full rounded border border-zinc-800 bg-zinc-950 p-4">
      <h2 className="mb-2 text-xs uppercase tracking-wider text-zinc-500">pipeline summary</h2>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-zinc-800 border-b text-[10px] uppercase tracking-wider text-zinc-500">
            <th className="py-1.5 text-left font-medium">metric</th>
            <th className="py-1.5 text-left font-medium">D1</th>
            <th className="py-1.5 text-left font-medium">D2</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.label} className="border-zinc-800/60 border-b">
              <td className="py-1.5 text-zinc-400">{r.label}</td>
              <td className={`py-1.5 ${r.differ ? "bg-amber-950/30" : ""}`}>
                <Cell row={r} which="d1" />
              </td>
              <td className={`py-1.5 ${r.differ ? "bg-amber-950/30" : ""}`}>
                <Cell row={r} which="d2" />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** Renders a single cell: tick/cross for boolean rows, mono text otherwise. */
function Cell({ row, which }: { row: Row; which: "d1" | "d2" }) {
  if (row.kind === "bool") {
    const v = which === "d1" ? row.d1 : row.d2;
    return v ? (
      <Check size={15} className="text-emerald-400" />
    ) : (
      <X size={15} className="text-rose-400" />
    );
  }
  const v = which === "d1" ? row.d1 : row.d2;
  return (
    <span className={`font-mono ${row.differ ? "text-amber-300" : "text-zinc-200"}`}>{v}</span>
  );
}

function fmt(n: number | null): string {
  return n != null ? String(n) : "—";
}

function textRow(
  label: string,
  a: SessionSummary,
  b: SessionSummary,
  pick: (s: SessionSummary) => string,
): TextRow {
  const d1 = pick(a);
  const d2 = pick(b);
  return { label, kind: "text", d1, d2, differ: a.present && b.present && d1 !== d2 };
}

function boolRow(
  label: string,
  a: SessionSummary,
  b: SessionSummary,
  pick: (s: SessionSummary) => boolean,
): BoolRow {
  const d1 = pick(a);
  const d2 = pick(b);
  return { label, kind: "bool", d1, d2, differ: a.present && b.present && d1 !== d2 };
}

/** Mean band power (dB) per canonical band, D1 vs D2, with the absolute
 * difference — a quick read on spectral stability between sessions. */
function BandPowerPanel({ data }: { data: CompareResponse }) {
  return (
    <section className="rounded border border-zinc-800 bg-zinc-950 p-4">
      <h2 className="mb-2 text-xs uppercase tracking-wider text-zinc-500">
        band power (dB, mean over EEG channels)
      </h2>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-zinc-800 border-b text-[10px] uppercase tracking-wider text-zinc-500">
            <th className="py-1.5 text-left font-medium">band</th>
            <th className="py-1.5 text-left font-medium">D1</th>
            <th className="py-1.5 text-left font-medium">D2</th>
            <th className="py-1.5 text-left font-medium">Δ</th>
          </tr>
        </thead>
        <tbody>
          {data.band_power.map((bp) => {
            const delta =
              bp.d1_db != null && bp.d2_db != null ? Math.abs(bp.d1_db - bp.d2_db) : null;
            return (
              <tr key={bp.band} className="border-zinc-800/60 border-b">
                <td className="py-1.5 text-zinc-400">{bp.band}</td>
                <td className="py-1.5 font-mono text-zinc-200">
                  {bp.d1_db != null ? bp.d1_db.toFixed(1) : "—"}
                </td>
                <td className="py-1.5 font-mono text-zinc-200">
                  {bp.d2_db != null ? bp.d2_db.toFixed(1) : "—"}
                </td>
                <td
                  className={`py-1.5 font-mono ${
                    delta != null && delta > 3 ? "text-amber-300" : "text-zinc-500"
                  }`}
                >
                  {delta != null ? delta.toFixed(1) : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

/** Alpha-peak SNR (dB) per session — how far the alpha rhythm rises above the
 * 1/f background. The honest quality read for resting-state EEG: similar SNR
 * across sessions = comparable recording quality, which is a precondition for
 * the test-retest connectivity to mean anything. */
function SnrPanel({ data }: { data: CompareResponse }) {
  // Guard against an older API build that doesn't return `snr` yet.
  if (!data.snr) return null;
  const { d1_db, d2_db, delta_db } = data.snr;
  const fmtDb = (v: number | null) => (v != null ? `${v.toFixed(1)} dB` : "—");
  // A clear alpha peak typically sits a few dB above the floor; flag a large
  // session-to-session gap the same way band power does.
  const deltaWarn = delta_db != null && delta_db > 3;
  return (
    <section className="rounded border border-zinc-800 bg-zinc-950 p-4">
      <h2 className="mb-2 text-xs uppercase tracking-wider text-zinc-500">
        alpha-peak SNR (dB, alpha vs 1/f background)
      </h2>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-zinc-800 border-b text-[10px] uppercase tracking-wider text-zinc-500">
            <th className="py-1.5 text-left font-medium">D1</th>
            <th className="py-1.5 text-left font-medium">D2</th>
            <th className="py-1.5 text-left font-medium">Δ</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td className="py-1.5 font-mono text-zinc-200">{fmtDb(d1_db)}</td>
            <td className="py-1.5 font-mono text-zinc-200">{fmtDb(d2_db)}</td>
            <td className={`py-1.5 font-mono ${deltaWarn ? "text-amber-300" : "text-zinc-500"}`}>
              {delta_db != null ? delta_db.toFixed(1) : "—"}
            </td>
          </tr>
        </tbody>
      </table>
    </section>
  );
}

/** D1 and D2 PSD overlaid on the same axes (D1 grey, D2 amber) so spectral
 * differences between sessions read at a glance. Only works when both share
 * the same sampling rate (same freq grid); otherwise we note it. */
function PSDOverlay({ subject, data }: { subject: string; data: CompareResponse }) {
  const id1 = data.d1?.id ?? `${subject}_D1`;
  const id2 = data.d2?.id ?? `${subject}_D2`;
  const psd1 = useQuery({
    queryKey: ["psd", id1],
    queryFn: () => api.psd(id1, { fmin: 1, fmax: 47 }),
    enabled: !!data.d1,
  });
  const psd2 = useQuery({
    queryKey: ["psd", id2],
    queryFn: () => api.psd(id2, { fmin: 1, fmax: 47 }),
    enabled: !!data.d2,
  });

  if (!psd1.data || !psd2.data) return null;

  const freqs1 = psd1.data.freqs ?? new Float32Array();
  const d1Channels = Object.entries(psd1.data)
    .filter(([k]) => k !== "freqs")
    .map(([name, dataArr]) => ({ name: `D1·${name}`, data: dataArr as Float32Array }));
  const d2Channels = Object.entries(psd2.data)
    .filter(([k]) => k !== "freqs")
    .map(([name, dataArr]) => ({ name: `D2·${name}`, data: dataArr as Float32Array }));

  const sameGrid = (psd2.data.freqs?.length ?? 0) === freqs1.length;

  const r = data.psd_correlation;
  return (
    <section className="rounded border border-zinc-800 bg-zinc-950 p-4">
      <div className="mb-2 flex items-baseline justify-between">
        <h2 className="text-xs uppercase tracking-wider text-zinc-500">PSD overlay · D1 vs D2</h2>
        {r != null && (
          <span className="text-xs text-zinc-400">
            spectral correlation{" "}
            <span
              className={`font-mono ${
                r >= 0.9 ? "text-emerald-400" : r >= 0.7 ? "text-amber-300" : "text-rose-400"
              }`}
            >
              r = {r.toFixed(3)}
            </span>
          </span>
        )}
      </div>
      {!sameGrid && (
        <p className="mb-2 text-xs text-amber-400">
          D1 and D2 have different frequency grids (different sampling rate) — overlay shows D1
          only. Resample both to the same rate to compare.
        </p>
      )}
      <PSDPlot
        freqs={freqs1}
        channels={d1Channels}
        referenceChannels={sameGrid ? d2Channels : []}
        height={320}
      />
      <div className="mt-2 flex items-center gap-4 text-[11px] text-zinc-500">
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-3 rounded-sm bg-zinc-400" /> D1
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-3 rounded-sm bg-amber-500" /> D2
        </span>
      </div>
    </section>
  );
}

function DiffPanel({ data }: { data: CompareResponse }) {
  const { diff_only_d1, diff_only_d2, diff_in_both } = data;
  return (
    <section className="flex-1 rounded border border-zinc-800 bg-zinc-950 p-4">
      <h2 className="mb-2 text-xs uppercase tracking-wider text-zinc-500">
        bad channels — marked in each session
      </h2>
      <div className="grid grid-cols-3 gap-3 text-xs">
        <DiffColumn label="only D1" channels={diff_only_d1} color="amber" />
        <DiffColumn label="only D2" channels={diff_only_d2} color="cyan" />
        <DiffColumn label="both" channels={diff_in_both} color="zinc" />
      </div>
    </section>
  );
}

function DiffColumn({
  label,
  channels,
  color,
}: {
  label: string;
  channels: string[];
  color: "amber" | "cyan" | "zinc";
}) {
  const palette: Record<typeof color, string> = {
    amber: "bg-amber-900 text-amber-100",
    cyan: "bg-cyan-900 text-cyan-100",
    zinc: "bg-zinc-700 text-zinc-100",
  };
  return (
    <div>
      <div className="mb-1 text-zinc-400">
        {label} ({channels.length})
      </div>
      {channels.length === 0 ? (
        <span className="text-zinc-600">—</span>
      ) : (
        <ul className="flex flex-wrap gap-1">
          {channels.map((c) => (
            <li key={c} className={`rounded px-2 py-0.5 font-mono text-[10px] ${palette[color]}`}>
              {c}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Side-by-side alpha-power topomaps for D1 and D2 — spatial distribution of
 * power in the alpha band. Similar maps between sessions = spatial stability. */
function TopomapCompare({ subject, data }: { subject: string; data: CompareResponse }) {
  return (
    <section className="rounded border border-zinc-800 bg-zinc-950 p-4">
      <h2 className="mb-3 text-xs uppercase tracking-wider text-zinc-500">
        alpha power topomap · D1 vs D2
      </h2>
      <div className="grid grid-cols-2 gap-4">
        <TopomapCell label="D1" id={data.d1?.id ?? `${subject}_D1`} present={!!data.d1} />
        <TopomapCell label="D2" id={data.d2?.id ?? `${subject}_D2`} present={!!data.d2} />
      </div>
    </section>
  );
}

function TopomapCell({ label, id, present }: { label: string; id: string; present: boolean }) {
  const topo = useQuery({
    queryKey: ["topomap", id, "power_alpha"],
    queryFn: () => api.topomap(id, "power_alpha"),
    enabled: present,
  });
  return (
    <div className="flex flex-col items-center gap-1">
      <span className="font-mono text-xs text-zinc-400">{label}</span>
      {!present ? (
        <p className="py-8 text-xs text-zinc-600">no {label} session</p>
      ) : topo.data ? (
        <Topomap points={topo.data.points} badChannels={new Set()} size={260} />
      ) : (
        <div className="h-[260px] w-[260px] animate-pulse rounded-full bg-zinc-900" />
      )}
    </div>
  );
}

function SessionColumn({
  label,
  subject,
  state,
  sessionTag,
}: {
  label: string;
  subject: string;
  state: SessionState | null;
  sessionTag: "D1" | "D2";
}) {
  const sessionId = state?.id ?? `${subject}_${sessionTag}`;
  const psd = useQuery({
    queryKey: ["psd", sessionId],
    queryFn: () => api.psd(sessionId, { fmin: 1, fmax: 47 }),
    enabled: !!state,
  });

  return (
    <div className="flex flex-col gap-2 rounded border border-zinc-800 bg-zinc-950 p-3">
      <div className="flex items-baseline justify-between">
        <span className="font-mono text-sm text-zinc-100">{label}</span>
        {state && (
          <Link href={`/session/${state.id}`} className="text-xs text-zinc-500 hover:text-zinc-300">
            open →
          </Link>
        )}
      </div>
      {!state && <p className="text-xs text-zinc-600">no {label} session for this subject</p>}
      {state && (
        <p className="text-xs text-zinc-500">
          {state.metadata.n_channels_current} channels · {state.metadata.sfreq_current} Hz ·{" "}
          {state.metadata.duration_seconds.toFixed(1)} s · {state.events.length} events
        </p>
      )}
      {psd.data && (
        <PSDPlot
          freqs={psd.data.freqs ?? new Float32Array()}
          channels={Object.entries(psd.data)
            .filter(([k]) => k !== "freqs")
            .map(([name, data]) => ({ name, data }))}
          height={220}
        />
      )}
    </div>
  );
}
