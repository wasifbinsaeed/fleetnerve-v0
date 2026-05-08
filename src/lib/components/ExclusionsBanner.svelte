<script lang="ts">
  export let count = 0;
  export let lens: 'operational' | 'rams' | 'raw' = 'operational';
</script>

{#if lens === 'rams'}
  <div class="rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-900">
    {count} work orders excluded from RAMS because they lack BACS or CAMCO attribution.
  </div>
{/if}
