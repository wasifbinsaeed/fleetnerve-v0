export type Confidence = 'reliable' | 'partial' | 'low' | 'unavailable';

export type DashboardFilters = {
  dataset_version: string;
  asset_dataset_version: string;
  year: string;
  month: string;
  system: string;
};

export type Period = {
  start: string;
  end: string;
};

export type Scope = {
  level: string;
  system?: string | null;
  subsystem?: string | null;
  asset_tag?: string | null;
};

export type ExclusionCount = {
  reason: string;
  count: number;
};

export type Trace = {
  trace_id: string;
  metric: string;
  value: number | null;
  unit: string | null;
  confidence: Confidence;
  period: Period;
  scope: Scope;
  variables: Record<string, unknown>;
  included_records: number;
  excluded_records: number;
  excluded_by_reason: ExclusionCount[];
  formula_reference: string;
  schema_version: string;
  formula_version: string;
  wo_dataset_version: string;
  asset_dataset_version: string;
  null_reason?: string | null;
  computed_at: string;
};

export type KpiResult = {
  trace_id: string;
  value: number | null;
  unit: string;
  confidence: Confidence;
  null_reason?: string | null;
  [key: string]: unknown;
};

export type KpiSummary = {
  mtbf: KpiResult;
  mttr: KpiResult;
  availability: KpiResult;
  lambda: KpiResult;
};

export type KpiSummaryResponse = {
  result: KpiSummary;
  traces: Trace[];
};

export type ParetoEntry = {
  system: string;
  cm_failure_count: number;
  delay_hours: number;
};

export type ParetoResponse = {
  result: {
    trace_id: string;
    entries: ParetoEntry[];
  };
  trace: Trace;
};

export type TrendBucket = {
  year: number;
  month: number;
  cm_count: number;
  pm_count: number;
};

export type TrendResponse = {
  result: {
    trace_id: string;
    buckets: TrendBucket[];
  };
  trace: Trace;
};

const API_ROOT = '';

function toQuery(filters: DashboardFilters, extra?: Record<string, string | number | undefined>) {
  const params = new URLSearchParams();
  params.set('dataset_version', filters.dataset_version.trim());
  params.set('asset_dataset_version', filters.asset_dataset_version.trim());

  if (filters.year) params.set('year', filters.year);
  if (filters.month) params.set('month', filters.month);
  if (filters.system.trim()) params.set('system', filters.system.trim());

  for (const [key, value] of Object.entries(extra ?? {})) {
    if (value !== undefined && value !== '') params.set(key, String(value));
  }

  return params.toString();
}

async function requestJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method: 'GET',
    headers: {
      Accept: 'application/json'
    },
    signal
  });

  if (!response.ok) {
    let detail = `Request failed with status ${response.status}`;
    try {
      const body = await response.json();
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      detail = response.statusText || detail;
    }
    throw new Error(detail);
  }

  return response.json() as Promise<T>;
}

export function hasRequiredFilters(filters: DashboardFilters) {
  return Boolean(filters.dataset_version.trim() && filters.asset_dataset_version.trim());
}

export function getKpiSummary(filters: DashboardFilters, signal?: AbortSignal) {
  return requestJson<KpiSummaryResponse>(`${API_ROOT}/api/kpi-summary?${toQuery(filters)}`, signal);
}

export function getPareto(filters: DashboardFilters, signal?: AbortSignal) {
  return requestJson<ParetoResponse>(`${API_ROOT}/api/pareto?${toQuery(filters, { limit: 8 })}`, signal);
}

export function getTrend(filters: DashboardFilters, signal?: AbortSignal) {
  return requestJson<TrendResponse>(`${API_ROOT}/api/trend?${toQuery(filters)}`, signal);
}
