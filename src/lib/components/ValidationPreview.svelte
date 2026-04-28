<script lang="ts">
  import type { DatasetType, PreviewResponse } from '$lib/api/ingest';

  export let datasetType: DatasetType;
  export let preview: PreviewResponse | null;
  export let blockedMessage = '';
  export let commitDisabled = false;
  export let viewAs = false;
  export let committing = false;
  export let lastCommit: { row_count: number; rejected_count: number; dataset_version?: string } | null = null;

  let showRejected = false;
  let showWarnings = true;
  let rejectedRows: { wonum: string; reason: string }[] = [];

  $: sampleCount = preview?.sample_rows.length ?? 0;
  $: warningRows = preview?.unmapped_headers.map((header) => ({ wonum: 'Mapping', issue: `${header} is unmapped` })) ?? [];
  $: rejectedRows = [];
  $: accepted = lastCommit?.row_count ?? sampleCount;
  $: rejected = lastCommit?.rejected_count ?? rejectedRows.length;
  $: warnings = warningRows.length;
  $: previousRows = 0;
  $: netRows = accepted - previousRows;
  $: isReferenceData = datasetType === 'asset_hierarchy' || datasetType === 'failure_codes';
  $: versionLabel = lastCommit?.dataset_version ?? 'X';
</script>

<section class="space-y-4">
  <div class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
    <p class="text-sm font-semibold text-slate-950">
      {accepted} rows accepted / {rejected} rejected / {warnings} warnings
    </p>
    <p class="mt-2 text-sm text-slate-500">
      Validation is based on the backend preview and confirmed by the commit response.
    </p>
  </div>

  {#if isReferenceData}
    <div class="rounded-lg border border-slate-200 bg-white p-5 text-sm text-slate-700 shadow-sm">
      This will create version {versionLabel}. Previous version retained. Last 5 versions kept.
    </div>
  {:else if datasetType === 'work_order'}
    <div class="rounded-lg border border-slate-200 bg-white p-5 text-sm text-slate-700 shadow-sm">
      Previous upload: {previousRows} rows -> New upload: {accepted} rows. Net: {netRows >= 0 ? '+' : ''}{netRows}
    </div>
  {:else if datasetType === 'fracas'}
    <div class="rounded-lg border border-slate-200 bg-white p-5 text-sm text-slate-700 shadow-sm">
      {accepted} new, 0 updated (WONUM match), 0 unchanged
    </div>
  {/if}

  <div class="rounded-lg border border-slate-200 bg-white shadow-sm">
    <button type="button" class="flex w-full items-center justify-between px-5 py-4 text-left text-sm font-semibold text-slate-950" onclick={() => (showRejected = !showRejected)}>
      Rejected rows
      <span class="text-slate-500">{rejectedRows.length}</span>
    </button>
    {#if showRejected}
      <div class="border-t border-slate-200">
        {#if rejectedRows.length === 0}
          <p class="px-5 py-4 text-sm text-slate-500">No rejected rows returned in preview.</p>
        {:else}
          <table class="w-full text-left text-sm">
            <thead class="bg-slate-50 text-xs uppercase text-slate-500">
              <tr><th class="px-5 py-3">WONUM</th><th class="px-5 py-3">Reason</th></tr>
            </thead>
            <tbody>
              {#each rejectedRows as row}
                <tr class="border-t border-slate-100"><td class="px-5 py-3">{row.wonum}</td><td class="px-5 py-3">{row.reason}</td></tr>
              {/each}
            </tbody>
          </table>
        {/if}
      </div>
    {/if}
  </div>

  <div class="rounded-lg border border-slate-200 bg-white shadow-sm">
    <button type="button" class="flex w-full items-center justify-between px-5 py-4 text-left text-sm font-semibold text-slate-950" onclick={() => (showWarnings = !showWarnings)}>
      Warning rows
      <span class="text-slate-500">{warningRows.length}</span>
    </button>
    {#if showWarnings}
      <div class="border-t border-slate-200">
        {#if warningRows.length === 0}
          <p class="px-5 py-4 text-sm text-slate-500">No warnings returned in preview.</p>
        {:else}
          <table class="w-full text-left text-sm">
            <thead class="bg-slate-50 text-xs uppercase text-slate-500">
              <tr><th class="px-5 py-3">WONUM</th><th class="px-5 py-3">Issue</th></tr>
            </thead>
            <tbody>
              {#each warningRows as row}
                <tr class="border-t border-slate-100"><td class="px-5 py-3">{row.wonum}</td><td class="px-5 py-3">{row.issue}</td></tr>
              {/each}
            </tbody>
          </table>
        {/if}
      </div>
    {/if}
  </div>

  {#if blockedMessage}
    <div class="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{blockedMessage}</div>
  {/if}

  <div class="flex justify-end gap-3">
    <slot name="actions" {commitDisabled} {viewAs} {committing} />
  </div>
</section>
