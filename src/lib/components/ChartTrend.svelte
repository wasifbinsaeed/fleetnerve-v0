<script lang="ts">
  import type { TrendBucket } from '$lib/api/analytics';

  export let buckets: TrendBucket[];
  export let loading = false;

  const width = 720;
  const height = 280;
  const pad = 34;

  $: maxValue = Math.max(1, ...buckets.flatMap((bucket) => [bucket.cm_count, bucket.pm_count]));
  $: xStep = buckets.length > 1 ? (width - pad * 2) / (buckets.length - 1) : 0;
  $: point = (value: number, index: number) => {
    const x = buckets.length > 1 ? pad + index * xStep : width / 2;
    const y = height - pad - (value / maxValue) * (height - pad * 2);
    return `${x},${y}`;
  };
  $: cmPoints = buckets.map((bucket, index) => point(bucket.cm_count, index)).join(' ');
  $: pmPoints = buckets.map((bucket, index) => point(bucket.pm_count, index)).join(' ');
</script>

<section class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
  <div class="mb-4 flex items-center justify-between gap-4">
    <div>
      <h2 class="text-base font-semibold text-slate-950">Maintenance Trend</h2>
      <p class="text-sm text-slate-500">Monthly CM and PM counts</p>
    </div>
    <div class="flex items-center gap-4 text-xs font-medium text-slate-500">
      <span class="flex items-center gap-2"><span class="h-2.5 w-2.5 rounded-full bg-emerald-500"></span>CM</span>
      <span class="flex items-center gap-2"><span class="h-2.5 w-2.5 rounded-full bg-indigo-500"></span>PM</span>
    </div>
  </div>

  {#if loading}
    <div class="h-72 animate-pulse rounded-md bg-slate-100"></div>
  {:else if buckets.length === 0}
    <div class="flex h-72 items-center justify-center rounded-md border border-dashed border-slate-200 text-sm text-slate-500">
      No trend data returned for the selected filters.
    </div>
  {:else}
    <div class="overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Maintenance trend line chart" class="h-72 min-w-[620px] w-full">
        <line x1={pad} y1={height - pad} x2={width - pad} y2={height - pad} stroke="#cbd5e1" />
        <line x1={pad} y1={pad} x2={pad} y2={height - pad} stroke="#cbd5e1" />

        {#each buckets as bucket, index}
          <g>
            <line
              x1={buckets.length > 1 ? pad + index * xStep : width / 2}
              y1={height - pad}
              x2={buckets.length > 1 ? pad + index * xStep : width / 2}
              y2={height - pad + 5}
              stroke="#cbd5e1"
            />
            <text
              x={buckets.length > 1 ? pad + index * xStep : width / 2}
              y={height - 10}
              text-anchor="middle"
              class="fill-slate-500 text-[11px]"
            >
              {bucket.year}-{String(bucket.month).padStart(2, '0')}
            </text>
          </g>
        {/each}

        <polyline points={cmPoints} fill="none" stroke="#10b981" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
        <polyline points={pmPoints} fill="none" stroke="#6366f1" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />

        {#each buckets as bucket, index}
          <circle cx={buckets.length > 1 ? pad + index * xStep : width / 2} cy={height - pad - (bucket.cm_count / maxValue) * (height - pad * 2)} r="4" fill="#10b981" />
          <circle cx={buckets.length > 1 ? pad + index * xStep : width / 2} cy={height - pad - (bucket.pm_count / maxValue) * (height - pad * 2)} r="4" fill="#6366f1" />
        {/each}
      </svg>
    </div>
  {/if}
</section>
