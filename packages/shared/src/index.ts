// Shared types between web and api.
// In F2 these will be auto-generated from Pydantic, for F1 we hand-write them.

export type Health = {
  ok: boolean;
  service: string;
  version: string;
};

export type SessionId = `${string}_${"D1" | "D2"}`;

export type SessionStatus = "raw" | "in_progress" | "done" | "exported" | "needs_review";

export type SessionRef = {
  id: SessionId;
  subject: string;
  session: "D1" | "D2";
  status: SessionStatus;
  last_opened: string | null;
  source_file: string;
  has_export: boolean;
  cohort: string;
};

export type Workspace = {
  version: 1;
  data_root: string;
  sessions: SessionRef[];
  skipped: string[];
};

export type Cohort = { name: string; n_paired: number };

export type SessionMetadata = {
  sfreq_original: number;
  sfreq_current: number;
  n_channels_original: number;
  n_channels_current: number;
  duration_seconds: number;
  channel_names: string[];
};

type EventBase = { id: string; ts: string };

export type BadReason = "auto_power" | "auto_shape" | "auto_neighbors" | "auto" | "manual";

export type LoadEvent = EventBase & { op: "load"; params: { source_file: string } };
export type DropChannelsEvent = EventBase & { op: "drop_channels"; params: { channels: string[] } };
export type SetMontageEvent = EventBase & { op: "set_montage"; params: { montage: string } };
export type ResampleEvent = EventBase & { op: "resample"; params: { sfreq: number } };
export type FilterEvent = EventBase & {
  op: "filter";
  params: { l_freq?: number; h_freq?: number; l_trans?: number; h_trans?: number };
};
export type MarkBadEvent = EventBase & {
  op: "mark_bad";
  params: { channels: string[]; reason: BadReason };
};
export type UnmarkBadEvent = EventBase & {
  op: "unmark_bad";
  params: { channels: string[] };
};

export type FitIcaEvent = EventBase & {
  op: "fit_ica";
  params: { n_components: number; method?: string; random_state?: number };
};
export type ExcludeIcaEvent = EventBase & {
  op: "exclude_ica";
  params: { components: number[]; reason?: string };
};
export type ApplyIcaEvent = EventBase & {
  op: "apply_ica";
  params: Record<string, never>;
};

export type InterpolateBadsEvent = EventBase & {
  op: "interpolate_bads";
  params: Record<string, never>;
};
export type SetReferenceEvent = EventBase & {
  op: "set_reference";
  params: { type: "average" | "REST" | "rest" };
};
export type EpochEvent = EventBase & {
  op: "epoch";
  params: { length_seconds: number; overlap: number; detrend: number | null };
};
export type RejectEpochsEvent = EventBase & {
  op: "reject_epochs";
  params: { indices: number[]; reason: "auto_ptp" | "manual" };
};
export type ExportEvent = EventBase & {
  op: "export";
  params: { kind: "epochs" | "raw"; path: string };
};

export type Event =
  | LoadEvent
  | DropChannelsEvent
  | SetMontageEvent
  | ResampleEvent
  | FilterEvent
  | MarkBadEvent
  | UnmarkBadEvent
  | FitIcaEvent
  | ExcludeIcaEvent
  | ApplyIcaEvent
  | InterpolateBadsEvent
  | SetReferenceEvent
  | EpochEvent
  | RejectEpochsEvent
  | ExportEvent;

export type EventInput = { op: string; params: Record<string, unknown> };

export type DetectorReason = "auto_power" | "auto_shape" | "auto_neighbors";

export type ChannelDetection = {
  channel: string;
  reasons: DetectorReason[];
  pot_z: number;
  shape_dev_db: number;
  neighbor_corr: number;
};

export type DetectBadResult = {
  detections: ChannelDetection[];
  threshold_pot_z: number;
  threshold_shape_db: number;
  threshold_neighbor_corr: number;
};

/** Detector result persisted in the session state, captured when the
 * detector was run (after filter, before interpolation). Shown on reopen
 * so the 'detected' table reflects the original run, not a recompute. */
export type BadDetectionResult = {
  detections: ChannelDetection[];
  threshold_pot_z: number;
  threshold_shape_db: number;
  threshold_neighbor_corr: number;
  ran_after_event: string | null;
  created_at: string;
};

export type TopomapMetric = "shape_dev" | "power_50hz" | "power_alpha" | "power_gamma";

