<script lang="ts">
  import type { Trace } from '$lib/api/analytics';

  export let open: boolean;
  export let trace: Trace | null;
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
        <h2 class="mt-1 text-xl font-semibold text-slate-950">{trace?.metric ?? 'No metric selected'}</h2>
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
          <span class={`rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${confidenceClass[trace.confidence] ?? confidenceClass.unavailable}`}>
            {trace.confidence}
          </span>
          <span class="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-600">
            {trace.trace_id}
          </span>
        </div>

        <dl class="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
          <div>
            <dt class="text-xs font-medium text-slate-500">Included records</dt>
            <dd class="mt-1 text-lg font-semibold text-slate-950">{trace.included_records}</dd>
          </div>
          <div>
            <dt class="text-xs font-medium text-slate-500">Excluded records</dt>
            <dd class="mt-1 text-lg font-semibold text-slate-950">{trace.excluded_records}</dd>
          </div>
          <div>
            <dt class="text-xs font-medium text-slate-500">WO dataset</dt>
            <dd class="mt-1 break-all text-sm text-slate-700">{trace.wo_dataset_version}</dd>
          </div>
          <div>
            <dt class="text-xs font-medium text-slate-500">Asset dataset</dt>
            <dd class="mt-1 break-all text-sm text-slate-700">{trace.asset_dataset_version}</dd>
          </div>
        </dl>

        <section class="mt-6">
          <h3 class="text-sm font-semibold text-slate-950">Variables</h3>
          <div class="mt-3 overflow-hidden rounded-lg border border-slate-200">
            {#each Object.entries(trace.variables) as [key, value]}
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
              <span class="text-sm font-semibold text-slate-950">{trace.included_records}</span>
            </div>
            {#if trace.excluded_by_reason.length > 0}
              {#each trace.excluded_by_reason as item}
                <div class="flex items-center justify-between border-b border-slate-100 px-3 py-2 last:border-b-0">
                  <span class="text-sm text-slate-600">{item.reason}</span>
                  <span class="text-sm font-semibold text-slate-950">{item.count}</span>
                </div>
              {/each}
            {:else}
              <div class="px-3 py-2 text-sm text-slate-500">No exclusion reasons returned.</div>
            {/if}
          </div>
        </section>

        <section class="mt-6">
          <h3 class="text-sm font-semibold text-slate-950">Formula Reference</h3>
          <p class="mt-2 rounded-lg border border-slate-200 bg-white p-3 text-sm leading-6 text-slate-700">
            {trace.formula_reference}
          </p>
          <p class="mt-2 text-xs text-slate-500">
            {trace.formula_version} · schema {trace.schema_version} · computed {new Date(trace.computed_at).toLocaleString()}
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
