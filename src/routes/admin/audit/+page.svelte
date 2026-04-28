<script lang="ts">
  import { page } from '$app/stores';
</script>

<svelte:head>
  <title>Audit | FleetNerve Admin</title>
</svelte:head>

<section class="mx-auto max-w-7xl space-y-6">
  <div>
    <p class="text-sm font-medium text-emerald-700">Admin</p>
    <h1 class="mt-1 text-2xl font-semibold text-slate-950 sm:text-3xl">Audit</h1>
  </div>
  <div class="rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
    {#if $page.url.searchParams.get('event')}
      <p class="mb-4 rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
        Filtered to event {$page.url.searchParams.get('event')}
      </p>
    {/if}
    <div class="h-6 w-44 animate-pulse rounded bg-slate-200"></div>
    <div class="mt-5 grid gap-3">
      <div class="h-12 animate-pulse rounded bg-slate-100"></div>
      <div class="h-12 animate-pulse rounded bg-slate-100"></div>
      <div class="h-12 animate-pulse rounded bg-slate-100"></div>
    </div>
  </div>
</section>
