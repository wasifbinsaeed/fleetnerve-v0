import type { PageLoad } from './$types';
import { defaultFilters } from '$lib/stores/filters';

export const load: PageLoad = ({ url }) => {
  return {
    initialFilters: {
      ...defaultFilters,
      dataset_version: url.searchParams.get('dataset_version') ?? '',
      asset_dataset_version: url.searchParams.get('asset_dataset_version') ?? '',
      year: url.searchParams.get('year') ?? '',
      month: url.searchParams.get('month') ?? '',
      system: url.searchParams.get('system') ?? ''
    }
  };
};
