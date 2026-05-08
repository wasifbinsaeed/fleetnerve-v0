export type UserRole = 'Admin' | 'RAMS Engineer' | 'Maintainer' | 'Leadership' | 'Viewer';

export type Lens = 'operational' | 'rams' | 'raw';
export type Confidence = 'reliable' | 'partial' | 'low' | 'unavailable';
export type TrendIndicator = 'up' | 'down' | 'flat';

export type FilterOptions = {
  years: number[];
  months: number[];
  lines: string[];
  stations: string[];
  wo_priorities: number[];
  warranty_statuses: string[];
  frb_attributions: string[];
};

export type FailureAnalysisFilters = {
  years: number[];
  months: number[];
  lines: string[];
  stations: string[];
  wo_priorities: number[];
  warranty_statuses: string[];
  frb_attributions: string[];
  period_days: number;
};

export type FilterEcho = FailureAnalysisFilters;

export type Metric = {
  id: string;
  label: string;
  value: number | null;
  unit: string;
  lens: Lens;
  confidence: Confidence;
  window_partial?: boolean;
  window_coverage_pct?: number;
  missing_reason?: string;
  trace_id: string;
  pass_fail_status?: 'pass' | 'fail' | 'unavailable' | null;
  display_warning?: 'PARTIAL_WINDOW' | null;
};

export type PanelData = {
  panel_id: string;
  title: string;
  one_line_purpose: string;
  trend_indicator: TrendIndicator;
  period_days: number;
  drill_down_url: string;
  trace_id: string;
  data: {
    columns?: string[];
    rows?: Record<string, string | number | null>[];
    summary?: Record<string, string | number | null>;
  };
  missing_data?: {
    reason: string;
    affected_entity: string;
    link_to_missing_data_module: string;
  };
};

export type FailureTab = {
  id: string;
  label: string;
  panels: string[];
};

export type TraceShape = {
  trace_id: string;
  analytical_lens: Lens;
  lens_inclusion_rule: string;
  line_filter: Record<string, boolean>;
  filter_state: FilterEcho;
  input_wo_count: number;
  excluded_wonum_count: number;
  excluded_attribution_breakdown: Record<string, number>;
  exclusions_for_lens: number;
  window_partial: boolean;
  window_coverage_pct: number;
  schema_version: number;
  formula_version: 'v1' | 'v2';
  system_mapping_version: string;
  operating_hours_version: string;
  calculated_at: string;
  calculation_inputs: Record<string, unknown>;
  calculation_intermediates: Record<string, unknown>;
};

export type DqItem = {
  type:
    | 'unmapped_pg_og_pair'
    | 'ccline_location_mismatch'
    | 'ccreliability_unknown_value'
    | 'rams_target_missing'
    | 'n_assets_missing'
    | string;
  severity: 'warning' | 'info';
  count: number;
  details: Record<string, unknown>[];
  remediation: string;
};

export type FailureAnalysisResponse = {
  filter_echo: FilterEcho;
  as_of: string;
  kpis: Metric[];
  tabs: FailureTab[];
  panels: Record<string, PanelData>;
  traces: Record<string, TraceShape>;
  missing_data_items: DqItem[];
};

export type FailureAnalysisAdapter = {
  getFailureAnalysis(filters: FailureAnalysisFilters): Promise<FailureAnalysisResponse>;
};

const mockFilterOptions: FilterOptions = {
  years: [2026, 2025],
  months: [1, 2, 3, 4, 5],
  lines: ['L1', 'L2'],
  stations: ['1A1', '1A2', '1B1', '1C1', '2A1', '2A3', '2C4', '2E2'],
  wo_priorities: [1, 2, 3],
  warranty_statuses: ['External Factor', 'No Warranty', 'Under Warranty'],
  frb_attributions: ['1. BACS', '2. CAMCO', '3. Under Investigation', 'External Factors']
};

export const defaultFailureFilters: FailureAnalysisFilters = {
  years: [...mockFilterOptions.years],
  months: [...mockFilterOptions.months],
  lines: [...mockFilterOptions.lines],
  stations: [...mockFilterOptions.stations],
  wo_priorities: [...mockFilterOptions.wo_priorities],
  warranty_statuses: [...mockFilterOptions.warranty_statuses],
  frb_attributions: [...mockFilterOptions.frb_attributions],
  period_days: 90
};

const tabs: FailureTab[] = [
  { id: 'failure_patterns', label: 'Failure Patterns', panels: ['top_failing_assets', 'repetitive_failures'] },
  { id: 'repair_performance', label: 'Repair Performance', panels: ['open_cm_work_orders', 'train_delay_correlation'] },
  { id: 'pm_effectiveness', label: 'PM Effectiveness', panels: ['pm_due', 'pm_compliance'] },
  { id: 'spares', label: 'Spares', panels: ['spare_parts_risk'] }
];

