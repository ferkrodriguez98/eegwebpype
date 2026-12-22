"use client";

import { api } from "@/lib/api/client";
import type { ConnRetest, MstRetest, SnrRetest } from "@eegwebpype/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play, Sigma } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

export default function StatsPage() {
  const cohorts = useQuery({ queryKey: ["cohorts"], queryFn: () => api.cohorts() });
  const [picked, setPicked] = useState<string | null>(null);
  const names = cohorts.data?.map((c) => c.name) ?? [];
  const cohort = picked ?? (names.includes("main") ? "main" : names[0]) ?? null;
  // Only the pre/post groups share a cap, so only those can be pooled.
  const groups = names.filter((n) => n !== "main");
  const options = groups.length > 1 ? [...names, groups.join("+")] : names;
  const q = useQuery({
    queryKey: ["snr-retest", cohort],
    queryFn: () => api.snrRetest(cohort ?? ""),
    enabled: cohort !== null,
    retry: false,
  });
  return (
    <main className="mx-auto flex min-h-screen max-w-4xl flex-col gap-6 p-6">
      <header>
        <Link href="/" className="text-xs text-zinc-500 hover:text-zinc-300">
          ← workspace
        </Link>
        <div className="flex items-center gap-2">
          <Sigma size={20} className="text-zinc-400" />
          <h1 className="font-mono text-xl">cohort test-retest stats</h1>
        </div>
        {options.length > 1 && (
          <div className="mt-3 flex gap-2">
            {options.map((name) => (
              <button
                key={name}
                type="button"
                onClick={() => setPicked(name)}
                aria-pressed={name === cohort}
                className={`rounded border px-3 py-1 font-mono text-xs ${
                  name === cohort
                    ? "border-emerald-700 bg-emerald-950 text-emerald-300"
                    : "border-zinc-700 bg-zinc-900 text-zinc-400 hover:bg-zinc-800"
                }`}
              >
                {name}
              </button>
            ))}
          </div>
        )}
      </header>

      {q.isError && (
        <div className="rounded border border-red-900 bg-red-950/40 p-3 text-sm text-red-300">
          {String(q.error)}
        </div>
      )}

      {q.data && <SnrRetestPanel data={q.data} />}

      {cohort !== null && <ConnectivitySection cohort={cohort} />}
    </main>
  );
}

/** Connectivity test-retest. Reading the cohort ICC is cheap (cached only);
 * computing it is a ~1.5h background sweep, so this section drives that pass
 * with a button + live progress bar and shows the ICC table from whatever is
 * cached so far. The sweep is resumable — closing the tab or sleeping the
 * machine just pauses it; pressing compute again continues. */
