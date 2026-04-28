<script lang="ts">
  import { navigating } from '$app/stores';
  import PageSkeleton from '$lib/components/PageSkeleton.svelte';
  import ToastHost from '$lib/components/ToastHost.svelte';
  import '../app.css';

  let showTransitionSkeleton = false;
  let timer: ReturnType<typeof setTimeout> | null = null;

  $: {
    if ($navigating) {
      if (!timer) {
        timer = setTimeout(() => {
          showTransitionSkeleton = true;
        }, 200);
      }
    } else {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      showTransitionSkeleton = false;
    }
  }
</script>

<slot />
<ToastHost />

{#if showTransitionSkeleton}
  <div class="fixed inset-0 z-[70] bg-[#f7f8fb]/95 px-4 py-6 backdrop-blur-sm sm:px-6 lg:px-8">
    <PageSkeleton />
  </div>
{/if}
