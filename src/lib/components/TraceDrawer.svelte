<script lang="ts">
  import type { Trace as AnalyticsTrace } from '$lib/api/analytics';
  import type { TraceShape } from '$lib/api/failureAnalysis';

  type TraceView = Partial<Omit<AnalyticsTrace, 'schema_version' | 'formula_version' | 'confidence'>> &
    Partial<Omit<TraceShape, 'schema_version' | 'formula_version'>> & {
      schema_version?: string | number;
      formula_version?: string;
      confidence?: string;
    };

  export let open: boolean;
  export let trace: TraceView | null;
  export let onClose: () => void = () => {};

  const confidenceClass: Record<string, string> = {
    reliable: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
    partial: 'bg-amber-50 text-amber-700 ring-amber-200',
    low: 'bg-rose-50 text-rose-700 ring-rose-200',
    unavailable: 'bg-slate-100 text-slate-600 ring-slate-200'
  };

  const formatValue = (value: unknown) => {
    if (value === null || value === undefined || value === '') return 'None';
    if (typeof value === 'object') return JSON.stringify(value, null, 2);
    return String(value);
  };

  $: traceTitle = trace?.metric ?? trace?.trace_id ?? 'No metric selected';
  $: confidence = trace?.confidence ?? 'reliable';
  $: includedRecords = trace?.included_records ?? trace?.input_wo_count ?? 0;
  $: excludedRecords = trace?.excluded_records ?? trace?.excluded_wonum_count ?? 0;
  $: variables = trace?.variables ?? trace?.calculation_inputs ?? {};
  $: exclusions = trace?.excluded_by_reason ?? [];
  $: calculatedAt = trace?.computed_at ?? trace?.calculated_at;
</script>

