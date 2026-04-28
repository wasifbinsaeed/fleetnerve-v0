<script lang="ts">
  import { onMount } from 'svelte';
  import { getRecentActivity, type ActivityEntry } from '$lib/api/admin';

  let loading = true;
  let error = '';
  let entries: ActivityEntry[] = [];

  const dotClass = {
    success: 'bg-emerald-500',
    info: 'bg-sky-500',
    failure: 'bg-rose-500'
  };

  function relativeTime(value: string) {
    const elapsed = Date.now() - new Date(value).getTime();
    const minutes = Math.max(0, Math.round(elapsed / 60000));
    if (minutes < 1) return 'just now';
    if (minutes < 60) return `${minutes}m ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 24) return `${hours}h ago`;
    return `${Math.round(hours / 24)}d ago`;
  }

  onMount(async () => {
    try {
      entries = await getRecentActivity(6);
    } catch (err) {
      error = err instanceof Error ? err.message : 'Recent activity could not be loaded.';
    } finally {
      loading = false;
    }
  });
</script>

<section class="rounded-lg border border-slate-200 bg-white shadow-sm">
  <div class="flex items-center justify-between gap-4 border-b border-slate-200 px-5 py-4">
    <div>
      <h2 class="text-base font-semibold text-slate-950">Recent activity</h2>
      <p class="text-sm text-slate-500">Latest admin events</p>
    </div>
    <a href="/admin/audit" class="text-sm font-semibold text-emerald-700 hover:text-emerald-800">Full audit log -></a>
  </div>

  {#if loading}
    <div class="space-y-2 p-5">
      {#each Array(4) as _}
        <div class="h-10 animate-pulse rounded-md bg-slate-100"></div>
      {/each}
    </div>
  {:else if error}
    <p class="p-5 text-sm text-rose-700">{error}</p>
  {:else if entries.length === 0}
    <p class="p-5 text-sm text-slate-500">No recent activity</p>
  {:else}
    <div class="divide-y divide-slate-100">
      {#each entries.slice(0, 6) as entry}
        <a class="grid grid-cols-[16px_minmax(0,1fr)_120px_96px] items-center gap-3 px-5 py-3 text-sm hover:bg-slate-50" href={`/audit?event=${encodeURIComponent(entry.id)}`}>
          <span class={`h-2.5 w-2.5 rounded-full ${dotClass[entry.status] ?? dotClass.info}`}></span>
          <span class="truncate font-medium text-slate-800">{entry.description}</span>
          <span class="text-slate-500">{entry.actor_role}</span>
          <span class="text-right text-slate-500">{relativeTime(entry.timestamp)}</span>
        </a>
      {/each}
    </div>
  {/if}
</section>
