<script lang="ts">
  import AdminShell from '$lib/components/AdminShell.svelte';
  import RecentActivityStrip from '$lib/components/RecentActivityStrip.svelte';
  import UploadWizard from '$lib/components/UploadWizard.svelte';
  import { currentUser } from '$lib/stores/user';
</script>

<svelte:head>
  <title>Upload Data | FleetNerve Admin</title>
</svelte:head>

{#if $currentUser.role !== 'Admin'}
  <AdminShell>
    <section class="rounded-lg border border-rose-200 bg-rose-50 p-6 text-rose-900">
      <h1 class="text-xl font-semibold">Permission denied</h1>
      <p class="mt-2 text-sm">Admin access is required for this page.</p>
    </section>
  </AdminShell>
{:else}
  <AdminShell>
    <div class="mx-auto max-w-7xl space-y-6">
      <div>
        <p class="text-sm font-medium text-emerald-700">Admin</p>
        <h1 class="mt-1 text-2xl font-semibold text-slate-950 sm:text-3xl">Upload Data</h1>
      </div>

      <UploadWizard viewAs={$currentUser.view_as !== null} />
      <RecentActivityStrip />
    </div>
  </AdminShell>
{/if}
