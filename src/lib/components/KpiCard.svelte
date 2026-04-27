<script lang="ts">
  import type { Confidence } from '$lib/api/analytics';

  export let label: string;
  export let value: number | null;
  export let unit: string;
  export let confidence: Confidence;
  export let nullReason: string | null = null;
  export let onSelect: () => void = () => {};

  const badgeClass: Record<string, string> = {
    reliable: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
    partial: 'bg-amber-50 text-amber-700 ring-amber-200',
    low: 'bg-rose-50 text-rose-700 ring-rose-200',
    unavailable: 'bg-slate-100 text-slate-600 ring-slate-200'
  };

  $: displayValue =
    value === null || value === undefined
      ? 'Unavailable'
      : unit === 'ratio'
        ? `${(value * 100).toFixed(2)}%`
        : new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(value);

  $: displayUnit = unit === 'ratio' ? 'availability' : unit.replaceAll('_', ' ');
  $: displayConfidence = confidence === 'unavailable' ? 'low' : confidence;
</script>

<button
  type="button"
  onclick={onSelect}
  class="group flex min-h-40 w-full flex-col justify-between rounded-lg border border-slate-200 bg-white p-5 text-left shadow-sm transition hover:-translate-y-0.5 hover:border-emerald-300 hover:shadow-soft focus:outline-none focus:ring-2 focus:ring-emerald-500"
>
  <div class="flex items-start justify-between gap-3">
    <div>
      <p class="text-sm font-medium text-slate-500">{label}</p>
      <p class="mt-3 text-3xl font-semibold text-slate-950">{displayValue}</p>
    </div>
    <span class={`rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${badgeClass[displayConfidence] ?? badgeClass.low}`}>
      {displayConfidence}
    </span>
  </div>

  <div class="mt-5">
    <p class="text-sm text-slate-500">{displayUnit}</p>
    {#if nullReason}
      <p class="mt-1 line-clamp-2 text-xs text-slate-400">{nullReason}</p>
    {/if}
  </div>
</button>
