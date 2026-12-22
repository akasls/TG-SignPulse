import { clearAuthToken, getAuthToken } from "./jwt";

export const API_BASE = import.meta.env.VITE_API_BASE || "/api";

// Coalesce concurrent identical GET requests and keep a tiny 3s read cache for
// static metadata routes (auto-cleared on any mutating request) for snappy tab switches.
const inFlightGetRequests = new Map<string, { promise: Promise<any>; waiters: number }>();
const shortReadCache = new Map<string, { exp: number; data: any }>();
let cacheVersion = 0;
const CACHEABLE_READ_PATHS = new Set([
  "/accounts",
  "/accounts/diagnostics",
  "/workflows",
  "/workflows/templates",
  "/config/settings",
  "/config/telegram",
  "/config/ai",
  "/config/runtime-status",
]);
const SHORT_READ_TTL_MS = 3000;
const SHORT_READ_MAX_ENTRIES = 64;
const DEFAULT_TIMEOUT_MS = 30_000;
const LONG_TIMEOUT_MS = 120_000;

export function clearReadCache(): void {
  cacheVersion += 1;
  shortReadCache.clear();
  // Drop pre-mutation in-flight GET entries so subsequent post-mutation GETs
  // never coalesce onto stale pre-mutation responses.
  inFlightGetRequests.clear();
}

function resolveRequestTimeoutMs(path: string): number {
  const prefixes = [
    "/workflows/ai-generate",
    "/workflows/inspect-target",
    "/accounts/status/check",
    "/accounts/login/",
    "/accounts/qr/",
    "/config/import/",
    "/config/ai/test",
    "/config/proxy/test",
    "/config/settings/test-captcha",
    "/config/settings/test-push",
    "/config/settings/detect-bot-chat-id",
  ];
  if (prefixes.some((p) => path.startsWith(p)) || path.includes("/nl-edit")) {
    return LONG_TIMEOUT_MS;
  }
  return DEFAULT_TIMEOUT_MS;
}

const toRecord = (headers?: HeadersInit): Record<string, string> => {
  if (!headers) return {};
  if (headers instanceof Headers) {
    return Object.fromEntries(headers.entries());
  }
  if (Array.isArray(headers)) {
    return Object.fromEntries(headers);
  }
  return headers as Record<string, string>;
};

async function executeRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const mergedHeaders: Record<string, string> = {
    ...toRecord(options.headers),
    "Content-Type": "application/json",
  };
  if (token) {
    mergedHeaders["Authorization"] = `Bearer ${token}`;
  }
  const controller = !options.signal ? new AbortController() : null;
  const timeoutMs = resolveRequestTimeoutMs(path);
  const timerId = controller
    ? setTimeout(() => controller.abort(), timeoutMs)
    : null;

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...options,
      signal: options.signal ?? controller?.signal,
      headers: mergedHeaders,
      cache: "no-store",
    });
  } catch (e: any) {
    if (e?.name === "AbortError" && controller) {
      const err: any = new Error("请求超时，请检查网络连接或稍后重试");
      err.code = "REQUEST_TIMEOUT";
      throw err;
    }
    throw e;
  } finally {
    if (timerId !== null) {
      clearTimeout(timerId);
    }
  }
  if (!res.ok) {
    let errorMessage = "请求失败";
    let errorCode: string | undefined;
    try {
      const errorData = await res.json();
      if (errorData && typeof errorData === "object") {
        const detail = errorData.detail;
        if (typeof detail === "string") {
          errorMessage = detail;
        } else if (Array.isArray(detail)) {
          errorMessage = detail.map((d: any) => d.msg || JSON.stringify(d)).join("; ");
        } else if (detail && typeof detail === "object") {
          errorMessage = JSON.stringify(detail);
        } else {
          errorMessage = errorData.message || JSON.stringify(errorData);
        }
        errorCode = errorData.code;
      } else {
        errorMessage = JSON.stringify(errorData);
      }
    } catch {
      try {
        errorMessage = (await res.text()) || "请求失败";
      } catch {
        // Ignore body read failures
      }
    }

    if (res.status === 401 && token) {
      clearReadCache();
      if (typeof window !== "undefined") {
        const currentToken = getAuthToken();
        if (currentToken === token) {
          clearAuthToken();
          window.location.href = "/login";
        }
      }
    }

    const err: any = new Error(errorMessage);
    err.status = res.status;
    if (errorCode) {
      err.code = errorCode;
    }
    throw err;
  }
  if (res.status === 204) {
    return {} as T;
  }
  return res.json();
}

export async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  if (method !== "GET") {
    clearReadCache();
  }
  const canDedupe = method === "GET" && !options.signal && !options.body;
  if (!canDedupe) {
    return executeRequest<T>(path, options, token);
  }
  const key = `${path}::${token || ""}`;
  const isCacheable = CACHEABLE_READ_PATHS.has(path);
  if (isCacheable) {
    const cached = shortReadCache.get(key);
    if (cached && cached.exp > Date.now()) {
      return structuredClone(cached.data) as T;
    }
  }
  const existing = inFlightGetRequests.get(key);
  if (existing) {
    existing.waiters += 1;
    return existing.promise.then((data) => structuredClone(data)) as Promise<T>;
  }
  const requestCacheVersion = cacheVersion;
  const entry = { promise: null as unknown as Promise<any>, waiters: 1 };
  const promise = executeRequest<T>(path, options, token)
    .then((data) => {
      if (isCacheable && requestCacheVersion === cacheVersion) {
        if (shortReadCache.size >= SHORT_READ_MAX_ENTRIES) {
          const oldestKey = shortReadCache.keys().next().value;
          if (oldestKey !== undefined) {
            shortReadCache.delete(oldestKey);
          }
        }
        shortReadCache.set(key, { exp: Date.now() + SHORT_READ_TTL_MS, data });
      }
      return data;
    })
    .finally(() => {
      if (inFlightGetRequests.get(key) === entry) {
        inFlightGetRequests.delete(key);
      }
    });
  entry.promise = promise;
  inFlightGetRequests.set(key, entry);
  return promise.then((data) =>
    isCacheable || entry.waiters > 1 ? structuredClone(data) : data
  ) as Promise<T>;
}
