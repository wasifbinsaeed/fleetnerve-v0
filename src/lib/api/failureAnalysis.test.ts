import { describe, expect, it } from 'vitest';
import { createFailureAnalysisAdapter, defaultFailureFilters } from './failureAnalysis';

describe('FailureAnalysisAdapter', () => {
  it('returns a contract-shaped response from the mock adapter', async () => {
    const adapter = createFailureAnalysisAdapter('mock');
    const response = await adapter.getFailureAnalysis(defaultFailureFilters);

    expect(response.filter_echo).toEqual(defaultFailureFilters);
    expect(response.kpis.map((metric) => metric.id)).toEqual(['total_wo', 'mttr_avg', 'mrt_avg', 'mtbf']);
    expect(response.tabs.map((tab) => tab.id)).toEqual(['failure_patterns', 'repair_performance', 'pm_effectiveness', 'spares']);
    expect(Object.keys(response.panels)).toEqual([
      'top_failing_assets',
      'repetitive_failures',
      'open_cm_work_orders',
      'train_delay_correlation',
      'pm_due',
      'pm_compliance',
      'spare_parts_risk'
    ]);
    expect(response.traces.trace_total_wo.analytical_lens).toBe('operational');
    expect(response.traces.trace_total_wo.exclusions_for_lens).toBe(0);
    expect(response.missing_data_items[0].remediation).toContain('Missing Data module');
  });

  it('fails loudly when the live adapter is selected before R2 ships the endpoint', async () => {
    const adapter = createFailureAnalysisAdapter('live');

    await expect(adapter.getFailureAnalysis(defaultFailureFilters)).rejects.toThrow(
      'Live Failure Analysis adapter is not implemented yet'
    );
  });
});
