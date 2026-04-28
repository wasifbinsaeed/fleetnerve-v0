<script lang="ts">
  import type { UploadStatusStep } from '$lib/api/ingest';

  export let step: UploadStatusStep = 'uploading';

  const phases = [
    { key: 'uploading', label: 'Uploading' },
    { key: 'validating', label: 'Validating' },
    { key: 'ingesting', label: 'Ingesting' },
    { key: 'recomputing', label: 'Recomputing analytics' }
  ];

  $: activeIndex = step === 'done' ? phases.length : Math.max(0, phases.findIndex((phase) => phase.key === step));
</script>

<div class="rounded-lg border border-slate-200 bg-white p-4">
  <div class="grid gap-3 md:grid-cols-4">
    {#each phases as phase, index}
      <div>
        <div class={`h-2 rounded-full ${index < activeIndex ? 'bg-emerald-500' : index === activeIndex ? 'bg-sky-500' : 'bg-slate-200'}`}></div>
        <p class={`mt-2 text-xs font-medium ${index <= activeIndex ? 'text-slate-950' : 'text-slate-500'}`}>{phase.label}</p>
      </div>
    {/each}
  </div>
</div>
