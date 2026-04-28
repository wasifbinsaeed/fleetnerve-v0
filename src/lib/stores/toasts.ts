import { writable } from 'svelte/store';

export type Toast = {
  id: string;
  tone: 'success' | 'error' | 'info';
  message: string;
};

function createToastStore() {
  const { subscribe, update } = writable<Toast[]>([]);

  return {
    subscribe,
    push: (message: string, tone: Toast['tone'] = 'success') => {
      const id = crypto.randomUUID();
      update((items) => [...items, { id, tone, message }]);
      window.setTimeout(() => {
        update((items) => items.filter((item) => item.id !== id));
      }, 4500);
    },
    dismiss: (id: string) => update((items) => items.filter((item) => item.id !== id))
  };
}

export const toasts = createToastStore();
