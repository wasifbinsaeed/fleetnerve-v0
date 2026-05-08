<script lang="ts">
  export let label: string;
  export let options: (string | number)[] = [];
  export let selected: (string | number)[] = [];
  export let onChange: (next: (string | number)[]) => void = () => {};

  let open = false;

  $: selectedSet = new Set(selected.map(String));
  $: summary = selected.length === 0 || selected.length === options.length ? 'All' : `${selected.length} selected`;

  function toggle(option: string | number) {
    const value = String(option);
    const next = selectedSet.has(value)
      ? selected.filter((item) => String(item) !== value)
      : [...selected, option];
    onChange(next);
  }

  function selectAll() {
    onChange([...options]);
  }
</script>

<div class="relative">
  <button
    type="button"
    class="flex w-full items-center justify-between rounded-md border border-slate-300 bg-white px-3 py-2 text-left text-sm hover:border-emerald-400 focus:outline-none focus:ring-2 focus:ring-emerald-100"
    onclick={() => (open = !open)}
  >
    <span>
      <span class="block text-xs font-medium text-slate-500">{label}</span>
      <span class="mt-0.5 block font-semibold text-slate-900">{summary}</span>
    </span>
    <span class="text-slate-400">v</span>
  </button>

  {#if open}
    <div class="absolute left-0 right-0 z-30 mt-2 max-h-72 overflow-auto rounded-md border border-slate-200 bg-white p-2 shadow-soft">
      <button type="button" class="mb-2 w-full rounded px-2 py-1.5 text-left text-xs font-semibold text-emerald-700 hover:bg-emerald-50" onclick={selectAll}>
        Select all
      </button>
      <div class="space-y-1">
        {#each options as option}
          <label class="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm text-slate-700 hover:bg-slate-50">
            <input type="checkbox" class="h-4 w-4 rounded border-slate-300 text-emerald-700" checked={selectedSet.has(String(option))} onchange={() => toggle(option)} />
            <span>{option}</span>
          </label>
        {/each}
      </div>
    </div>
  {/if}
</div>