function ConnectivitySection({ cohort }: { cohort: string }) {
  const qc = useQueryClient();
  const conn = useQuery({
    queryKey: ["connectivity-retest", cohort],
    queryFn: () => api.connectivityRetest(cohort),
    retry: false,
  });
  const mst = useQuery({
    queryKey: ["connectivity-mst-retest", cohort],
    queryFn: () => api.connectivityMstRetest(cohort),
    retry: false,
  });
  const progress = useQuery({
    queryKey: ["connectivity-progress"],
    queryFn: () => api.connectivityProgress(),
    retry: false,
    // While a sweep is in flight, poll so the bar and table fill in live.
    refetchInterval: (q) => (q.state.data && !q.state.data.done ? 4000 : false),
  });
  const precompute = useMutation({
    mutationFn: () => api.connectivityPrecompute(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["connectivity-progress"] });
    },
  });

  // When the cached-session count advances, refresh the ICC table to fold in
  // the newly-computed subjects. `cached` is the intentional trigger — the
  // effect body doesn't read it, so biome flags it; that's the point.
  const cached = progress.data?.cached_sessions ?? 0;
  // biome-ignore lint/correctness/useExhaustiveDependencies: cached is the trigger
  useEffect(() => {
    qc.invalidateQueries({ queryKey: ["connectivity-retest"] });
    qc.invalidateQueries({ queryKey: ["connectivity-mst-retest"] });
  }, [cached, qc]);

  const p = progress.data;
  const sweeping = p ? !p.done && p.cached_sessions < p.total_sessions : false;
  const pct = p && p.total_sessions > 0 ? (p.cached_sessions / p.total_sessions) * 100 : 0;

  return (
    <section className="flex flex-col gap-4">
      <div className="rounded border border-zinc-800 bg-zinc-950 p-4">
        <div className="flex items-center justify-between">
          <h2 className="text-xs uppercase tracking-wider text-zinc-500">
            connectivity matrices · wPLI / AECc / JPE
          </h2>
          <button
            type="button"
            onClick={() => precompute.mutate()}
            disabled={precompute.isPending || sweeping}
            className="flex items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-sm hover:bg-zinc-800 disabled:opacity-50"
          >
            <Play size={13} />
            {sweeping ? "computing…" : "compute connectivity"}
          </button>
        </div>

        {p && (
          <div className="mt-3">
            <div className="mb-1 flex justify-between text-[11px] text-zinc-500">
              <span>
                {p.cached_sessions} / {p.total_sessions} sessions computed
              </span>
              <span>{pct.toFixed(0)}%</span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
              <div
                className="h-full rounded-full bg-emerald-500 transition-all"
                style={{ width: `${pct}%` }}
              />
            </div>
            {sweeping && (
              <p className="mt-2 text-[11px] text-zinc-600">
                running in the background — safe to leave or close; it resumes where it left off.
              </p>
            )}
          </div>
        )}
      </div>

      {conn.isError && (
        <div className="rounded border border-red-900 bg-red-950/40 p-3 text-sm text-red-300">
          connectivity: {String(conn.error)}
        </div>
      )}
      {conn.data && <ConnRetestPanel data={conn.data} />}
      {mst.data && <MstRetestPanel data={mst.data} />}
    </section>
  );
}

const MST_FEATURE_LABEL: Record<string, string> = {
  leaf_fraction: "leaf fraction",
  diameter: "diameter",
  mean_eccentricity: "mean eccentricity",
  max_degree: "max degree",
  tree_hierarchy: "tree hierarchy",
};

/** MST network-metric test-retest. Where the edge ICC table is the strict
 * floor, this is the question the TFG actually asks: is the network topology
 * stable session to session? Each connectivity metric gets a feature x band
 * grid of ICC(2,1). leaf fraction is usually the most reliable descriptor. */
