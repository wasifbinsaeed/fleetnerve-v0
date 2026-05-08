<script lang="ts">
  import { onMount } from 'svelte';
  import UploadWizard from '$lib/components/UploadWizard.svelte';
  import { getReferenceStatus, type ReferenceStatus } from '$lib/api/admin';
  import { currentUser } from '$lib/stores/user';

  let statuses: ReferenceStatus[] = [];
  let loading = true;

  onMount(async () => {
    try {
      statuses = await getReferenceStatus();
    } finally {
      loading = false;
    }
  });
</script>

<svelte:head>
  <title>Reference Data | FleetNerve Admin</title>
</svelte:head>

<div class="mx-auto max-w-7xl space-y-6">
  <div>
    <p class="text-sm font-medium text-emerald-700">Admin</p>
    <h1 class="mt-1 text-2xl font-semibold text-slate-950 sm:text-3xl">Reference Data</h1>
  </div>

  <section class="grid gap-4 md:grid-cols-2">
    {#if loading}
      <div class="h-28 animate-pulse rounded-lg bg-slate-200"></div>
      <div class="h-28 animate-pulse rounded-lg bg-slate-200"></div>
    {:else}
      {#each statuses as status}
        <div class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
          <p class="text-sm font-medium text-slate-500">{status.type === 'asset_hierarchy' ? 'Asset Hierarchy' : 'Failure Codes'}</p>
          <p class="mt-2 text-2xl font-semibold text-slate-950">{status.row_count.toLocaleString()} rows</p>
          <p class="mt-2 text-sm text-slate-500">
            Version {status.version ?? 'none'} · {status.last_uploaded_at ? new Date(status.last_uploaded_at).toLocaleString() : 'Not uploaded'}
          </p>
        </div>
      {/each}
    {/if}
  </section>

  <UploadWizard mode="reference" viewAs={$currentUser.view_as !== null} />
</div>
