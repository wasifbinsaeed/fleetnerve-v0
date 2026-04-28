import { redirect } from '@sveltejs/kit';

export function load({ url }) {
  const target = new URL('/admin/audit', url.origin);
  for (const [key, value] of url.searchParams.entries()) {
    target.searchParams.set(key, value);
  }
  throw redirect(307, `${target.pathname}${target.search}`);
}