function sleep(ms = 220) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function filterFactor(filters: FailureAnalysisFilters) {
  const lineFactor = filters.lines.length / Math.max(1, mockFilterOptions.lines.length);
  const stationFactor = filters.stations.length / Math.max(1, mockFilterOptions.stations.length);
  const priorityFactor = filters.wo_priorities.length / Math.max(1, mockFilterOptions.wo_priorities.length);
  const periodFactor = filters.period_days / 90;
  return Math.max(0.12, lineFactor * stationFactor * priorityFactor * periodFactor);
}

function round(value: number, digits = 1) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function makeTrace(traceId: string, filters: FailureAnalysisFilters, inputWoCount: number, windowPartial = false): TraceShape {
  return {
    trace_id: traceId,
    analytical_lens: 'operational',
    lens_inclusion_rule: 'All non-cancelled CM work orders',
    line_filter: Object.fromEntries(mockFilterOptions.lines.map((line) => [line, filters.lines.includes(line)])),
    filter_state: filters,
    input_wo_count: inputWoCount,
    excluded_wonum_count: 0,
    excluded_attribution_breakdown: {},
    exclusions_for_lens: 0,
    window_partial: windowPartial,
    window_coverage_pct: windowPartial ? 72 : 100,
    schema_version: 1,
    formula_version: 'v1',
    system_mapping_version: 'sysmap_20260504120000',
    operating_hours_version: 'ophours_20260504120000',
    calculated_at: new Date().toISOString(),
    calculation_inputs: {
      period_days: filters.period_days,
      included_lines: filters.lines,
      station_count: filters.stations.length,
      wo_priority_count: filters.wo_priorities.length
    },
    calculation_intermediates: {
      population_rule: 'Cancelled work orders removed before aggregation',
      attribution_treatment: 'Fault attribution is a display filter only in Failure Analysis'
    }
  };
}

function panel(
  panelId: string,
  title: string,
  oneLinePurpose: string,
  trendIndicator: TrendIndicator,
  periodDays: number,
  rows: Record<string, string | number | null>[],
  missingData?: PanelData['missing_data']
): PanelData {
  return {
    panel_id: panelId,
    title,
    one_line_purpose: oneLinePurpose,
    trend_indicator: trendIndicator,
    period_days: periodDays,
    drill_down_url: `/failures/${panelId}`,
    trace_id: `trace_${panelId}`,
    data: {
      columns: Object.keys(rows[0] ?? {}),
      rows
    },
    missing_data: missingData
  };
}

export async function getFailureAnalysisFilterOptions() {
  await sleep(140);
  return mockFilterOptions;
}