{#if open}
  <div class="fixed inset-0 z-40 bg-slate-950/30" aria-hidden="true"></div>
  <div
    class="fixed inset-y-0 right-0 z-50 flex w-full max-w-xl flex-col border-l border-slate-200 bg-white shadow-2xl"
    role="dialog"
    aria-modal="true"
    aria-label="Calculation trace"
  >
    <div class="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4">
      <div>
        <p class="text-sm font-medium text-slate-500">Calculation Trace</p>
        <h2 class="mt-1 text-xl font-semibold text-slate-950">{traceTitle}</h2>
      </div>
      <button
        type="button"
        class="rounded-md border border-slate-200 px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-emerald-500"
        onclick={onClose}
      >
        Close
      </button>
    </div>

    {#if trace}
      <div class="flex-1 overflow-y-auto px-5 py-5">
        <div class="mb-5 flex flex-wrap items-center gap-2">
          <span class={`rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${confidenceClass[confidence] ?? confidenceClass.reliable}`}>
            {confidence}
          </span>
          <span class="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-600">
            {trace.trace_id}
          </span>
          {#if trace.analytical_lens}
            <span class="rounded-full bg-teal-50 px-2.5 py-1 text-xs font-semibold uppercase text-teal-700">
              Lens: {trace.analytical_lens}
            </span>
          {/if}
        </div>

        <dl class="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
          <div>
            <dt class="text-xs font-medium text-slate-500">Input work orders</dt>
            <dd class="mt-1 text-lg font-semibold text-slate-950">{includedRecords}</dd>
          </div>
          <div>
            <dt class="text-xs font-medium text-slate-500">Excluded records</dt>
            <dd class="mt-1 text-lg font-semibold text-slate-950">{excludedRecords}</dd>
          </div>
          {#if trace.lens_inclusion_rule}
            <div class="col-span-2">
              <dt class="text-xs font-medium text-slate-500">Population rule</dt>
              <dd class="mt-1 text-sm text-slate-700">{trace.lens_inclusion_rule}</dd>
            </div>
          {/if}
          {#if trace.wo_dataset_version}
            <div>
              <dt class="text-xs font-medium text-slate-500">WO dataset</dt>
              <dd class="mt-1 break-all text-sm text-slate-700">{trace.wo_dataset_version}</dd>
            </div>
          {/if}
          {#if trace.asset_dataset_version}
            <div>
              <dt class="text-xs font-medium text-slate-500">Asset dataset</dt>
              <dd class="mt-1 break-all text-sm text-slate-700">{trace.asset_dataset_version}</dd>
            </div>
          {/if}
          {#if trace.system_mapping_version}
            <div>
              <dt class="text-xs font-medium text-slate-500">System mapping</dt>
              <dd class="mt-1 break-all text-sm text-slate-700">{trace.system_mapping_version}</dd>
            </div>
          {/if}
          {#if trace.operating_hours_version}
            <div>
              <dt class="text-xs font-medium text-slate-500">Operating hours</dt>
              <dd class="mt-1 break-all text-sm text-slate-700">{trace.operating_hours_version}</dd>
            </div>
          {/if}
        </dl>

        {#if trace.window_partial}
          <section class="mt-5 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
            PARTIAL WINDOW: {trace.window_coverage_pct}% coverage. PASS/FAIL evaluation is unavailable for this metric.
          </section>
        {/if}

        {#if trace.analytical_lens === 'rams'}
          <section class="mt-5 rounded-lg border border-sky-200 bg-sky-50 p-3 text-sm text-sky-900">
            {trace.exclusions_for_lens ?? 0} work orders excluded from RAMS because they lack BACS or CAMCO attribution.
          </section>
        {:else if trace.analytical_lens === 'operational'}
          <section class="mt-5 rounded-lg border border-slate-200 bg-white p-3 text-sm text-slate-700">
            Operational lens - all non-cancelled CM work orders are included.
          </section>
        {/if}

        <section class="mt-6">
          <h3 class="text-sm font-semibold text-slate-950">Variables</h3>
          <div class="mt-3 overflow-hidden rounded-lg border border-slate-200">
            {#each Object.entries(variables) as [key, value]}
              <div class="grid grid-cols-[11rem_minmax(0,1fr)] border-b border-slate-100 last:border-b-0">
                <div class="bg-slate-50 px-3 py-2 text-xs font-medium text-slate-500">{key}</div>
                <pre class="overflow-auto px-3 py-2 text-xs text-slate-700">{formatValue(value)}</pre>
              </div>
            {/each}
          </div>
        </section>

        <section class="mt-6">
          <h3 class="text-sm font-semibold text-slate-950">Included / Excluded Records</h3>
          <div class="mt-3 rounded-lg border border-slate-200">
            <div class="flex items-center justify-between border-b border-slate-100 px-3 py-2">
              <span class="text-sm text-slate-600">Included</span>
              <span class="text-sm font-semibold text-slate-950">{includedRecords}</span>
            </div>
            {#if exclusions.length > 0}
              {#each exclusions as item}
                <div class="flex items-center justify-between border-b border-slate-100 px-3 py-2 last:border-b-0">
                  <span class="text-sm text-slate-600">{item.reason}</span>
                  <span class="text-sm font-semibold text-slate-950">{item.count}</span>
                </div>
              {/each}
            {:else if trace.excluded_attribution_breakdown && Object.keys(trace.excluded_attribution_breakdown).length > 0}
              {#each Object.entries(trace.excluded_attribution_breakdown) as [reason, count]}
                <div class="flex items-center justify-between border-b border-slate-100 px-3 py-2 last:border-b-0">
                  <span class="text-sm text-slate-600">{reason}</span>
                  <span class="text-sm font-semibold text-slate-950">{count}</span>
                </div>
              {/each}
            {:else}
              <div class="px-3 py-2 text-sm text-slate-500">No exclusion reasons returned.</div>
            {/if}
          </div>
        </section>

        {#if trace.filter_state}
          <section class="mt-6">
            <h3 class="text-sm font-semibold text-slate-950">Filter State</h3>
            <pre class="mt-3 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">{formatValue(trace.filter_state)}</pre>
          </section>
        {/if}

        <section class="mt-6">
          <h3 class="text-sm font-semibold text-slate-950">Formula Reference</h3>
          {#if trace.formula_reference}
            <p class="mt-2 rounded-lg border border-slate-200 bg-white p-3 text-sm leading-6 text-slate-700">
              {trace.formula_reference}
            </p>
          {/if}
          <p class="mt-2 text-xs text-slate-500">
            {trace.formula_version} · schema {trace.schema_version} {calculatedAt ? `· computed ${new Date(calculatedAt).toLocaleString()}` : ''}
          </p>
        </section>

        {#if trace.null_reason}
          <section class="mt-6 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
            {trace.null_reason}
          </section>
        {/if}
      </div>
    {:else}
      <div class="flex flex-1 items-center justify-center text-sm text-slate-500">
        Select a KPI to view its backend trace.
      </div>
    {/if}
  </div>
{/if}
