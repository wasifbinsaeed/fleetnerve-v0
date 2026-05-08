<script lang="ts">
  import type { FailureTab } from '$lib/api/failureAnalysis';

  export let tabs: FailureTab[] = [];
  export let activeTab = '';
  export let onChange: (tabId: string) => void = () => {};
</script>

<div class="border-b border-slate-200">
  <nav class="-mb-px flex gap-5 overflow-x-auto" aria-label="Failure Analysis tabs">
    {#each tabs as tab}
      <button
        type="button"
        class={`whitespace-nowrap border-b-2 px-1 pb-3 text-sm font-semibold ${
          activeTab === tab.id
            ? 'border-emerald-700 text-emerald-800'
            : 'border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-900'
        }`}
        onclick={() => onChange(tab.id)}
      >
        {tab.label}
      </button>
    {/each}
  </nav>
</div>