class MockFailureAnalysisAdapter implements FailureAnalysisAdapter {
  async getFailureAnalysis(filters: FailureAnalysisFilters): Promise<FailureAnalysisResponse> {
    await sleep();
    const factor = filterFactor(filters);
    const totalWo = Math.max(1, Math.round(259 * factor));
    const partial = filters.period_days === 365 && filters.months.length < 12;
    const mttr = round(344.52 / Math.max(0.6, factor), 2);
    const mrt = round(101.69 / Math.max(0.65, factor), 2);
    const mtbf = round(42.16 * Math.max(0.72, factor), 2);

    const kpis: Metric[] = [
      { id: 'total_wo', label: 'Total WO', value: totalWo, unit: 'count', lens: 'operational', confidence: 'reliable', trace_id: 'trace_total_wo' },
      { id: 'mttr_avg', label: 'MTTR AVG', value: mttr, unit: 'hours', lens: 'operational', confidence: 'partial', trace_id: 'trace_mttr_avg' },
      { id: 'mrt_avg', label: 'MRT AVG', value: mrt, unit: 'hours', lens: 'operational', confidence: 'partial', trace_id: 'trace_mrt_avg' },
      {
        id: 'mtbf',
        label: 'MTBF',
        value: mtbf,
        unit: 'hours',
        lens: 'operational',
        confidence: partial ? 'partial' : 'reliable',
        window_partial: partial,
        window_coverage_pct: partial ? 72 : 100,
        trace_id: 'trace_mtbf',
        pass_fail_status: partial ? 'unavailable' : null,
        display_warning: partial ? 'PARTIAL_WINDOW' : null
      }
    ];

    const panels: Record<string, PanelData> = {
      top_failing_assets: panel('top_failing_assets', 'Top Failing Assets', 'Assets generating the highest corrective workload.', 'up', filters.period_days, [
        { asset: 'SIG - Point Machine', station: '2A3', line: 'L2', work_orders: Math.round(31 * factor), mttr_hours: round(18.4 / Math.max(0.7, factor)) },
        { asset: 'PSD - Platform Door Controller', station: '1C1', line: 'L1', work_orders: Math.round(24 * factor), mttr_hours: round(11.2 / Math.max(0.7, factor)) },
        { asset: 'RST - Bogie Suspension', station: '1A2', line: 'L1', work_orders: Math.round(18 * factor), mttr_hours: round(9.6 / Math.max(0.7, factor)) }
      ]),
      repetitive_failures: panel('repetitive_failures', 'Repetitive Failures', 'Repeated CM events on the same equipment family.', 'flat', filters.period_days, [
        { system: 'SIG', pattern: 'Point machine repeated loss of detection', repeats: Math.round(12 * factor), latest_station: '2A3' },
        { system: 'PSD', pattern: 'Door controller intermittent fault', repeats: Math.round(9 * factor), latest_station: '1C1' }
      ]),
      open_cm_work_orders: panel('open_cm_work_orders', 'Open CM Work Orders', 'Open corrective work currently waiting on action.', 'down', filters.period_days, [
        { wonum: 'WO-240188', priority: 1, station: '2A3', age_days: 7, owner: 'SIGCOOR1' },
        { wonum: 'WO-240203', priority: 2, station: '1B1', age_days: 4, owner: 'RSTCOOR1' }
      ]),
      train_delay_correlation: panel('train_delay_correlation', 'Train Delay Correlation', 'Corrective failures correlated with train-delay impact.', 'up', filters.period_days, [
        { system: 'SIG', delay_hours: round(18.5 * factor), work_orders: Math.round(14 * factor), reliability_class: 'SERVICE AFFECTING - DELAY' },
        { system: 'PSD', delay_hours: round(9.3 * factor), work_orders: Math.round(8 * factor), reliability_class: 'SERVICE AFFECTING - NO DELAY' }
      ]),
      pm_due: panel('pm_due', 'PM Due', 'Preventive maintenance due in the selected period.', 'flat', filters.period_days, [
        { system: 'SIG', due_count: Math.round(42 * factor), overdue_count: Math.round(5 * factor), next_due: '2026-05-14' },
        { system: 'RST', due_count: Math.round(31 * factor), overdue_count: Math.round(3 * factor), next_due: '2026-05-16' }
      ]),
      pm_compliance: panel('pm_compliance', 'PM Compliance', 'Preventive maintenance completion against expected schedule.', 'down', filters.period_days, [
        { system: 'SIG', compliance_pct: 91, missed_tasks: Math.round(4 * factor) },
        { system: 'RST', compliance_pct: 88, missed_tasks: Math.round(6 * factor) }
      ]),
      spare_parts_risk: panel(
        'spare_parts_risk',
        'Spare Parts Risk',
        'Failure patterns with material consumption risk.',
        'up',
        filters.period_days,
        [{ part: 'Point machine detector kit', item_qty: null, related_failures: Math.round(17 * factor), risk: 'Target not yet supplied' }],
        {
          reason: 'Spare consumption target not yet supplied.',
          affected_entity: 'spare_consumption_target',
          link_to_missing_data_module: '/missing-data?item=spare_consumption_target'
        }
      )
    };

    const traceIds = [...kpis.map((item) => item.trace_id), ...Object.values(panels).map((item) => item.trace_id)];
    const traces = Object.fromEntries(traceIds.map((traceId) => [traceId, makeTrace(traceId, filters, totalWo, traceId === 'trace_mtbf' && partial)]));

    return {
      filter_echo: filters,
      as_of: new Date().toISOString(),
      kpis,
      tabs,
      panels,
      traces,
      missing_data_items: [
        {
          type: 'rams_target_missing',
          severity: 'info',
          count: 1,
          details: [{ entity: 'spare_consumption_target' }],
          remediation: 'Admin should add the missing target in the Missing Data module.'
        }
      ]
    };
  }
}

class LiveFailureAnalysisAdapter implements FailureAnalysisAdapter {
  async getFailureAnalysis(_filters: FailureAnalysisFilters): Promise<FailureAnalysisResponse> {
    throw new Error('Live Failure Analysis adapter is not implemented yet. Use VITE_FA_ADAPTER=mock until R2 ships /api/failure-analysis.');
  }
}

export function createFailureAnalysisAdapter(mode: 'mock' | 'live' = 'mock'): FailureAnalysisAdapter {
  return mode === 'live' ? new LiveFailureAnalysisAdapter() : new MockFailureAnalysisAdapter();
}

export const failureAnalysisAdapter: FailureAnalysisAdapter = createFailureAnalysisAdapter(
  import.meta.env.VITE_FA_ADAPTER === 'live' ? 'live' : 'mock'
);

export function getFailureAnalysis(filters: FailureAnalysisFilters) {
  return failureAnalysisAdapter.getFailureAnalysis(filters);
}
