<script lang="ts">
  import type { Metric } from '$lib/api/failureAnalysis';
  import PartialWindowBanner from '$lib/components/PartialWindowBanner.svelte';

  export let metric: Metric;
  export let onSelect: (traceId: string) => void = () => {};

  const confidenceClass: Record<string, string> = {
    reliable: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
    partial: 'bg-amber-50 text-amber-700 ring-amber-200',
    low: 'bg-rose-50 text-rose-700 ring-rose-200',
    unavailable: 'bg-slate-100 text-slate-600 ring-slate-200'
  };

  $: displayValue = metric.value === null ? 'Not supplied' : new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(metric.value);
  $: unitLabel = metric.unit.replaceAll('_', ' ');
</script>

<button
  type="button"
  class="flex min-h-40 w-full flex-col justify-between rounded-lg border border-slate-200 bg-white p-5 text-left shadow-sm transition hover:border-emerald-300 hover:shadow-soft focus:outline-none focus:ring-2 focus:ring-emerald-500"
  onclick={() => onSelect(metric.trace_id)}
>
  <div class="flex items-start justify-between gap-3">
    <div>
      <div class="flex flex-wrap items-center gap-2">
        <p class="text-sm font-medium text-slate-500">{metric.label}</p>
        <span class="rounded-full bg-teal-50 px-2 py-0.5 text-[11px] font-semibold uppercase text-teal-700">OPS</span>
      </div>
      <p class="mt-3 text-3xl font-semibold text-slate-950">{displayValue}</p>
    </div>
    <span class={`rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${confidenceClass[metric.confidence]}`}>
      {metric.confidence}
    </span>
  </div>

  <div class="mt-5 space-y-2">
    {#if metric.display_warning === 'PARTIAL_WINDOW'}
      <PartialWindowBanner coverage={metric.window_coverage_pct ?? 0} />
    {/if}
    <p class="text-sm text-slate-500">{unitLabel}</p>
    {#if metric.missing_reason}
      <p class="line-clamp-2 text-xs text-slate-400">{metric.missing_reason}</p>
    {/if}
  </div>
</button>
