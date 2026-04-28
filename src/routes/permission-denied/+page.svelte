<svelte:head>
  <title>Permission Denied | FleetNerve</title>
</svelte:head>

<main class="flex min-h-screen items-center justify-center bg-[#f7f8fb] px-4">
  <section class="max-w-lg rounded-lg border border-rose-200 bg-white p-8 text-center shadow-sm">
    <p class="text-sm font-medium text-rose-700">Permission denied</p>
    <h1 class="mt-2 text-2xl font-semibold text-slate-950">Admin access required</h1>
    <p class="mt-3 text-sm text-slate-500">Your current role cannot access this admin route.</p>
    <a href="/dashboard" class="mt-6 inline-flex rounded-md bg-emerald-700 px-4 py-2 text-sm font-semibold text-white">Return to dashboard</a>
  </section>
</main>