export type TopomapPoint = { channel: string; x: number; y: number; value: number };

export type TopomapResponse = { metric: TopomapMetric; points: TopomapPoint[] };

export type ICAComponent = {
  index: number;
  label: string;
  prob: number;
  topo: number[];
  series: number[];
};

export type ICAFitResult = {
  n_components: number;
  method: string;
  components: ICAComponent[];
};

export type EpochsMatrix = {
  n_epochs: number;
  n_channels: number;
  channel_names: string[];
  ptp_matrix: number[][];
  ptp_max_per_epoch: number[];
  rejected_indices: number[];
  threshold_uv: number;
};

export type ExportResult = {
  fif_path: string;
  log_path: string;
  n_epochs: number;
  n_channels: number;
};

export type SessionSummary = {
  present: boolean;
  n_channels: number | null;
  sfreq: number | null;
  duration_s: number | null;
  n_events: number | null;
  n_bads: number;
  bads: string[];
  n_ica_excluded: number;
  ica_excluded: number[];
  dropped_external: boolean;
  resampled: boolean;
  filtered: boolean;
  ica_applied: boolean;
  interpolated: boolean;
  referenced: boolean;
  epoched: boolean;
  n_epochs_rejected: number;
};

export type BandPower = {
  band: string;
  d1_db: number | null;
  d2_db: number | null;
};

export type SnrCompare = {
  d1_db: number | null;
  d2_db: number | null;
  delta_db: number | null;
};

export type CompareResponse = {
  subject: string;
  d1: SessionState | null;
  d2: SessionState | null;
  diff_only_d1: string[];
  diff_only_d2: string[];
  diff_in_both: string[];
  summary_d1: SessionSummary;
  summary_d2: SessionSummary;
  band_power: BandPower[];
  snr: SnrCompare;
  psd_correlation: number | null;
  warnings: string[];
};

export type SubjectPair = {
  subject: string;
  d1_db: number;
  d2_db: number;
  diff_db: number;
};

export type SnrRetest = {
  metric: string;
  n: number;
  n_excluded_unprocessed: number;
  excluded_subjects: string[];
  pairs: SubjectPair[];
  mean_d1: number | null;
  mean_d2: number | null;
  mean_diff: number | null;
  sd_diff: number | null;
  t: number | null;
  p_value: number | null;
  dof: number | null;
  cohens_d: number | null;
  significant: boolean | null;
  icc: number | null;
  interpretation: string;
};

export type ConnCell = {
  metric: string;
  band: string;
  median_icc: number | null;
  frac_reliable: number | null;
  matrix_r: number | null;
};

export type ConnRetest = {
  n: number;
  n_excluded_unprocessed: number;
  excluded_subjects: string[];
  n_pending: number;
  pending_subjects: string[];
  n_edges: number | null;
  cells: ConnCell[];
  interpretation: string;
};

export type MstCell = {
  metric: string;
  band: string;
  feature: string;
  icc: number | null;
  mean_d1: number | null;
  mean_d2: number | null;
};

export type MstRetest = {
  n: number;
  n_pending: number;
  pending_subjects: string[];
  cells: MstCell[];
  interpretation: string;
};

export type ConnPrecomputeStarted = {
  started: boolean;
  total_sessions: number;
  already_cached: number;
  to_compute: number;
};

export type ConnProgress = {
  total_sessions: number;
  cached_sessions: number;
  done: boolean;
};

export type BatchStep = { op: string; params: Record<string, unknown> };

export type BatchRecipe = {
  steps: BatchStep[];
  auto_detect_bads: boolean;
  pause_threshold: number;
};

export type BatchSessionResult = {
  session_id: string;
  status: "done" | "needs_review" | "error";
  n_events_appended: number;
  n_bads_marked: number;
  bads_fraction: number;
  error: string | null;
};

export type BatchRunResult = { results: BatchSessionResult[] };

export type SetupSuggestions = {
  detected_montage: string | null;
  montage_already_applied: boolean;
  suggested_sfreq: number | null;
  sfreq_already_resampled: boolean;
  non_eeg_channels: string[];
  non_eeg_already_dropped: boolean;
};

export type SessionState = {
  id: SessionId;
  subject: string;
  session: "D1" | "D2";
  source_file: string;
  created_at: string;
  updated_at: string;
  events: Event[];
  snapshots: Record<string, string>[];
  metadata: SessionMetadata;
  bad_detection?: BadDetectionResult | null;
};
