<script lang="ts">
  import { goto } from '$app/navigation';
  import { page } from '$app/stores';
  import { currentUser } from '$lib/stores/user';

  const navItems = [
    { label: 'Failures', href: '/failures' },
    { label: 'RAMS', href: '/rams' },
    { label: 'Missing Data', href: '/missing-data' },
    { label: 'Upload Data', href: '/upload' }
  ];

  function logout() {
    currentUser.logout();
    goto('/login');
  }
</script>

<div class="min-h-screen bg-[#f7f8fb] text-slate-900">
  <aside class="fixed inset-y-0 left-0 hidden w-64 border-r border-slate-200 bg-white lg:block">
    <div class="flex h-16 items-center border-b border-slate-200 px-6">
      <img src="/logo.png" alt="FleetNerve" class="h-9 w-auto object-contain" />
    </div>

    <nav class="space-y-1 px-3 py-5" aria-label="Module navigation">
      {#each navItems as item}
        <a
          class={`flex items-center rounded-md px-3 py-2 text-sm font-medium ${
            $page.url.pathname === item.href
              ? 'bg-emerald-50 text-emerald-800'
              : 'text-slate-600 hover:bg-slate-50 hover:text-slate-950'
          }`}
          href={item.href}
        >
          {item.label}
        </a>
      {/each}
    </nav>
  </aside>

  <div class="lg:pl-64">
    <header class="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
      <div class="flex min-h-16 flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
        <div class="flex items-center gap-3">
          <img src="/logo.png" alt="FleetNerve" class="h-9 w-auto object-contain lg:hidden" />
          <div>
            <p class="text-sm font-semibold text-slate-950">{$currentUser.view_as ?? $currentUser.role}</p>
            <p class="text-xs text-slate-500">{$currentUser.email}</p>
          </div>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <nav class="flex flex-wrap gap-2 lg:hidden" aria-label="Mobile module navigation">
            {#each navItems as item}
              <a
                class={`rounded-md px-3 py-2 text-sm font-medium ${
                  $page.url.pathname === item.href ? 'bg-emerald-50 text-emerald-800' : 'text-slate-600'
                }`}
                href={item.href}
              >
                {item.label}
              </a>
            {/each}
          </nav>
          <button type="button" class="rounded-md border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700" onclick={logout}>
            Logout
          </button>
        </div>
      </div>
    </header>

    <main class="px-4 py-6 sm:px-6 lg:px-8">
      <slot />
    </main>
  </div>
</div>
