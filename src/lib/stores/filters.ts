import { writable } from 'svelte/store';
import type { DashboardFilters } from '$lib/api/analytics';

export const defaultFilters: DashboardFilters = {
  dataset_version: '',
  asset_dataset_version: '',
  year: '',
  month: '',
  system: ''
};

function createFilterStore() {
  const { subscribe, set, update } = writable<DashboardFilters>({ ...defaultFilters });

  return {
    subscribe,
    set,
    patch: (partial: Partial<DashboardFilters>) =>
      update((current) => ({
        ...current,
        ...partial,
        month: partial.year === '' ? '' : partial.month ?? current.month
      })),
    reset: () => set({ ...defaultFilters })
  };
}

export const filters = createFilterStore();
