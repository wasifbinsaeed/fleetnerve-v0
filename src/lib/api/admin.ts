export type ActivityEntry = {
  id: string;
  description: string;
  actor_role: string;
  timestamp: string;
  status: 'success' | 'info' | 'failure';
  event_type?: string;
};

export type ReferenceStatus = {
  type: 'asset_hierarchy' | 'failure_codes';
  last_uploaded_at: string | null;
  row_count: number;
  version: string | null;
};

export async function getRecentActivity(limit = 6) {
  const cappedLimit = Math.min(6, Math.max(1, limit));
  const response = await fetch(`/api/admin/recent-activity?limit=${cappedLimit}`, {
    headers: { Accept: 'application/json' }
  });

  if (!response.ok) {
    throw new Error('Recent activity could not be loaded.');
  }

  return response.json() as Promise<ActivityEntry[]>;
}

export async function getReferenceStatus() {
  const response = await fetch('/api/admin/reference-data/status', {
    headers: { Accept: 'application/json' }
  });

  if (!response.ok) {
    return [
      { type: 'asset_hierarchy', last_uploaded_at: null, row_count: 0, version: null },
      { type: 'failure_codes', last_uploaded_at: null, row_count: 0, version: null }
    ] satisfies ReferenceStatus[];
  }

  return response.json() as Promise<ReferenceStatus[]>;
}
