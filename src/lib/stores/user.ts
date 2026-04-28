import { writable } from 'svelte/store';

export type UserRole = 'Admin' | 'Analyst' | 'Viewer';

export type CurrentUser = {
  id: string;
  name: string;
  role: UserRole;
  viewAs: boolean;
};

export const currentUser = writable<CurrentUser>({
  id: 'local-admin',
  name: 'Admin',
  role: 'Admin',
  viewAs: false
});
