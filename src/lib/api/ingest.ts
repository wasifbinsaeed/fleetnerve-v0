export type DatasetType = 'work_order' | 'fracas' | 'asset_hierarchy' | 'failure_codes';

export type PreviewResponse = {
  detected_columns: string[];
  sample_rows: Record<string, unknown>[];
  detected_type: DatasetType;
  detected_mapping: Record<string, string>;
  unmapped_headers: string[];
  raw_id: string;
};

export type CommitResponse = {
  upload_id: string;
  dataset_version: string;
  status: 'READY';
  row_count: number;
  rejected_count: number;
  duration_ms: number;
};

export type UploadStatusStep = 'uploading' | 'validating' | 'ingesting' | 'recomputing' | 'done' | 'error';

export type UploadStatusResponse = {
  step: UploadStatusStep;
  progress?: number;
  message?: string;
};

export class IngestApiError extends Error {
  status: number;
  body: unknown;

  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function readError(response: Response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function detailFrom(body: unknown) {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    return typeof detail === 'string' ? detail : JSON.stringify(detail);
  }
  return null;
}

export async function previewIngest(file: File, uploadedBy: string, signal?: AbortSignal) {
  const body = new FormData();
  body.append('file', file);
  body.append('uploaded_by', uploadedBy);

  const response = await fetch('/api/ingest/preview', {
    method: 'POST',
    body,
    signal
  });

  if (!response.ok) {
    const errorBody = await readError(response);
    const message = response.status === 415 ? 'Only CSV files are accepted.' : detailFrom(errorBody) ?? 'File preview failed.';
    throw new IngestApiError(response.status, message, errorBody);
  }

  return response.json() as Promise<PreviewResponse>;
}

export async function commitIngest(rawId: string, mapping: Record<string, string>, datasetType: DatasetType, uploadedBy: string) {
  const response = await fetch('/api/ingest/commit', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json'
    },
    body: JSON.stringify({
      raw_id: rawId,
      mapping,
      dataset_type: datasetType,
      uploaded_by: uploadedBy
    })
  });

  if (!response.ok) {
    const errorBody = await readError(response);
    if (response.status === 429) {
      const retryAfter = response.headers.get('Retry-After');
      const minutes = retryAfter ? Math.max(1, Math.ceil(Number(retryAfter) / 60)) : 1;
      throw new IngestApiError(response.status, `Upload limit reached. Try again in ${minutes} minutes.`, errorBody);
    }
    if (response.status === 400) {
      const body = errorBody as { rejected_count?: number; rejection_rate?: number } | null;
      const rejected = body?.rejected_count ?? 0;
      const rate = body?.rejection_rate !== undefined ? Math.round(body.rejection_rate * 100) : 10;
      throw new IngestApiError(
        response.status,
        `Upload blocked: ${rejected} rows rejected (${rate}%). Download rejection log to review.`,
        errorBody
      );
    }
    if (response.status === 422) {
      const detail = detailFrom(errorBody)?.toLowerCase() ?? '';
      const message = detail.includes('empty') || detail.includes('missing csv')
        ? 'The file appears to be empty. Check the file and try again.'
        : 'Mapping error - check your column assignments and try again.';
      throw new IngestApiError(response.status, message, errorBody);
    }
    throw new IngestApiError(response.status, detailFrom(errorBody) ?? 'Upload failed.', errorBody);
  }

  return response.json() as Promise<CommitResponse>;
}

export async function getUploadStatus(uploadId: string) {
  const response = await fetch(`/api/ingest/status/${encodeURIComponent(uploadId)}`, {
    headers: {
      Accept: 'application/json'
    }
  });

  if (!response.ok) {
    const errorBody = await readError(response);
    const message =
      response.status === 404
        ? 'Upload status unavailable. Check upload history for result.'
        : detailFrom(errorBody) ?? 'Upload status unavailable.';
    throw new IngestApiError(response.status, message, errorBody);
  }

  return response.json() as Promise<UploadStatusResponse>;
}
