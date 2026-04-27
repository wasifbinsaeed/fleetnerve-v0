<div class="min-h-screen bg-[#f7f8fb] text-slate-900">
  <aside class="fixed inset-y-0 left-0 hidden w-64 border-r border-slate-200 bg-white lg:block">
    <div class="flex h-16 items-center border-b border-slate-200 px-6">
      <div>
        <p class="text-base font-semibold text-slate-950">FleetNerve</p>
        <p class="text-xs text-slate-500">RAMS analytics</p>
      </div>
    </div>

    <nav class="space-y-1 px-3 py-5" aria-label="Dashboard navigation">
      <a class="flex items-center rounded-md bg-emerald-50 px-3 py-2 text-sm font-medium text-emerald-800" href="/dashboard">
        Dashboard
      </a>
      <span class="flex items-center rounded-md px-3 py-2 text-sm font-medium text-slate-400">
        Asset reliability
      </span>
      <span class="flex items-center rounded-md px-3 py-2 text-sm font-medium text-slate-400">
        Work orders
      </span>
      <span class="flex items-center rounded-md px-3 py-2 text-sm font-medium text-slate-400">
        Audit library
      </span>
    </nav>
  </aside>

  <div class="lg:pl-64">
    <header class="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
      <div class="flex h-16 items-center justify-between px-4 sm:px-6 lg:px-8">
        <div>
          <p class="text-sm font-semibold text-slate-950 lg:hidden">FleetNerve</p>
          <p class="text-xs text-slate-500 lg:hidden">RAMS analytics</p>
        </div>
        <div class="text-sm text-slate-500">Audit-ready reliability intelligence</div>
      </div>
    </header>

    <main class="px-4 py-6 sm:px-6 lg:px-8">
      <slot />
    </main>
  </div>
</div>
