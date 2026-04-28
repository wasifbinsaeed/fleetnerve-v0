<script lang="ts">
  import { createEventDispatcher } from 'svelte';

  export let file: File | null = null;
  export let disabled = false;
  export let acceptedLabel = 'CSV only, max 100 MB';

  const dispatch = createEventDispatcher<{ select: File }>();

  let dragActive = false;
  let input: HTMLInputElement;

  function selectFile(nextFile: File | undefined) {
    if (!nextFile || disabled) return;
    dispatch('select', nextFile);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    dragActive = false;
    selectFile(event.dataTransfer?.files?.[0]);
  }

  function formatSize(size: number) {
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
    return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  }
</script>

<div
  class={`rounded-lg border-2 border-dashed bg-white p-8 text-center transition ${
    dragActive ? 'border-emerald-500 bg-emerald-50' : 'border-slate-300'
  } ${disabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer hover:border-emerald-400'}`}
  role="button"
  tabindex={disabled ? -1 : 0}
  title={disabled ? 'Write actions disabled in View-As mode' : undefined}
  ondragover={(event) => {
    event.preventDefault();
    dragActive = true;
  }}
  ondragleave={() => (dragActive = false)}
  ondrop={onDrop}
  onclick={() => !disabled && input.click()}
  onkeydown={(event) => {
    if ((event.key === 'Enter' || event.key === ' ') && !disabled) input.click();
  }}
>
  <input
    bind:this={input}
    type="file"
    accept=".csv,text/csv"
    class="hidden"
    disabled={disabled}
    onchange={(event) => selectFile((event.currentTarget as HTMLInputElement).files?.[0])}
  />
  <p class="text-base font-semibold text-slate-950">Drag CSV here or click to browse</p>
  <p class="mt-2 text-sm text-slate-500">{acceptedLabel}</p>

  {#if file}
    <div class="mx-auto mt-5 max-w-xl rounded-lg border border-slate-200 bg-slate-50 p-4 text-left">
      <p class="truncate text-sm font-semibold text-slate-950">{file.name}</p>
      <p class="mt-1 text-sm text-slate-500">{formatSize(file.size)} · {file.type || 'text/csv'}</p>
    </div>
  {/if}
</div>
