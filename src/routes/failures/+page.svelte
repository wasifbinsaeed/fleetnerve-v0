<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import AppShell from '$lib/components/AppShell.svelte';
  import FilterRail from '$lib/components/FilterRail.svelte';
  import MetricTile from '$lib/components/MetricTile.svelte';
  import ModuleTabs from '$lib/components/ModuleTabs.svelte';
  import PanelCard from '$lib/components/PanelCard.svelte';
  import TraceDrawer from '$lib/components/TraceDrawer.svelte';
  import {
    defaultFailureFilters,
    failureAnalysisAdapter,
    getFailureAnalysisFilterOptions,
    type FailureAnalysisFilters,
    type FailureAnalysisResponse,
    type FilterOptions,
    type TraceShape
  } from '$lib/api/failureAnalysis';

  let options: FilterOptions | null = null;
  let filters: FailureAnalysisFilters = { ...defaultFailureFilters };
  let response: FailureAnalysisResponse | null = null;
  let loading = true;
  let error = '';
  let activeTab = 'failure_patterns';
  let drawerOpen = false;
  let selectedTrace: TraceShape | null = null;
  let reloadToken = 0;

  async function loadOptions() {
    options = await getFailureAnalysisFilterOptions();
    filters = {
      ...filters,
      years: [...options.years],
      months: [...options.months],
      lines: [...options.lines],
      stations: [...options.stations],
      wo_priorities: [...options.wo_priorities],
      warranty_statuses: [...options.warranty_statuses],
      frb_attributions: [...options.frb_attributions]
    };
  }

  async function reload(nextFilters: FailureAnalysisFilters) {
    const token = ++reloadToken;
    loading = true;
    error = '';
    try {
      const next = await failureAnalysisAdapter.getFailureAnalysis(nextFilters);
      if (token !== reloadToken) return;
      response = next;
      if (!next.tabs.some((tab) => tab.id === activeTab)) activeTab = next.tabs[0]?.id ?? '';
      if (selectedTrace) selectedTrace = next.traces[selectedTrace.trace_id] ?? selectedTrace;
    } catch (err) {
      if (token !== reloadToken) return;
      error = err instanceof Error ? err.message : 'Failure Analysis data could not be loaded.';
      response = null;
    } finally {
      if (token === reloadToken) loading = false;
    }
  }

  function updateFilters(next: FailureAnalysisFilters) {
    filters = next;
    reload(filters);
  }

  function openTrace(traceId: string) {
    selectedTrace = response?.traces[traceId] ?? null;
    drawerOpen = true;
  }

  onMount(async () => {
    try {
      await loadOptions();
      await reload(filters);
    } catch (err) {
      error = err instanceof Error ? err.message : 'Failure Analysis could not be initialised.';
      loading = false;
    }
  });

  onDestroy(() => {
    reloadToken += 1;
  });

  $: currentTab = response?.tabs.find((tab) => tab.id === activeTab) ?? response?.tabs[0];
</script>

<svelte:head>
  <title>Failures | FleetNerve</title>
</svelte:head>

<AppShell>
  <div class="mx-auto max-w-[1500px]">
    <div class="mb-6 flex flex-col justify-between gap-4 xl:flex-row xl:items-end">
      <div>
        <p class="text-sm font-medium text-emerald-700">Failure Analysis</p>
        <h1 class="mt-1 text-2xl font-semibold text-slate-950 sm:text-3xl">Failures</h1>
        <p class="mt-2 max-w-3xl text-sm leading-6 text-slate-600">
          Operational lens: all non-cancelled corrective work orders are included. FRB Attribution is a filter only.
        </p>
      </div>
      {#if response}
        <p class="text-sm text-slate-500">Updated {new Date(response.as_of).toLocaleString()}</p>
      {/if}
    </div>

    {#if error}
      <section class="mb-6 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
        {error}
      </section>
    {/if}

    <div class="grid gap-6 lg:grid-cols-[280px_minmax(0,1fr)]">
      {#if options}
        <FilterRail {options} {filters} onChange={updateFilters} />
      {:else}
        <div class="h-[720px] animate-pulse rounded-lg bg-slate-200"></div>
      {/if}

      <section class="min-w-0 space-y-6">
        <div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {#if loading && !response}
            {#each Array(4) as _}
              <div class="min-h-40 animate-pulse rounded-lg border border-slate-200 bg-white p-5 shadow-sm"></div>
            {/each}
          {:else if response}
            {#each response.kpis as metric}
              <MetricTile {metric} onSelect={openTrace} />
            {/each}
          {/if}
        </div>

        {#if response?.missing_data_items.length}
          <section class="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            {response.missing_data_items.length} missing-data item requires attention.
            <a class="font-semibold underline" href="/missing-data">Open Missing Data</a>
          </section>
        {/if}

        {#if response}
          <ModuleTabs tabs={response.tabs} activeTab={currentTab?.id ?? activeTab} onChange={(tabId) => (activeTab = tabId)} />

          <div class="grid gap-5">
            {#each currentTab?.panels ?? [] as panelId}
              {#if response.panels[panelId]}
                <PanelCard panel={response.panels[panelId]} onTrace={openTrace} />
              {/if}
            {/each}
          </div>
        {:else if loading}
          <div class="h-96 animate-pulse rounded-lg bg-slate-200"></div>
        {/if}
      </section>
    </div>
  </div>
</AppShell>

<TraceDrawer open={drawerOpen} trace={selectedTrace} onClose={() => (drawerOpen = false)} />
