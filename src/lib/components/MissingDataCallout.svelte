<script lang="ts">
  export let reason: string;
  export let href = '/missing-data';
</script>

<div class="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
  <p class="font-semibold">Target not yet supplied</p>
  <p class="mt-1">{reason}</p>
  <a class="mt-2 inline-flex text-sm font-semibold text-amber-900 underline" href={href}>View Missing Data</a>
</div>
