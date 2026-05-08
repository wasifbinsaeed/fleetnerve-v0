<script lang="ts">
  import { goto } from '$app/navigation';
  import { currentUser, makeLocalUser, type UserRole } from '$lib/stores/user';

  const roles: UserRole[] = ['Maintainer', 'RAMS Engineer', 'Leadership', 'Admin', 'Viewer'];
  let selectedRole: UserRole = 'Maintainer';

  function login() {
    const user = makeLocalUser(selectedRole);
    currentUser.loginAs(selectedRole);
    goto(user.default_landing);
  }
</script>

<svelte:head>
  <title>Login | FleetNerve</title>
</svelte:head>

<main class="grid min-h-screen bg-[#f7f8fb] lg:grid-cols-[minmax(360px,0.8fr)_minmax(0,1.2fr)]">
  <section class="flex flex-col justify-between border-r border-slate-200 bg-white px-6 py-8 sm:px-10">
    <div>
      <img src="/logo.png" alt="FleetNerve" class="h-9 w-auto object-contain" />
      <div class="mt-14 max-w-md">
        <p class="text-sm font-semibold text-emerald-700">FleetNerve V0</p>
        <h1 class="mt-2 text-3xl font-semibold text-slate-950">Sign in to continue</h1>
        <p class="mt-4 text-sm leading-6 text-slate-600">
          Local role selection is enabled for V0 until EP-01 backend authentication lands.
        </p>
      </div>
    </div>

    <p class="mt-10 text-xs text-slate-500">Engineering decisions. Defensible. Always.</p>
  </section>

  <section class="flex items-center justify-center px-4 py-10">
    <form class="w-full max-w-md rounded-lg border border-slate-200 bg-white p-6 shadow-sm" onsubmit={(event) => { event.preventDefault(); login(); }}>
      <label class="block">
        <span class="text-sm font-medium text-slate-700">Role</span>
        <select
          bind:value={selectedRole}
          class="mt-2 h-11 w-full rounded-md border border-slate-300 px-3 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100"
        >
          {#each roles as role}
            <option value={role}>{role}</option>
          {/each}
        </select>
      </label>

      <button type="submit" class="mt-6 w-full rounded-md bg-emerald-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-emerald-800 focus:outline-none focus:ring-2 focus:ring-emerald-500">
        Continue
      </button>
    </form>
  </section>
</main>
