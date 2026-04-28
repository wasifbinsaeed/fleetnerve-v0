<script lang="ts">
  import { toasts } from '$lib/stores/toasts';

  const toneClass = {
    success: 'border-emerald-200 bg-emerald-50 text-emerald-900',
    error: 'border-rose-200 bg-rose-50 text-rose-900',
    info: 'border-sky-200 bg-sky-50 text-sky-900'
  };
</script>

<div class="fixed right-4 top-4 z-[80] w-[min(420px,calc(100vw-2rem))] space-y-2">
  {#each $toasts as toast}
    <div class={`rounded-lg border px-4 py-3 text-sm shadow-soft ${toneClass[toast.tone]}`}>
      <div class="flex items-start justify-between gap-3">
        <p>{toast.message}</p>
        <button type="button" class="text-current opacity-70 hover:opacity-100" onclick={() => toasts.dismiss(toast.id)}>
          Dismiss
        </button>
      </div>
    </div>
  {/each}
</div>
