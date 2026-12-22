"use client";

import { ExternalRoots } from "@/components/ExternalRoots";
import { HealthCheck } from "@/components/HealthCheck";
import { api } from "@/lib/api/client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2 } from "lucide-react";
import Link from "next/link";

export default function HomePage() {
  const qc = useQueryClient();
  const ws = useQuery({ queryKey: ["workspace"], queryFn: api.workspace });
  const scan = useMutation({
    mutationFn: api.scanWorkspace,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workspace"] }),
  });

  // Group D1 + D2 by subject for the compare links.
  const subjects = new Map<string, { hasD1: boolean; hasD2: boolean }>();
  for (const s of ws.data?.sessions ?? []) {
    const entry = subjects.get(s.subject) ?? { hasD1: false, hasD2: false };
    if (s.session === "D1") entry.hasD1 = true;
    if (s.session === "D2") entry.hasD2 = true;
    subjects.set(s.subject, entry);
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col gap-6 p-8">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">eegwebpype</h1>
          <p className="text-sm text-zinc-400">workspace</p>
        </div>
        <HealthCheck />
      </header>

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={() => scan.mutate()}
          disabled={scan.isPending}
          className="rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-sm hover:bg-zinc-800 disabled:opacity-50"
        >
          {scan.isPending ? "scanning…" : "scan sources"}
        </button>
        <Link
          href="/batch"
          className="rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-sm hover:bg-zinc-800"
        >
          batch
        </Link>
        <Link
          href="/stats"
          className="rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-sm hover:bg-zinc-800"
        >
          stats
        </Link>
        <span className="text-xs text-zinc-500">
          .bdf/.fif/.vhdr under{" "}
          <code className="rounded bg-zinc-900 px-1.5 py-0.5 font-mono">data/sources/</code> +
          configured external roots
        </span>
      </div>

      <ExternalRoots />

      {ws.data && ws.data.skipped.length > 0 && (
        <details className="rounded-lg border border-amber-900/60 bg-amber-950/20 p-4">
          <summary className="cursor-pointer text-sm text-amber-300">
            {ws.data.skipped.length} recordings skipped in the last scan
          </summary>
          <ul className="mt-3 flex flex-col gap-1 font-mono text-xs text-zinc-400">
            {ws.data.skipped.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </details>
      )}

      <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {ws.data?.sessions.map((s) => {
          const subjEntry = subjects.get(s.subject);
          const canCompare = !!subjEntry?.hasD1 && !!subjEntry?.hasD2;
          return (
            <div
              key={s.id}
              className="rounded-lg border border-zinc-800 bg-zinc-900/40 p-4 transition hover:border-zinc-600"
            >
              <Link href={`/session/${s.id}`} className="block">
                <div className="flex items-baseline justify-between">
                  <span className="font-mono text-lg">{s.subject}</span>
                  <span className="rounded bg-zinc-800 px-2 py-0.5 text-xs">{s.session}</span>
                </div>
                <div className="mt-2 flex items-center gap-2 text-xs text-zinc-500">
                  <span>{s.status}</span>
                  {s.has_export && (
                    <span className="inline-flex items-center gap-1 rounded bg-emerald-950 px-1.5 py-0.5 text-emerald-400">
                      <CheckCircle2 className="h-3 w-3" />
                      clean export
                    </span>
                  )}
                </div>
              </Link>
              {canCompare && (
                <Link
                  href={`/compare/${s.subject}`}
                  className="mt-2 block text-xs text-emerald-400 hover:text-emerald-300"
                >
                  compare D1 vs D2 →
                </Link>
              )}
            </div>
          );
        })}
        {ws.data && ws.data.sessions.length === 0 && (
          <div className="col-span-full rounded-lg border border-dashed border-zinc-800 p-8 text-center text-sm text-zinc-500">
            no sessions yet. drop files into{" "}
            <code className="rounded bg-zinc-900 px-1.5 py-0.5 font-mono">data/sources/</code> or
            configure an external root, then click "scan sources".
          </div>
        )}
      </section>
    </main>
  );
}
