export type User = { id: string; username: string; display_name: string; role: 'learner' | 'admin'; registered_at: string }

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string,
              public extra: Record<string, unknown> = {}) {
    super(message)
  }
}

export function csrf(): string {
  const prefix = 'training_csrf='
  return document.cookie.split(';').map(v => v.trim()).find(v => v.startsWith(prefix))?.slice(prefix.length) || ''
}

export async function api<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  if (options.method && !['GET', 'HEAD'].includes(options.method)) headers.set('X-CSRF-Token', csrf())
  const response = await fetch('/api/v1' + path, { ...options, headers, credentials: 'same-origin' })
  if (response.status === 204) return undefined as T
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    if (response.status === 401 && path !== '/auth/login') window.dispatchEvent(new Event('auth:expired'))
    const { code, message, ...extra } = (data || {}) as Record<string, unknown>
    throw new ApiError(response.status, String(code || 'request_failed'),
      String(message || '请求未完成，请重试'), extra)
  }
  return data as T
}

export function get<T = unknown>(path: string) {
  return api<T>(path)
}
export function post<T = unknown>(path: string, body?: unknown, options: RequestInit = {}) {
  return api<T>(path, { ...options, method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
}
export function put<T = unknown>(path: string, body?: unknown) {
  return api<T>(path, { method: 'PUT', body: body === undefined ? undefined : JSON.stringify(body) })
}
export function patch<T = unknown>(path: string, body?: unknown) {
  return api<T>(path, { method: 'PATCH', body: body === undefined ? undefined : JSON.stringify(body) })
}
