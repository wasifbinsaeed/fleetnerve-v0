<script lang="ts">
  import AdminShell from '$lib/components/AdminShell.svelte';
  import { currentUser } from '$lib/stores/user';
</script>

<AdminShell>
  {#if $currentUser.role !== 'Admin'}
    <section class="rounded-lg border border-rose-200 bg-rose-50 p-6 text-rose-900">
      <h1 class="text-xl font-semibold">Permission denied</h1>
      <p class="mt-2 text-sm">Admin access is required for this page.</p>
    </section>
  {:else}
    <slot />
  {/if}
</AdminShell>
