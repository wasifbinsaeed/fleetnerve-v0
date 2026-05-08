<script lang="ts">
  export let lines: string[] = [];
  export let selected: string[] = [];
  export let onChange: (next: string[]) => void = () => {};

  function toggle(line: string) {
    const next = selected.includes(line) ? selected.filter((item) => item !== line) : [...selected, line];
    onChange(next);
  }
</script>

<div>
  <p class="text-xs font-medium text-slate-500">Line</p>
  <div class="mt-2 flex gap-2">
    {#each lines as line}
      <button
        type="button"
        class={`min-w-14 rounded-full border px-3 py-1.5 text-sm font-semibold ${
          selected.includes(line)
            ? 'border-emerald-700 bg-emerald-700 text-white'
            : 'border-slate-300 bg-white text-slate-700 hover:border-emerald-400'
        }`}
        onclick={() => toggle(line)}
      >
        {line}
      </button>
    {/each}
  </div>
</div>
