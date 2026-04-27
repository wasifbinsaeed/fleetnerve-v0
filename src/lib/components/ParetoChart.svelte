<script lang="ts">
  import type { ParetoEntry } from '$lib/api/analytics';

  export let entries: ParetoEntry[];
  export let loading = false;

  $: maxFailures = Math.max(1, ...entries.map((entry) => entry.cm_failure_count));
</script>

<section class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
  <div class="mb-4">
    <h2 class="text-base font-semibold text-slate-950">Failure Pareto</h2>
    <p class="text-sm text-slate-500">Top systems by corrective failures</p>
  </div>

  {#if loading}
    <div class="space-y-3">
      {#each Array(6) as _}
        <div class="h-10 animate-pulse rounded-md bg-slate-100"></div>
      {/each}
    </div>
  {:else if entries.length === 0}
    <div class="flex h-72 items-center justify-center rounded-md border border-dashed border-slate-200 text-sm text-slate-500">
      No Pareto data returned for the selected filters.
    </div>
  {:else}
    <div class="space-y-4">
      {#each entries as entry}
        <div class="grid grid-cols-[minmax(0,1fr)_auto] gap-3">
          <div class="min-w-0">
            <div class="mb-1 flex items-center justify-between gap-3">
              <p class="truncate text-sm font-medium text-slate-700">{entry.system}</p>
              <p class="shrink-0 text-sm font-semibold text-slate-950">{entry.cm_failure_count}</p>
            </div>
            <div class="h-3 overflow-hidden rounded-full bg-slate-100">
              <div
                class="h-full rounded-full bg-teal-500"
                style={`width: ${Math.max(4, (entry.cm_failure_count / maxFailures) * 100)}%`}
                aria-label={`${entry.system}: ${entry.cm_failure_count} corrective failures`}
              ></div>
            </div>
          </div>
          <p class="w-24 pt-6 text-right text-xs text-slate-500">
            {new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 }).format(entry.delay_hours)} h
          </p>
        </div>
      {/each}
    </div>
  {/if}
</section>
