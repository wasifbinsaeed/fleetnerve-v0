<script lang="ts">
  import { page } from '$app/stores';

  const navItems = [
    { label: 'Upload Data', href: '/upload' },
    { label: 'Reference Data', href: '/admin/reference-data' },
    { label: 'Users', href: '/admin/users' },
    { label: 'Audit', href: '/admin/audit' },
    { label: 'Settings', href: '/admin/settings' }
  ];
</script>

<div class="min-h-screen bg-[#f7f8fb] text-slate-900">
  <aside class="fixed inset-y-0 left-0 hidden w-64 border-r border-slate-200 bg-white lg:block">
    <div class="flex h-16 items-center border-b border-slate-200 px-6">
      <div>
        <p class="text-base font-semibold text-slate-950">FleetNerve</p>
        <p class="text-xs text-slate-500">Admin console</p>
      </div>
    </div>

    <nav class="space-y-1 px-3 py-5" aria-label="Admin navigation">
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
        <div>
          <p class="text-sm font-semibold text-slate-950 lg:hidden">FleetNerve Admin</p>
          <p class="text-xs text-slate-500 lg:hidden">Upload and governance</p>
        </div>
        <nav class="flex flex-wrap gap-2 lg:hidden" aria-label="Mobile admin navigation">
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
      </div>
    </header>

    <main class="px-4 py-6 sm:px-6 lg:px-8">
      <slot />
    </main>
  </div>
</div>
