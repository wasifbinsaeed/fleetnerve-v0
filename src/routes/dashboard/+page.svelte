<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import KpiCard from '$lib/components/KpiCard.svelte';
  import ChartTrend from '$lib/components/ChartTrend.svelte';
  import ParetoChart from '$lib/components/ParetoChart.svelte';
  import TraceDrawer from '$lib/components/TraceDrawer.svelte';
  import {
    getKpiSummary,
    getPareto,
    getTrend,
    hasRequiredFilters,
    type DashboardFilters,
    type KpiSummary,
    type ParetoEntry,
    type Trace,
    type TrendBucket
  } from '$lib/api/analytics';
  import { filters } from '$lib/stores/filters';

  export let data: {
    initialFilters: DashboardFilters;
  };

  let loading = false;
  let error = '';
  let kpis: KpiSummary | null = null;
  let traces: Trace[] = [];
  let paretoEntries: ParetoEntry[] = [];
  let trendBuckets: TrendBucket[] = [];
  let selectedTrace: Trace | null = null;
  let drawerOpen = false;
  let mounted = false;
  let controller: AbortController | null = null;

  const years = Array.from({ length: 12 }, (_, index) => String(new Date().getFullYear() - index));
  const months = Array.from({ length: 12 }, (_, index) => String(index + 1));

  const kpiMeta = [
    { key: 'mtbf', label: 'MTBF' },
    { key: 'mttr', label: 'MTTR' },
    { key: 'availability', label: 'Availability' },
    { key: 'lambda', label: 'Lambda' }
  ] as const;

  $: currentFilters = $filters;
  $: canFetch = hasRequiredFilters(currentFilters);

  function findTrace(traceId: string | undefined) {
    return traces.find((trace) => trace.trace_id === traceId) ?? null;
  }

  function openTrace(traceId: string | undefined) {
    selectedTrace = findTrace(traceId);
    drawerOpen = true;
  }

  function inputValue(event: Event) {
    return (event.currentTarget as HTMLInputElement).value;
  }

  async function reload(nextFilters: DashboardFilters) {
    controller?.abort();
    error = '';

    if (!hasRequiredFilters(nextFilters)) {
      loading = false;
      kpis = null;
      traces = [];
      paretoEntries = [];
      trendBuckets = [];
      return;
    }

    controller = new AbortController();
    loading = true;

    try {
      const [kpiResponse, paretoResponse, trendResponse] = await Promise.all([
        getKpiSummary(nextFilters, controller.signal),
        getPareto(nextFilters, controller.signal),
        getTrend(nextFilters, controller.signal)
      ]);

      kpis = kpiResponse.result;
      traces = [...kpiResponse.traces, paretoResponse.trace, trendResponse.trace];
      paretoEntries = paretoResponse.result.entries;
      trendBuckets = trendResponse.result.buckets;

      if (selectedTrace) selectedTrace = findTrace(selectedTrace.trace_id);
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return;
      error = err instanceof Error ? err.message : 'Analytics data could not be loaded.';
      kpis = null;
      traces = [];
      paretoEntries = [];
      trendBuckets = [];
    } finally {
      loading = false;
    }
  }

  onMount(() => {
    filters.set(data.initialFilters);
    mounted = true;
  });

  const unsubscribe = filters.subscribe((nextFilters) => {
    if (!mounted) return;
    reload(nextFilters);
  });

  onDestroy(() => {
    unsubscribe();
    controller?.abort();
  });
</script>

<svelte:head>
  <title>FleetNerve Analytics Dashboard</title>
</svelte:head>

<div class="mx-auto max-w-7xl">
  <div class="mb-6 flex flex-col justify-between gap-4 xl:flex-row xl:items-end">
    <div>
      <p class="text-sm font-medium text-emerald-700">Analytics Dashboard</p>
      <h1 class="mt-1 text-2xl font-semibold text-slate-950 sm:text-3xl">Reliability performance</h1>
    </div>

    <form class="grid gap-3 rounded-lg border border-slate-200 bg-white p-3 shadow-sm sm:grid-cols-2 xl:grid-cols-5" aria-label="Analytics filters">
      <label class="block">
        <span class="text-xs font-medium text-slate-600">Dataset version</span>
        <input
          class="mt-1 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100"
          required
          value={$filters.dataset_version}
          oninput={(event) => filters.patch({ dataset_version: inputValue(event) })}
          placeholder="YYYYMMDDHHMMSS_hash"
        />
      </label>

      <label class="block">
        <span class="text-xs font-medium text-slate-600">Asset dataset</span>
        <input
          class="mt-1 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100"
          required
          value={$filters.asset_dataset_version}
          oninput={(event) => filters.patch({ asset_dataset_version: inputValue(event) })}
          placeholder="YYYYMMDDHHMMSS_hash"
        />
      </label>

      <label class="block">
        <span class="text-xs font-medium text-slate-600">Year</span>
        <select
          class="mt-1 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100"
          value={$filters.year}
          onchange={(event) => filters.patch({ year: inputValue(event) })}
        >
          <option value="">Trailing 90 days</option>
          {#each years as year}
            <option value={year}>{year}</option>
          {/each}
        </select>
      </label>

      <label class="block">
        <span class="text-xs font-medium text-slate-600">Month</span>
        <select
          class="mt-1 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100 disabled:bg-slate-100"
          value={$filters.month}
          onchange={(event) => filters.patch({ month: inputValue(event) })}
          disabled={!$filters.year}
        >
          <option value="">All months</option>
          {#each months as month}
            <option value={month}>{month.padStart(2, '0')}</option>
          {/each}
        </select>
      </label>

      <label class="block">
        <span class="text-xs font-medium text-slate-600">System</span>
        <input
          class="mt-1 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100"
          value={$filters.system}
          oninput={(event) => filters.patch({ system: inputValue(event) })}
          placeholder="Fleet"
        />
      </label>
    </form>
  </div>

  {#if !canFetch}
    <section class="mb-6 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
      Enter work-order and asset dataset versions to load audited analytics.
    </section>
  {/if}

  {#if error}
    <section class="mb-6 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
      {error}
    </section>
  {/if}

  <section class="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
    {#if loading && !kpis}
      {#each Array(4) as _}
        <div class="min-h-40 animate-pulse rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
          <div class="h-4 w-24 rounded bg-slate-100"></div>
          <div class="mt-5 h-9 w-32 rounded bg-slate-100"></div>
          <div class="mt-10 h-4 w-20 rounded bg-slate-100"></div>
        </div>
      {/each}
    {:else if kpis}
      {#each kpiMeta as item}
        <KpiCard
          label={item.label}
          value={kpis[item.key].value}
          unit={kpis[item.key].unit}
          confidence={kpis[item.key].confidence}
          nullReason={kpis[item.key].null_reason}
          onSelect={() => openTrace(kpis?.[item.key].trace_id)}
        />
      {/each}
    {:else}
      {#each kpiMeta as item}
        <div class="flex min-h-40 rounded-lg border border-dashed border-slate-200 bg-white p-5 text-sm text-slate-500">
          {item.label} will appear after filters are set.
        </div>
      {/each}
    {/if}
  </section>

  <section class="mt-6 grid gap-6 xl:grid-cols-[minmax(0,1.35fr)_minmax(360px,0.65fr)]">
    <ChartTrend buckets={trendBuckets} loading={loading && trendBuckets.length === 0} />
    <ParetoChart entries={paretoEntries} loading={loading && paretoEntries.length === 0} />
  </section>
</div>

<TraceDrawer open={drawerOpen} trace={selectedTrace} onClose={() => (drawerOpen = false)} />
