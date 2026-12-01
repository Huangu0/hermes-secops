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

  const rawText = await res.text().catch(() => '');
  const contentType = (res.headers.get('content-type') || '').toLowerCase();
  const trimmed = rawText.trimStart();
  const looksLikeHtml =
    contentType.includes('text/html') ||
    trimmed.startsWith('<!doctype') ||
    trimmed.startsWith('<!DOCTYPE') ||
    trimmed.startsWith('<html') ||
    trimmed.startsWith('<HTML');

  if (!res.ok) {
    let parsed: ApiErrorBody = {
      code: `HTTP_${res.status}`,
      message: `请求失败 (${res.status})`,
    };
    if (rawText && !looksLikeHtml) {
      try {
        const data = JSON.parse(rawText);
        if (data && typeof data === 'object') {
          parsed = {
            code: data.code || `HTTP_${res.status}`,
            message: data.message || data.detail || parsed.message,
            detail: typeof data.detail === 'object' ? data.detail : undefined,
          };
        }
      } catch {
        parsed.message = rawText.slice(0, 240);
      }
    } else if (looksLikeHtml) {
      parsed = {
        code: `HTTP_${res.status}`,
        message: `后端服务返回了 HTML 错误页 (${res.status})，请确认服务已启动或刷新重试`,
      };
    }
    throw new PlatformHttpError(res.status, parsed);
  }

  if (looksLikeHtml) {
    throw new PlatformHttpError(502, {
      code: 'INVALID_JSON_RESPONSE',
      message:
        '接口返回了 HTML 页面而非 JSON（常见原因：仅启动了纯静态前端未经过 /api 后端代理，或预览服务正在重启，请稍后刷新）',
    });
  }

  if (!trimmed) {
    return {} as T;
  }

  try {
    return JSON.parse(rawText) as T;
  } catch {
    throw new PlatformHttpError(502, {
      code: 'INVALID_JSON_RESPONSE',
      message: `接口返回了非法的 JSON 响应：${trimmed.slice(0, 120)}`,
    });
  }
}
