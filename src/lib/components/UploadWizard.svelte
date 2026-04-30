<script lang="ts">
  import { onDestroy } from 'svelte';
  import FileDropZone from '$lib/components/FileDropZone.svelte';
  import ProgressPhases from '$lib/components/ProgressPhases.svelte';
  import ValidationPreview from '$lib/components/ValidationPreview.svelte';
  import {
    commitIngest,
    getUploadStatus,
    previewIngest,
    IngestApiError,
    type CommitResponse,
    type DatasetType,
    type PreviewResponse,
    type UploadStatusStep
  } from '$lib/api/ingest';
  import { toasts } from '$lib/stores/toasts';

  export let mode: 'primary' | 'reference' = 'primary';
  export let viewAs = false;

  const primaryTypes: { value: DatasetType; label: string }[] = [
    { value: 'work_order', label: 'WO' },
    { value: 'fracas', label: 'FRACAS' },
    { value: 'asset_hierarchy', label: 'Asset Hierarchy' },
    { value: 'failure_codes', label: 'Failure Codes' }
  ];
  const referenceTypes = primaryTypes.filter((item) => item.value === 'asset_hierarchy' || item.value === 'failure_codes');
  const canonicalFields = [
    'wonum',
    'asset_tag',
    'system',
    'subsystem',
    'worktype',
    'status',
    'reported_at',
    'completed_at',
    'failure_code',
    'description'
  ];
  const requiredFields = ['wonum', 'asset_tag'];
  const v0UploadedBy = 'admin@fleetnerve.local';

  let step = 1;
  let file: File | null = null;
  let preview: PreviewResponse | null = null;
  let rawId = '';
  let selectedType: DatasetType | '' = '';
  let mapping: Record<string, string> = {};
  let error = '';
  let blockedMessage = '';
  let previewing = false;
  let committing = false;
  let statusStep: UploadStatusStep = 'uploading';
  let lastCommit: CommitResponse | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;

  $: availableTypes = mode === 'reference' ? referenceTypes : primaryTypes;
  $: detectedTypeLabel = selectedType ? availableTypes.find((item) => item.value === selectedType)?.label ?? selectedType : 'Unknown';
  $: canNextFromStep1 = Boolean(file && selectedType && rawId);
  $: unmappedRequired = requiredFields.filter((field) => !Object.values(mapping).includes(field));
  $: canNextFromStep2 = unmappedRequired.length === 0;

  function noticeFor(type: DatasetType | '') {
    if (type === 'work_order') {
      return 'This upload will replace all existing Work Order data for the selected dataset scope. Existing analytics will be recalculated after commit.';
    }
    if (type === 'fracas') {
      return 'This upload will add new FRACAS records and update existing ones when a WONUM match is found. Existing records without a match are unchanged.';
    }
    if (type === 'asset_hierarchy') return 'This upload will create a new Asset Hierarchy reference version. Previous versions are retained.';
    if (type === 'failure_codes') return 'This upload will create a new Failure Codes reference version. Previous versions are retained.';
    return '';
  }

  function formatSize(size: number) {
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
    return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  }

  function normalizeDetectedType(detectedType: string): DatasetType | '' {
    if (detectedType === 'asset') return 'asset_hierarchy';
    if (detectedType === 'failure_code') return 'failure_codes';
    if (
      detectedType === 'work_order' ||
      detectedType === 'fracas' ||
      detectedType === 'asset_hierarchy' ||
      detectedType === 'failure_codes'
    ) {
      return detectedType;
    }
    return '';
  }

  function suggestedTypeFromPreview(nextPreview: PreviewResponse): DatasetType {
    const normalized = normalizeDetectedType(nextPreview.detected_type);
    return normalized && availableTypes.some((type) => type.value === normalized) ? normalized : availableTypes[0].value;
  }

  async function handleFileSelect(event: CustomEvent<File>) {
    if (viewAs) return;
    file = event.detail;
    error = '';
    blockedMessage = '';
    preview = null;
    rawId = '';
    mapping = {};
    lastCommit = null;
    step = 1;

    if (!file.name.toLowerCase().endsWith('.csv')) {
      error = 'Only CSV files are accepted.';
      return;
    }
    if (file.size > 100 * 1024 * 1024) {
      error = 'CSV files must be 100 MB or smaller.';
      return;
    }

    previewing = true;
    let nextPreview: PreviewResponse;
    try {
      nextPreview = await previewIngest(file, v0UploadedBy);
    } catch (err) {
      error = err instanceof Error ? err.message : 'File preview failed.';
      previewing = false;
      return;
    }

    preview = nextPreview;
    rawId = nextPreview.raw_id;
    selectedType = suggestedTypeFromPreview(nextPreview);
    mapping = { ...nextPreview.detected_mapping };
    previewing = false;
  }

  function confidenceFor(column: string) {
    if (preview?.unmapped_headers.includes(column)) return 'red';
    return mapping[column] ? 'green' : 'amber';
  }

  function stopPolling() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = null;
  }

  async function pollUploadStatus(uploadId: string, commitResult: CommitResponse) {
    try {
      const status = await getUploadStatus(uploadId);
      statusStep = status.step;
      if (status.step === 'done') {
        stopPolling();
        committing = false;
        toasts.push(`Upload successful: ${commitResult.row_count} rows committed. Analytics updated in ${(commitResult.duration_ms / 1000).toFixed(1)}s`);
      } else if (status.step === 'error') {
        stopPolling();
        committing = false;
        error = status.message ?? 'Upload failed.';
      }
    } catch (err) {
      stopPolling();
      committing = false;
      error = err instanceof Error ? err.message : 'Upload status unavailable.';
    }
  }

  function startPolling(uploadId: string, commitResult: CommitResponse) {
    stopPolling();
    pollUploadStatus(uploadId, commitResult);
    pollTimer = setInterval(() => pollUploadStatus(uploadId, commitResult), 2000);
  }

  async function commit() {
    if (!rawId || !selectedType || viewAs) return;
    error = '';
    blockedMessage = '';
    committing = true;
    statusStep = 'uploading';
    try {
      lastCommit = await commitIngest(rawId, mapping, selectedType, v0UploadedBy);
      const { upload_id } = lastCommit;
      startPolling(upload_id, lastCommit);
    } catch (err) {
      stopPolling();
      committing = false;
      if (err instanceof IngestApiError && err.status === 400) {
        blockedMessage = err.message;
      } else if (err instanceof IngestApiError && err.status === 422) {
        error = err.message;
        step = 2;
      } else {
        error = err instanceof Error ? err.message : 'Upload failed.';
      }
    }
  }

  onDestroy(stopPolling);
