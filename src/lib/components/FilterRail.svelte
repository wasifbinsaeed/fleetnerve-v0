<script lang="ts">
  import type { FailureAnalysisFilters, FilterOptions } from '$lib/api/failureAnalysis';
  import LineToggle from '$lib/components/LineToggle.svelte';
  import MultiSelectFilter from '$lib/components/MultiSelectFilter.svelte';

  export let options: FilterOptions;
  export let filters: FailureAnalysisFilters;
  export let onChange: (next: FailureAnalysisFilters) => void = () => {};

  const periodOptions = [30, 60, 90, 180, 365];

  function patch(partial: Partial<FailureAnalysisFilters>) {
    onChange({ ...filters, ...partial });
  }

  const asNumbers = (items: (string | number)[]) => items.map(Number);
  const asStrings = (items: (string | number)[]) => items.map(String);
</script>

<aside class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm lg:sticky lg:top-20">
  <div class="mb-4">
    <h2 class="text-sm font-semibold text-slate-950">Filters</h2>
    <p class="mt-1 text-xs text-slate-500">All values selected by default.</p>
  </div>

  <div class="space-y-4">
    <MultiSelectFilter label="Year" options={options.years} selected={filters.years} onChange={(next) => patch({ years: asNumbers(next) })} />
    <MultiSelectFilter label="Month" options={options.months} selected={filters.months} onChange={(next) => patch({ months: asNumbers(next) })} />
    <LineToggle lines={options.lines} selected={filters.lines} onChange={(next) => patch({ lines: next })} />
    <MultiSelectFilter label="Station" options={options.stations} selected={filters.stations} onChange={(next) => patch({ stations: asStrings(next) })} />
    <MultiSelectFilter label="WO Priority" options={options.wo_priorities} selected={filters.wo_priorities} onChange={(next) => patch({ wo_priorities: asNumbers(next) })} />
    <MultiSelectFilter label="Warranty Status" options={options.warranty_statuses} selected={filters.warranty_statuses} onChange={(next) => patch({ warranty_statuses: asStrings(next) })} />
    <MultiSelectFilter label="FRB Attribution" options={options.frb_attributions} selected={filters.frb_attributions} onChange={(next) => patch({ frb_attributions: asStrings(next) })} />

    <label class="block">
      <span class="text-xs font-medium text-slate-500">Period</span>
      <select
        class="mt-2 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100"
        value={filters.period_days}
        onchange={(event) => patch({ period_days: Number((event.currentTarget as HTMLSelectElement).value) })}
      >
        {#each periodOptions as period}
          <option value={period}>{period} days</option>
        {/each}
      </select>
    </label>
  </div>
</aside>
