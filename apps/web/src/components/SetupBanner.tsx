"use client";

import { api } from "@/lib/api/client";
import { useAppendEvent } from "@/lib/hooks/useEventLog";
import type { EventInput } from "@eegwebpype/shared";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Hash, MapPin, Scissors } from "lucide-react";

export function SetupBanner({ sessionId }: { sessionId: string }) {
  const setup = useQuery({
    queryKey: ["setup", sessionId],
    queryFn: () => api.setupSuggestions(sessionId),
  });
  const append = useAppendEvent(sessionId);

  if (!setup.data) return null;
  const {
    detected_montage,
    montage_already_applied,
    suggested_sfreq,
    sfreq_already_resampled,
    non_eeg_channels,
    non_eeg_already_dropped,
  } = setup.data;

  // Setup steps, in pipeline order: montage → drop non-EEG → resample.
  const hasMontagePending = !!detected_montage && !montage_already_applied;
  const hasDropPending = non_eeg_channels.length > 0 && !non_eeg_already_dropped;
  const hasResamplePending = !!suggested_sfreq && !sfreq_already_resampled;
  const allDone = !hasMontagePending && !hasDropPending && !hasResamplePending;
  const pendingCount =
    (hasMontagePending ? 1 : 0) + (hasDropPending ? 1 : 0) + (hasResamplePending ? 1 : 0);

  // Apply every pending step in pipeline order, one after another. Each
  // append replays the log server-side, so they must be sequential.
  async function applyAll() {
    const steps: EventInput[] = [];
    if (hasMontagePending) steps.push({ op: "set_montage", params: { montage: detected_montage } });
    if (hasDropPending) steps.push({ op: "drop_channels", params: { channels: non_eeg_channels } });
    if (hasResamplePending && suggested_sfreq)
      steps.push({ op: "resample", params: { sfreq: suggested_sfreq } });
    for (const step of steps) {
      await append.mutateAsync(step);
    }
  }

  return (
    <div className="border-b border-zinc-800 px-3 py-2">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-zinc-500">
          setup
          {allDone && montage_already_applied && (
            <CheckCircle2 size={11} className="shrink-0 text-emerald-400" />
          )}
        </h3>
        {pendingCount > 1 && (
          <button
            type="button"
            onClick={() => void applyAll()}
            disabled={append.isPending}
            className="flex items-center gap-1 rounded border border-emerald-700 bg-emerald-950/60 px-2 py-0.5 text-[10px] text-emerald-300 hover:bg-emerald-900/60 disabled:opacity-40"
          >
            <CheckCircle2 size={10} className="shrink-0" />
            <span>apply all ({pendingCount})</span>
          </button>
        )}
      </div>
      <div className="flex flex-col gap-1">
        {hasMontagePending && (
          <button
            type="button"
            onClick={() =>
              append.mutate({
                op: "set_montage",
                params: { montage: detected_montage },
              })
            }
            disabled={append.isPending}
            className="flex items-center gap-1.5 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] hover:bg-zinc-800 disabled:opacity-40"
          >
            <MapPin size={11} className="shrink-0" />
            <span className="truncate">apply {detected_montage}</span>
          </button>
        )}
        {montage_already_applied && (
          <button
            type="button"
            disabled
            className="flex items-center gap-1.5 rounded border border-emerald-900 bg-emerald-950/40 px-2 py-1 text-[11px] text-emerald-400"
          >
            <MapPin size={11} className="shrink-0" />
            <span className="truncate">montage applied</span>
          </button>
        )}
        {hasDropPending && (
          <button
            type="button"
            onClick={() =>
              append.mutate({ op: "drop_channels", params: { channels: non_eeg_channels } })
            }
            disabled={append.isPending}
            title={non_eeg_channels.join(", ")}
            className="flex items-center gap-1.5 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] hover:bg-zinc-800 disabled:opacity-40"
          >
            <Scissors size={11} className="shrink-0" />
            <span className="truncate">drop {non_eeg_channels.length} non-EEG</span>
          </button>
        )}
        {non_eeg_already_dropped && (
          <button
            type="button"
            disabled
            className="flex items-center gap-1.5 rounded border border-emerald-900 bg-emerald-950/40 px-2 py-1 text-[11px] text-emerald-400"
          >
            <Scissors size={11} className="shrink-0" />
            <span className="truncate">non-EEG dropped</span>
          </button>
        )}
        {hasResamplePending && suggested_sfreq && (
          <button
            type="button"
            onClick={() => append.mutate({ op: "resample", params: { sfreq: suggested_sfreq } })}
            disabled={append.isPending}
            className="flex items-center gap-1.5 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] hover:bg-zinc-800 disabled:opacity-40"
          >
            <Hash size={11} className="shrink-0" />
            <span className="truncate">resample {suggested_sfreq} Hz</span>
          </button>
        )}
        {sfreq_already_resampled && (
          <button
            type="button"
            disabled
            className="flex items-center gap-1.5 rounded border border-emerald-900 bg-emerald-950/40 px-2 py-1 text-[11px] text-emerald-400"
          >
            <Hash size={11} className="shrink-0" />
            <span className="truncate">resampled</span>
          </button>
        )}
      </div>
    </div>
  );
}