function MstRetestPanel({ data }: { data: MstRetest }) {
  const metrics = [...new Set(data.cells.map((c) => c.metric))];
  const bands = [...new Set(data.cells.map((c) => c.band))];
  const features = [...new Set(data.cells.map((c) => c.feature))];
  const lookup = (metric: string, band: string, feature: string) =>
    data.cells.find((c) => c.metric === metric && c.band === band && c.feature === feature)?.icc ??
    null;

  return (
    <div className="rounded border border-zinc-800 bg-zinc-950 p-4">
      <h2 className="mb-1 text-xs uppercase tracking-wider text-zinc-500">
        MST network topology test-retest · ICC(2,1) (n = {data.n})
      </h2>
      <p className="mb-3 text-[11px] text-zinc-600">
        reliability of whole-network descriptors · green ≥ 0.7 reliable
      </p>

      <div className="flex flex-col gap-5">
        {metrics.map((m) => (
          <div key={m}>
            <h3 className="mb-1 font-mono text-xs text-zinc-400">{m}</h3>
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="border-zinc-800 border-b text-[10px] uppercase tracking-wider text-zinc-500">
                  <th className="py-1 text-left font-medium">feature \ band</th>
                  {bands.map((b) => (
                    <th key={b} className="py-1 text-left font-medium">
                      {b}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {features.map((f) => (
                  <tr key={f} className="border-zinc-800/60 border-b">
                    <td className="py-1 text-zinc-400">{MST_FEATURE_LABEL[f] ?? f}</td>
                    {bands.map((b) => {
                      const v = lookup(m, b, f);
                      return (
                        <td key={b} className={`py-1 font-mono ${iccColor(v)}`}>
                          {v != null ? v.toFixed(2) : "—"}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      </div>

      <p className="mt-4 border-zinc-800 border-t pt-3 text-sm text-zinc-300">
        {data.interpretation}
      </p>
    </div>
  );
}

const ICC_THRESHOLD = 0.7;

function iccColor(v: number | null): string {
  if (v == null) return "text-zinc-500";
  if (v >= ICC_THRESHOLD) return "text-emerald-400";
  if (v >= 0.5) return "text-amber-300";
  return "text-rose-400";
}

/** Connectivity test-retest: per-edge ICC(2,1) of each metric x band matrix,
 * D1 vs D2, summarised across the cohort. The headline is which metric/band
 * reproduces best — the literature expects amplitude coupling (AECc) in alpha
 * to be the most reliable, phase coupling in gamma the least. */
function ConnRetestPanel({ data }: { data: ConnRetest }) {
  const bands = [...new Set(data.cells.map((c) => c.band))];
  const metrics = [...new Set(data.cells.map((c) => c.metric))];
  const cell = (metric: string, band: string) =>
    data.cells.find((c) => c.metric === metric && c.band === band);

  return (
    <section className="flex flex-col gap-4">
      <div className="rounded border border-zinc-800 bg-zinc-950 p-4">
        <h2 className="mb-1 text-xs uppercase tracking-wider text-zinc-500">
          connectivity test-retest · median edge ICC(2,1) (paired, n = {data.n})
        </h2>
        <p className="mb-3 text-[11px] text-zinc-600">
          each cell: median ICC over {data.n_edges ?? "—"} edges · green ≥ 0.7 reliable
        </p>

        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="border-zinc-800 border-b text-[10px] uppercase tracking-wider text-zinc-500">
              <th className="py-1.5 text-left font-medium">metric \ band</th>
              {bands.map((b) => (
                <th key={b} className="py-1.5 text-left font-medium">
                  {b}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {metrics.map((m) => (
              <tr key={m} className="border-zinc-800/60 border-b">
                <td className="py-1.5 font-mono text-zinc-300">{m}</td>
                {bands.map((b) => {
                  const c = cell(m, b);
                  return (
                    <td key={b} className="py-1.5">
                      <span className={`font-mono ${iccColor(c?.median_icc ?? null)}`}>
                        {c?.median_icc != null ? c.median_icc.toFixed(2) : "—"}
                      </span>
                      {c?.frac_reliable != null && (
                        <span className="ml-1.5 text-[10px] text-zinc-600">
                          {(c.frac_reliable * 100).toFixed(0)}%
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>

        <p className="mt-4 border-zinc-800 border-t pt-3 text-sm text-zinc-300">
          {data.interpretation}
        </p>

        {data.n_pending > 0 && (
          <p className="mt-3 text-xs text-zinc-500">
            {data.n_pending} subject(s) preprocessed but not computed yet:{" "}
            <span className="font-mono">{data.pending_subjects.join(", ")}</span>. Press compute to
            include them.
          </p>
        )}
        {data.n_excluded_unprocessed > 0 && (
          <p className="mt-3 text-xs text-amber-400">
            {data.n_excluded_unprocessed} subject(s) excluded — not preprocessed in both sessions:{" "}
            <span className="font-mono">{data.excluded_subjects.join(", ")}</span>.
          </p>
        )}
      </div>
    </section>
  );
}

/** Alpha-peak SNR paired across every subject with both sessions: a paired
 * t-test for systematic bias plus ICC(2,1) for test-retest reliability. */
function SnrRetestPanel({ data }: { data: SnrRetest }) {
  const fmt = (v: number | null, d = 2) => (v != null ? v.toFixed(d) : "—");
  return (
    <section className="flex flex-col gap-4">
      <div className="rounded border border-zinc-800 bg-zinc-950 p-4">
        <h2 className="mb-3 text-xs uppercase tracking-wider text-zinc-500">
          alpha-peak SNR · D1 vs D2 (paired, n = {data.n})
        </h2>

        <div className="grid grid-cols-2 gap-x-8 gap-y-2 text-sm sm:grid-cols-3">
          <Stat label="mean D1" value={`${fmt(data.mean_d1)} dB`} />
          <Stat label="mean D2" value={`${fmt(data.mean_d2)} dB`} />
          <Stat
            label="mean diff (D2−D1)"
            value={
              data.mean_diff != null
                ? `${data.mean_diff >= 0 ? "+" : ""}${fmt(data.mean_diff)} dB`
                : "—"
            }
          />
          <Stat label="paired t" value={fmt(data.t)} />
          <Stat
            label="p-value"
            value={fmt(data.p_value, 3)}
            highlight={data.significant ? "rose" : "emerald"}
          />
          <Stat label="dof" value={data.dof != null ? String(data.dof) : "—"} />
          <Stat label="Cohen's d" value={fmt(data.cohens_d)} />
          <Stat
            label="ICC(2,1)"
            value={fmt(data.icc)}
            highlight={data.icc != null ? (data.icc >= 0.7 ? "emerald" : "amber") : undefined}
          />
        </div>

        <p className="mt-4 border-zinc-800 border-t pt-3 text-sm text-zinc-300">
          {data.interpretation}
        </p>

        {data.n_excluded_unprocessed > 0 && (
          <p className="mt-3 text-xs text-amber-400">
            {data.n_excluded_unprocessed} subject(s) with both sessions excluded — not yet
            preprocessed (no clean export in D1 and/or D2):{" "}
            <span className="font-mono">{data.excluded_subjects.join(", ")}</span>. They'll be
            included once both sessions are exported.
          </p>
        )}
      </div>

      <PairsTable data={data} />
    </section>
  );
}

function Stat({
  label,
  value,
  highlight,
}: {
  label: string;
  value: string;
  highlight?: "emerald" | "amber" | "rose";
}) {
  const color =
    highlight === "emerald"
      ? "text-emerald-400"
      : highlight === "amber"
        ? "text-amber-300"
        : highlight === "rose"
          ? "text-rose-400"
          : "text-zinc-200";
  return (
    <div className="flex flex-col">
      <span className="text-[10px] uppercase tracking-wider text-zinc-500">{label}</span>
      <span className={`font-mono text-base ${color}`}>{value}</span>
    </div>
  );
}

/** Per-subject SNR pairs feeding the test — so a single outlier subject is
 * visible, not hidden behind the aggregate. */
function PairsTable({ data }: { data: SnrRetest }) {
  if (data.pairs.length === 0) {
    return (
      <div className="rounded border border-zinc-800 bg-zinc-950 p-4 text-sm text-zinc-500">
        No subject has a computable SNR in both sessions yet.
      </div>
    );
  }
  return (
    <div className="rounded border border-zinc-800 bg-zinc-950 p-4">
      <h2 className="mb-2 text-xs uppercase tracking-wider text-zinc-500">
        per-subject pairs (dB)
      </h2>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-zinc-800 border-b text-[10px] uppercase tracking-wider text-zinc-500">
            <th className="py-1.5 text-left font-medium">subject</th>
            <th className="py-1.5 text-left font-medium">D1</th>
            <th className="py-1.5 text-left font-medium">D2</th>
            <th className="py-1.5 text-left font-medium">Δ (D2−D1)</th>
          </tr>
        </thead>
        <tbody>
          {data.pairs.map((p) => (
            <tr key={p.subject} className="border-zinc-800/60 border-b">
              <td className="py-1.5 font-mono text-zinc-300">{p.subject}</td>
              <td className="py-1.5 font-mono text-zinc-200">{p.d1_db.toFixed(1)}</td>
              <td className="py-1.5 font-mono text-zinc-200">{p.d2_db.toFixed(1)}</td>
              <td
                className={`py-1.5 font-mono ${
                  Math.abs(p.diff_db) > 3 ? "text-amber-300" : "text-zinc-500"
                }`}
              >
                {p.diff_db >= 0 ? "+" : ""}
                {p.diff_db.toFixed(1)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
