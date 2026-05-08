<script lang="ts">
  import type { PanelData } from '$lib/api/failureAnalysis';
  import MissingDataCallout from '$lib/components/MissingDataCallout.svelte';

  export let panel: PanelData;
  export let onTrace: (traceId: string) => void = () => {};

  const trendClass = {
    up: 'text-rose-700 bg-rose-50',
    down: 'text-emerald-700 bg-emerald-50',
    flat: 'text-slate-600 bg-slate-100'
  };

  $: rows = panel.data.rows ?? [];
  $: columns = panel.data.columns ?? [];
</script>

<section class="rounded-lg border border-slate-200 bg-white shadow-sm">
  <div class="border-b border-slate-200 px-5 py-4">
    <div class="flex items-start justify-between gap-3">
      <div>
        <h3 class="text-base font-semibold text-slate-950">{panel.title}</h3>
        <p class="mt-1 text-sm text-slate-500">{panel.one_line_purpose}</p>
      </div>
      <span class={`rounded-full px-2.5 py-1 text-xs font-semibold ${trendClass[panel.trend_indicator]}`}>
        {panel.trend_indicator}
      </span>
    </div>
  </div>

  <div class="space-y-4 p-5">
    {#if panel.missing_data}
      <MissingDataCallout reason={panel.missing_data.reason} href={panel.missing_data.link_to_missing_data_module} />
    {/if}

    {#if rows.length === 0}
      <div class="flex min-h-32 items-center justify-center rounded-md border border-dashed border-slate-200 text-sm text-slate-500">
        No rows returned for the selected filters.
      </div>
    {:else}
      <div class="overflow-x-auto">
        <table class="w-full min-w-[560px] text-left text-sm">
          <thead class="text-xs uppercase text-slate-500">
            <tr>
              {#each columns as column}
                <th class="border-b border-slate-200 px-3 py-2 font-semibold">{column.replaceAll('_', ' ')}</th>
              {/each}
            </tr>
          </thead>
          <tbody>
            {#each rows as row}
              <tr class="border-b border-slate-100 last:border-b-0">
                {#each columns as column}
                  <td class="px-3 py-2 text-slate-700">{row[column] ?? 'Not supplied'}</td>
                {/each}
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}

    <div class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
      <a href={panel.drill_down_url} class="text-sm font-semibold text-emerald-700 hover:text-emerald-800">View full</a>
      <div class="flex gap-2">
        <button type="button" class="rounded-md border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700">Flag to Leadership</button>
        <button type="button" class="rounded-md border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700">Export PDF</button>
        <button type="button" class="rounded-md bg-slate-900 px-3 py-2 text-sm font-semibold text-white" onclick={() => onTrace(panel.trace_id)}>Trace</button>
      </div>
    </div>
  </div>
</section>
