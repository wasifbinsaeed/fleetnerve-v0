<script lang="ts">
  import AppShell from '$lib/components/AppShell.svelte';
</script>

<svelte:head>
  <title>Missing Data | FleetNerve</title>
</svelte:head>

<AppShell>
  <section class="mx-auto max-w-5xl space-y-6">
    <div>
      <p class="text-sm font-medium text-emerald-700">Data Quality</p>
      <h1 class="mt-1 text-2xl font-semibold text-slate-950 sm:text-3xl">Missing Data</h1>
      <p class="mt-2 text-sm text-slate-600">Items that prevent metrics from rendering defensibly.</p>
    </div>

    <div class="rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
      <div class="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
        Spare consumption target not yet supplied. Admin should add the missing target before this metric can be evaluated.
      </div>
    </div>
  </section>
</AppShell>