</script>

<section class="space-y-5">
  <div class="rounded-lg border border-slate-200 bg-white p-2 shadow-sm">
    <div class="grid gap-2 md:grid-cols-3">
      {#each ['File select', 'Column mapping', 'Validation preview'] as label, index}
        <div class={`rounded-md px-4 py-3 text-sm font-medium ${step === index + 1 ? 'bg-emerald-50 text-emerald-800' : 'text-slate-500'}`}>
          Step {index + 1}: {label}
        </div>
      {/each}
    </div>
  </div>

  {#if error}
    <div class="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{error}</div>
  {/if}

  {#if step === 1}
    <FileDropZone file={file} disabled={viewAs} on:select={handleFileSelect} />

    {#if previewing}
      <div class="grid gap-3 md:grid-cols-2">
        <div class="h-20 animate-pulse rounded-lg bg-slate-200"></div>
        <div class="h-20 animate-pulse rounded-lg bg-slate-200"></div>
      </div>
    {/if}

    {#if file && preview}
      <div class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
        <div class="grid gap-4 md:grid-cols-3">
          <div>
            <p class="text-xs font-medium text-slate-500">Filename</p>
            <p class="mt-1 truncate text-sm font-semibold text-slate-950">{file.name}</p>
          </div>
          <div>
            <p class="text-xs font-medium text-slate-500">Size</p>
            <p class="mt-1 text-sm font-semibold text-slate-950">{formatSize(file.size)}</p>
          </div>
          <div>
            <p class="text-xs font-medium text-slate-500">Detected type guess</p>
            <p class="mt-1 text-sm font-semibold text-slate-950">{detectedTypeLabel}</p>
          </div>
        </div>

        <label class="mt-5 block max-w-sm">
          <span class="text-xs font-medium text-slate-600">Dataset type</span>
          <select class="mt-1 h-10 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100" bind:value={selectedType}>
            {#each availableTypes as type}
              <option value={type.value}>{type.label}</option>
            {/each}
          </select>
        </label>

        {#if noticeFor(selectedType)}
          <div class="mt-4 rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
            {noticeFor(selectedType)}
          </div>
        {/if}
      </div>
    {/if}

    <div class="flex justify-end">
      <button
        type="button"
        class="rounded-md bg-emerald-700 px-4 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-slate-300"
        disabled={!canNextFromStep1 || viewAs}
        title={viewAs ? 'Write actions disabled in View-As mode' : undefined}
        onclick={() => (step = 2)}
      >
        Next - review mapping
      </button>
    </div>
  {:else if step === 2}
    <div class="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(340px,0.8fr)]">
      <section class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
        <h2 class="text-base font-semibold text-slate-950">Detected file columns</h2>
        <div class="mt-4 space-y-3">
          {#each preview?.detected_columns ?? [] as column}
            <div class="grid gap-3 rounded-lg border border-slate-200 p-3 md:grid-cols-[minmax(0,1fr)_220px_auto] md:items-center">
              <div>
                <p class="truncate text-sm font-medium text-slate-950">{column}</p>
                <p class="text-xs text-slate-500">Preview column</p>
              </div>
              <select class="h-10 rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500" bind:value={mapping[column]}>
                <option value="">Ignore</option>
                {#each canonicalFields as field}
                  <option value={field}>{field}</option>
                {/each}
              </select>
              <span class={`h-3 w-3 rounded-full ${confidenceFor(column) === 'green' ? 'bg-emerald-500' : confidenceFor(column) === 'amber' ? 'bg-amber-500' : 'bg-rose-500'}`}></span>
            </div>
          {/each}
        </div>
      </section>

      <section class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
        <h2 class="text-base font-semibold text-slate-950">Canonical FleetNerve fields</h2>
        <div class="mt-4 flex flex-wrap gap-2">
          {#each canonicalFields as field}
            <span class={`rounded-full px-2.5 py-1 text-xs font-medium ${requiredFields.includes(field) ? 'bg-emerald-50 text-emerald-800' : 'bg-slate-100 text-slate-600'}`}>
              {field}{requiredFields.includes(field) ? ' required' : ''}
            </span>
          {/each}
        </div>
        {#if unmappedRequired.length > 0}
          <div class="mt-5 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            Required fields unmapped: {unmappedRequired.join(', ')}
          </div>
        {/if}
      </section>
    </div>

    <div class="flex justify-between">
      <button type="button" class="rounded-md border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700" onclick={() => (step = 1)}>Back</button>
      <button type="button" class="rounded-md bg-emerald-700 px-4 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-slate-300" disabled={!canNextFromStep2} onclick={() => (step = 3)}>Next - validate</button>
    </div>
  {:else}
    {#if committing}
      <ProgressPhases step={statusStep} />
    {/if}

    <ValidationPreview {preview} datasetType={selectedType || 'work_order'} {blockedMessage} commitDisabled={Boolean(blockedMessage)} {viewAs} {committing} {lastCommit}>
      <div slot="actions" let:commitDisabled let:viewAs let:committing>
        <button type="button" class="mr-3 rounded-md border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700" onclick={() => (step = 1)} disabled={committing}>Cancel</button>
        {#if !blockedMessage}
          <button
            type="button"
            class="rounded-md bg-emerald-700 px-4 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-slate-300"
            disabled={commitDisabled || viewAs || committing}
            title={viewAs ? 'Write actions disabled in View-As mode' : undefined}
            onclick={commit}
          >
            Commit upload
          </button>
        {/if}
      </div>
    </ValidationPreview>
  {/if}
</section>
