import type { ApiErrorBody } from '../types';

export class PlatformHttpError extends Error {
  status: number;
  code: string;
  detail?: Record<string, unknown>;

  constructor(status: number, body: ApiErrorBody) {
    super(body.message || `HTTP ${status}`);
    this.name = 'PlatformHttpError';
    this.status = status;
    this.code = body.code || `HTTP_${status}`;
    this.detail = body.detail;
  }
}

export async function apiRequest<T>(
  url: string,
  options?: RequestInit
): Promise<T> {
  const hasBody = options?.body !== undefined && options?.body !== null;
  const isFormData = options?.body instanceof FormData;
  const headers: Record<string, string> =
    hasBody && !isFormData ? { 'Content-Type': 'application/json' } : {};

  const res = await fetch(url, {
    ...options,
    headers: {
      ...headers,
      ...(options?.headers as Record<string, string> | undefined),
    },
  });

  if (!res.ok) {
    let parsed: ApiErrorBody = {
      code: `HTTP_${res.status}`,
      message: `请求失败 (${res.status})`,
    };
    try {
      const data = await res.json();
      if (data && typeof data === 'object') {
        parsed = {
          code: data.code || `HTTP_${res.status}`,
          message: data.message || data.detail || parsed.message,
          detail: typeof data.detail === 'object' ? data.detail : undefined,
        };
      }
    } catch {
      const text = await res.text().catch(() => '');
      if (text) parsed.message = text;
    }
    throw new PlatformHttpError(res.status, parsed);
  }

  return (await res.json()) as T;
}
