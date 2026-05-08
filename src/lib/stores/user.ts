import { writable } from 'svelte/store';

export type UserRole = 'Admin' | 'RAMS Engineer' | 'Maintainer' | 'Leadership' | 'Viewer';

export type CurrentUser = {
  id: string;
  email: string;
  name: string;
  role: UserRole;
  view_as: UserRole | null;
  default_landing: '/failures' | '/rams' | '/overview' | '/upload';
};

const roleLanding: Record<UserRole, CurrentUser['default_landing']> = {
  Admin: '/upload',
  'RAMS Engineer': '/rams',
  Maintainer: '/failures',
  Leadership: '/overview',
  Viewer: '/failures'
};

export function makeLocalUser(role: UserRole): CurrentUser {
  return {
    id: `local-${role.toLowerCase().replaceAll(' ', '-')}`,
    email: `${role.toLowerCase().replaceAll(' ', '.')}@fleetnerve.local`,
    name: role,
    role,
    view_as: null,
    default_landing: roleLanding[role]
  };
}

function createUserStore() {
  const { subscribe, set, update } = writable<CurrentUser>(makeLocalUser('Admin'));

  return {
    subscribe,
    loginAs: (role: UserRole) => set(makeLocalUser(role)),
    logout: () => set(makeLocalUser('Viewer')),
    setViewAs: (role: UserRole | null) => update((user) => ({ ...user, view_as: user.role === 'Admin' ? role : null }))
  };
}

export const currentUser = createUserStore();
