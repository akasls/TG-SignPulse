import type { Task, TaskLog, TokenResponse } from "./types";

const API_BASE = import.meta.env.VITE_API_BASE || "/api";

// Coalesce concurrent identical GET requests and keep a tiny 3s read cache for
// static metadata routes (auto-cleared on any mutating request) for snappy tab switches.
const inFlightGetRequests = new Map<string, Promise<any>>();
const shortReadCache = new Map<string, { exp: number; data: any }>();
const CACHEABLE_READ_PATHS = new Set([
  "/accounts",
  "/workflows",
  "/config/settings",
  "/config/telegram",
  "/config/ai",
  "/dashboard/runtime-status",
  "/web-chat/snippets",
]);
const SHORT_READ_TTL_MS = 3000;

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
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: mergedHeaders,
    cache: "no-store", // 禁用缓存，确保获取最新数据
  });
  if (!res.ok) {
    // 尝试解析 JSON 错误响应
    let errorMessage = "请求失败";
    let errorCode: string | undefined;
    try {
      const errorData = await res.json();
      if (errorData && typeof errorData === "object") {
        const detail = errorData.detail;
        if (typeof detail === "string") {
          errorMessage = detail;
        } else if (Array.isArray(detail)) {
          // FastAPI validation error format: [{loc, msg, type}]
          errorMessage = detail.map((d: any) => d.msg || JSON.stringify(d)).join('; ');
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
      // 如果不是 JSON，使用文本
      try {
        errorMessage = await res.text() || "请求失败";
      } catch {
        // 忽略
      }
    }

    // 如果是认证失败 (401) 且请求携带了 token，清除 token 并跳转到登录页
    // 注意：登录相关请求（不带 token）不应触发跳转
    if (res.status === 401 && token) {
      if (typeof window !== "undefined") {
        const currentToken = localStorage.getItem("tg-signer-token");
        if (currentToken === token) {
          localStorage.removeItem("tg-signer-token");
          window.location.href = "/";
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

async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  if (method !== "GET") {
    shortReadCache.clear();
  }
  const canDedupe = method === "GET" && !options.signal && !options.body;
  if (!canDedupe) {
    return executeRequest<T>(path, options, token);
  }
  const key = `${path}::${token || ""}`;
  if (CACHEABLE_READ_PATHS.has(path)) {
    const cached = shortReadCache.get(key);
    if (cached && cached.exp > Date.now()) {
      return structuredClone(cached.data) as T;
    }
  }
  const existing = inFlightGetRequests.get(key);
  if (existing) {
    return existing as Promise<T>;
  }
  const promise = executeRequest<T>(path, options, token)
    .then((data) => {
      if (CACHEABLE_READ_PATHS.has(path)) {
        shortReadCache.set(key, { exp: Date.now() + SHORT_READ_TTL_MS, data });
      }
      return data;
    })
    .finally(() => {
      inFlightGetRequests.delete(key);
    });
  inFlightGetRequests.set(key, promise);
  return promise;
}

// ============ 认证 ============

export const login = (payload: {
  username: string;
  password: string;
  totp_code?: string;
}) =>
  request<TokenResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const getMe = (token: string) =>
  request("/auth/me", {}, token);

export const resetTOTP = (payload: { username: string; password: string }) =>
  request<{ success: boolean; message: string }>("/auth/reset-totp", {
    method: "POST",
    body: JSON.stringify(payload),
  });


// ============ 账号管理（重构版）============

export interface LoginStartRequest {
  account_name: string;
  phone_number: string;
  proxy?: string;
}

export interface LoginStartResponse {
  phone_code_hash: string;
  phone_number: string;
  account_name: string;
  message: string;
}

export interface LoginVerifyRequest {
  account_name: string;
  phone_number: string;
  phone_code: string;
  phone_code_hash: string;
  password?: string;
  proxy?: string;
}

export interface LoginVerifyResponse {
  success: boolean;
  user_id?: number;
  first_name?: string;
  username?: string;
  message: string;
}

export interface QrLoginStartRequest {
  account_name: string;
  proxy?: string;
}

export interface QrLoginStartResponse {
  login_id: string;
  qr_uri: string;
  qr_image?: string | null;
  expires_at: string;
}

export interface QrLoginStatusResponse {
  status: string;
  expires_at?: string;
  message?: string;
  account?: AccountInfo | null;
  user_id?: number;
  first_name?: string;
  username?: string;
}

export interface QrLoginCancelResponse {
  success: boolean;
  message: string;
}

export interface QrLoginPasswordRequest {
  login_id: string;
  password: string;
}

export interface QrLoginPasswordResponse {
  success: boolean;
  message: string;
  account?: AccountInfo | null;
  user_id?: number;
  first_name?: string;
  username?: string;
}

export interface AccountInfo {
  name: string;
  session_file: string;
  exists: boolean;
  size: number;
  remark?: string | null;
  proxy?: string | null;
  tags?: string[];
  vars?: Record<string, string>;
  status?: "connected" | "invalid" | "checking" | "error" | string;
  status_message?: string | null;
  status_code?: string | null;
  status_checked_at?: string | null;
  needs_relogin?: boolean;
}

export interface AccountStatusCheckRequest {
  account_names?: string[];
  timeout_seconds?: number;
}

export interface AccountStatusItem {
  account_name: string;
  ok: boolean;
  status: "connected" | "invalid" | "error" | "not_found" | string;
  message?: string;
  code?: string;
  checked_at?: string;
  needs_relogin?: boolean;
  user_id?: number;
}

export interface AccountStatusCheckResponse {
  results: AccountStatusItem[];
}

export const startAccountLogin = (token: string, data: LoginStartRequest) =>
  request<LoginStartResponse>("/accounts/login/start", {
    method: "POST",
    body: JSON.stringify(data),
  }, token);

export const verifyAccountLogin = (token: string, data: LoginVerifyRequest) =>
  request<LoginVerifyResponse>("/accounts/login/verify", {
    method: "POST",
    body: JSON.stringify(data),
  }, token);

export const listAccounts = (token: string) =>
  request<{ accounts: AccountInfo[]; total: number }>("/accounts", {}, token);

export const checkAccountsStatus = (token: string, data: AccountStatusCheckRequest) =>
  request<AccountStatusCheckResponse>("/accounts/status/check", {
    method: "POST",
    body: JSON.stringify(data),
  }, token);

export const deleteAccount = (token: string, accountName: string) =>
  request<{ success: boolean; message: string }>(`/accounts/${accountName}`, {
    method: "DELETE",
  }, token);

export const checkAccountExists = (token: string, accountName: string) =>
  request<{ exists: boolean; account_name: string }>(`/accounts/${accountName}/exists`, {}, token);

export const updateAccount = (
  token: string,
  accountName: string,
  data: {
    new_account_name?: string | null;
    remark?: string | null;
    proxy?: string | null;
    tags?: string[] | null;
  }
) =>
  request<{ success: boolean; message: string; account?: AccountInfo | null }>(`/accounts/${accountName}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  }, token);

export const batchUpdateAccountTags = (
  token: string,
  payload: { account_names: string[]; tags: string[]; mode?: "add" | "set" | "remove" }
) =>
  request<{ ok: boolean; updated: number }>("/accounts/batch-tags", {
    method: "POST",
    body: JSON.stringify(payload),
  }, token);

export const batchUpdateAccountProxy = (
  token: string,
  payload: { account_names: string[]; proxy: string | null }
) =>
  request<{ ok: boolean; updated: number }>("/accounts/batch-proxy", {
    method: "POST",
    body: JSON.stringify(payload),
  }, token);

export interface AccountDiagnosticItem {
  account_name: string;
  bound_workflows: number;
  recent_runs: number;
  recent_success: number;
  recent_failed: number;
  success_rate: number | null;
  has_proxy: boolean;
  proxy_label: string;
  session_size_kb: number;
  warnings: string[];
}

export const getAccountsDiagnostics = (token: string) =>
  request<Record<string, AccountDiagnosticItem>>("/accounts/diagnostics", {}, token);

export const startQrLogin = (token: string, data: QrLoginStartRequest) =>
  request<QrLoginStartResponse>("/accounts/qr/start", {
    method: "POST",
    body: JSON.stringify(data),
  }, token);

export const getQrLoginStatus = (token: string, loginId: string) =>
  request<QrLoginStatusResponse>(`/accounts/qr/status?login_id=${encodeURIComponent(loginId)}`, {}, token);

export const cancelQrLogin = (token: string, loginId: string) =>
  request<QrLoginCancelResponse>("/accounts/qr/cancel", {
    method: "POST",
    body: JSON.stringify({ login_id: loginId }),
  }, token);

export const submitQrPassword = (token: string, data: QrLoginPasswordRequest) =>
  request<QrLoginPasswordResponse>("/accounts/qr/password", {
    method: "POST",
    body: JSON.stringify(data),
  }, token);

export const importAccountSessionString = (
  token: string,
  payload: {
    account_name: string;
    session_string: string;
    remark?: string | null;
    proxy?: string | null;
    overwrite?: boolean;
  }
) =>
  request<{ success: boolean; message: string; account: AccountInfo }>(
    "/accounts/import-session",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

// ============ 任务管理 ============

export const fetchTasks = (token: string) =>
  request<Task[]>("/tasks", {}, token);

export const createTask = (
  token: string,
  payload: { name: string; cron: string; account_id: number; enabled: boolean }
) =>
  request<Task>(
    "/tasks",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const updateTask = (
  token: string,
  id: number,
  payload: Partial<{ name: string; cron: string; enabled: boolean; account_id: number }>
) =>
  request<Task>(
    `/tasks/${id}`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
    token
  );

export const deleteTask = (token: string, id: number) =>
  request(`/tasks/${id}`, { method: "DELETE" }, token);

export const runTask = (token: string, id: number) =>
  request<TaskLog>(`/tasks/${id}/run`, { method: "POST" }, token);

export const fetchTaskLogs = (token: string, id: number, limit = 50) =>
  request<TaskLog[]>(`/tasks/${id}/logs?limit=${limit}`, {}, token);

// ============ 配置管理 ============

export const listConfigTasks = (token: string) =>
  request<{ sign_tasks: string[]; monitor_tasks: string[]; total: number }>("/config/tasks", {}, token);

export const exportSignTask = async (token: string, taskName: string, accountName?: string) => {
  const params = new URLSearchParams();
  if (accountName) params.append("account_name", accountName);
  const url = `${API_BASE}/config/export/sign/${taskName}${params.toString() ? `?${params.toString()}` : ""}`;
  const res = await fetch(url, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    let errorMessage = "Export failed";
    try {
      const errorData = await res.json();
      errorMessage = errorData.detail || errorData.message || JSON.stringify(errorData);
    } catch {
      errorMessage = await res.text() || "Export failed";
    }
    throw new Error(errorMessage);
  }
  return res.text();
};

export const importSignTask = (
  token: string,
  configJson: string,
  taskName?: string,
  accountName?: string
) =>
  request<{ success: boolean; task_name: string; message: string }>("/config/import/sign", {
    method: "POST",
    body: JSON.stringify({ config_json: configJson, task_name: taskName, account_name: accountName }),
  }, token);

export const exportAllConfigs = async (token: string) => {
  const res = await fetch(`${API_BASE}/config/export/all`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    let errorMessage = "Export failed";
    try {
      const errorData = await res.json();
      errorMessage = errorData.detail || errorData.message || JSON.stringify(errorData);
    } catch {
      errorMessage = await res.text() || "Export failed";
    }
    throw new Error(errorMessage);
  }
  return res.text();
};

export const importAllConfigs = (token: string, configJson: string, overwrite = false) =>
  request<{
    signs_imported: number;
    signs_skipped: number;
    monitors_imported: number;
    monitors_skipped: number;
    workflows_imported?: number;
    workflows_skipped?: number;
    settings_imported: number;
    errors: string[];
    message: string;
  }>("/config/import/all", {
    method: "POST",
    body: JSON.stringify({ config_json: configJson, overwrite }),
  }, token);

export const deleteSignConfig = (token: string, taskName: string, accountName?: string) => {
  const params = new URLSearchParams();
  if (accountName) params.append("account_name", accountName);
  const url = `/config/sign/${taskName}${params.toString() ? `?${params.toString()}` : ""}`;
  return request<{ success: boolean; message: string }>(url, {
    method: "DELETE",
  }, token);
};

// ============ 用户设置 ============

export const changePassword = (token: string, oldPassword: string, newPassword: string) =>
  request<{ success: boolean; message: string; access_token?: string }>("/user/password", {
    method: "PUT",
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
  }, token);

export const getTOTPStatus = (token: string) =>
  request<{ enabled: boolean; secret?: string }>("/user/totp/status", {}, token);

export const setupTOTP = (token: string) =>
  request<{ enabled: boolean; secret: string }>("/user/totp/setup", {
    method: "POST",
  }, token);

export const fetchTOTPQRCode = async (token: string) => {
  const res = await fetch(`${API_BASE}/user/totp/qrcode`, {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  if (!res.ok) {
    let errorMessage = "QR code fetch failed";
    try {
      const errorData = await res.json();
      errorMessage = errorData.detail || errorData.message || JSON.stringify(errorData);
    } catch {
      errorMessage = await res.text() || errorMessage;
    }
    throw new Error(errorMessage);
  }
  const blob = await res.blob();
  return window.URL.createObjectURL(blob);
};

export const enableTOTP = (token: string, totpCode: string) =>
  request<{ success: boolean; message: string }>("/user/totp/enable", {
    method: "POST",
    body: JSON.stringify({ totp_code: totpCode }),
  }, token);

export const disableTOTP = (token: string, totpCode: string) =>
  request<{ success: boolean; message: string }>("/user/totp/disable", {
    method: "POST",
    body: JSON.stringify({ totp_code: totpCode }),
  }, token);

export const changeUsername = (token: string, newUsername: string, password: string) =>
  request<ChangeUsernameResponse>("/user/username", {
    method: "PUT",
    body: JSON.stringify({ new_username: newUsername, password: password }),
  }, token);

// ============ AI 配置 ============

export interface AIConfig {
  has_config: boolean;
  base_url?: string;
  model?: string;
  api_key_masked?: string;
}

export interface ChangeUsernameResponse {
  success: boolean;
  message: string;
  access_token?: string;
}

export interface AITestResult {
  success: boolean;
  message: string;
  model_used?: string;
}

export const getAIConfig = (token: string) =>
  request<AIConfig>("/config/ai", {}, token);

export const saveAIConfig = (
  token: string,
  config: { api_key?: string; base_url?: string; model?: string }
) =>
  request<{ success: boolean; message: string }>("/config/ai", {
    method: "POST",
    body: JSON.stringify(config),
  }, token);

export const testAIConnection = (token: string) =>
  request<AITestResult>("/config/ai/test", {
    method: "POST",
  }, token);

export const deleteAIConfig = (token: string) =>
  request<{ success: boolean; message: string }>("/config/ai", {
    method: "DELETE",
  }, token);

// ============ 全局设置 ============

export interface GlobalSettings {
  sign_interval?: number | null;  // null 表示随机 1-120 秒
  log_retention_days?: number;    // 日志保留天数，默认 7
  data_dir?: string | null;
  global_proxy?: string | null;
  tg_global_concurrency?: number | null;
  web_chat_dialog_limit?: number | null;
  web_chat_message_limit?: number | null;
  web_chat_idle_ttl_seconds?: number | null;
  telegram_bot_notify_enabled?: boolean;
  telegram_bot_login_notify_enabled?: boolean;
  telegram_bot_task_failure_enabled?: boolean;
  telegram_bot_token?: string | null;
  telegram_bot_chat_id?: string | null;
  telegram_bot_message_thread_id?: number | null;
  notify_channel?: "telegram" | "bark" | "webhook" | string | null;
  notify_channels?: string[];
  notify_bark_url?: string | null;
  notify_webhook_url?: string | null;
  notify_webhook_preset?: "custom" | "serverchan" | "pushplus" | "ntfy" | "wecom" | "feishu" | "dingtalk" | string | null;
  notify_cooldown_minutes?: number | null;
  notify_quiet_hours?: string | null;
  notify_title_prefix?: string | null;
  control_bot_enabled?: boolean;
  daily_digest_enabled?: boolean;
  daily_digest_time?: string | null;
  account_health_check_enabled?: boolean;
  account_health_check_time?: string | null;
}

export interface RuntimeStatus {
  rss_mb: number;
  web_chat_connected: boolean;
  web_chat_active_account: string | null;
  web_chat_idle_seconds: number;
  active_monitor_workflows: number;
  active_workflow_runs: number;
  scheduled_jobs: number;
  uptime_seconds?: number;
  storage_mb?: number;
  expired_accounts_count?: number;
  failed_workflows_count?: number;
}

export interface StorageCategoryStat {
  key: string;
  label: string;
  bytes: number;
  file_count: number;
}

export interface StorageStatsResponse {
  workdir: string;
  total_bytes: number;
  total_mb: number;
  file_count: number;
  reclaimable_bytes: number;
  categories: StorageCategoryStat[];
}

export const getRuntimeStatus = (token: string) =>
  request<RuntimeStatus>("/config/runtime-status", {}, token);

export const getStorageStats = (token: string) =>
  request<StorageStatsResponse>("/config/storage-stats", {}, token);

export const runStorageCleanup = (
  token: string,
  payload?: { clear_cache?: boolean; trim_history_days?: number | null; vacuum_db?: boolean }
) =>
  request<{
    ok: boolean;
    freed_bytes: number;
    removed_files: number;
    pruned_entries: number;
    vacuumed: boolean;
    stats: StorageStatsResponse;
  }>(
    "/config/storage-cleanup",
    {
      method: "POST",
      body: JSON.stringify(payload || { clear_cache: true, vacuum_db: true }),
    },
    token
  );

export const releaseRuntimeResources = (token: string) =>
  request<{
    ok: boolean;
    before_rss_mb: number;
    after_rss_mb: number;
    status: RuntimeStatus;
  }>("/config/runtime-release", { method: "POST" }, token);

export const testProxyConnectivity = (token: string, proxy?: string | null) =>
  request<{ ok: boolean; latency_ms?: number | null; message: string }>(
    "/config/proxy/test",
    {
      method: "POST",
      body: JSON.stringify({ proxy: proxy || null }),
    },
    token
  );

export const triggerDailyDigest = (token: string) =>
  request<{ success: boolean; message: string }>(
    "/config/digest/send",
    { method: "POST" },
    token
  );

export const getGlobalSettings = (token: string) =>
  request<GlobalSettings>("/config/settings", {}, token);

export const saveGlobalSettings = (token: string, settings: GlobalSettings) =>
  request<{ success: boolean; message: string }>("/config/settings", {
    method: "POST",
    body: JSON.stringify(settings),
  }, token);

export const testPushNotification = (
  token: string,
  payload?: {
    notify_channel?: string | null;
    telegram_bot_token?: string | null;
    telegram_bot_chat_id?: string | null;
    telegram_bot_message_thread_id?: number | null;
    notify_bark_url?: string | null;
    notify_webhook_url?: string | null;
  }
) =>
  request<{ success: boolean; message: string }>(
    "/config/settings/test-push",
    {
      method: "POST",
      body: JSON.stringify(payload || {}),
    },
    token
  );

// ============ Telegram API 配置 ============

export interface TelegramConfig {
  api_id: string;
  api_hash: string;
  is_custom: boolean;
  default_api_id: string;
  default_api_hash: string;
}

export const getTelegramConfig = (token: string) =>
  request<TelegramConfig>("/config/telegram", {}, token);

export const saveTelegramConfig = (
  token: string,
  config: { api_id: string; api_hash: string }
) =>
  request<{ success: boolean; message: string }>("/config/telegram", {
    method: "POST",
    body: JSON.stringify(config),
  }, token);

export const resetTelegramConfig = (token: string) =>
  request<{ success: boolean; message: string }>("/config/telegram", {
    method: "DELETE",
  }, token);

// ============ 账号日志 ============

export interface AccountLog {
  id: number;
  account_name: string;
  task_name: string;
  message: string;
  summary?: string;
  bot_message?: string;
  success: boolean;
  created_at: string;
}

export const getAccountLogs = (token: string, accountName: string, limit: number = 100) =>
  request<AccountLog[]>(`/accounts/${accountName}/logs?limit=${limit}`, {}, token);

export const getRecentAccountLogs = (token: string, limit: number = 50) =>
  request<AccountLog[]>(`/accounts/logs/recent?limit=${limit}`, {}, token);

export const clearRecentAccountLogs = (token: string) =>
  request<{ success: boolean; cleared: number; message: string; code?: string }>(
    "/accounts/logs/clear",
    { method: "POST" },
    token
  );

export const clearAccountLogs = (token: string, accountName: string) =>
  request<{ success: boolean; cleared: number; message: string; code?: string }>(
    `/accounts/${accountName}/logs/clear`,
    { method: "POST" },
    token
  );

export const exportAccountLogs = async (token: string, accountName: string) => {
  const res = await fetch(`${API_BASE}/accounts/${accountName}/logs/export`, {
    headers: {
      Authorization: `Bearer ${token}`,
    },
  });
  if (!res.ok) throw new Error("Export failed");
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `logs_${accountName}.txt`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
};

// ============ 控制台日志 ============

export interface LoginAuditLog {
  id: number;
  username: string;
  ip_address?: string | null;
  user_agent?: string | null;
  detail?: string | null;
  success: boolean;
  created_at: string;
}

export interface TaskHistoryLog {
  id: number;
  account_name: string;
  task_name: string;
  message: string;
  summary?: string | null;
  bot_message?: string | null;
  success: boolean;
  created_at: string;
  flow_line_count: number;
}

export interface TaskHistoryLogDetail extends TaskHistoryLog {
  flow_logs: string[];
  flow_truncated: boolean;
  last_target_message?: string | null;
}

export const getLoginAuditLogs = (
  token: string,
  options?: {
    limit?: number;
    date?: string;
  }
) => {
  const params = new URLSearchParams();
  if (options?.limit) params.append("limit", String(options.limit));
  if (options?.date) params.append("date", options.date);
  const query = params.toString();
  return request<LoginAuditLog[]>(`/logs/login${query ? `?${query}` : ""}`, {}, token);
};

export const clearLoginAuditLogs = (token: string) =>
  request<{ success: boolean; cleared: number; message: string }>(
    "/logs/login/clear",
    { method: "POST" },
    token
  );

export const deleteLoginAuditLog = (token: string, logId: number) =>
  request<{ success: boolean; message: string }>(
    `/logs/login/${logId}`,
    { method: "DELETE" },
    token
  );

export const getTaskHistoryLogs = (
  token: string,
  options?: {
    limit?: number;
    account_name?: string;
    date?: string;
  }
) => {
  const params = new URLSearchParams();
  if (options?.limit) params.append("limit", String(options.limit));
  if (options?.account_name) params.append("account_name", options.account_name);
  if (options?.date) params.append("date", options.date);
  const query = params.toString();
  return request<TaskHistoryLog[]>(`/logs/tasks${query ? `?${query}` : ""}`, {}, token);
};

export const getTaskHistoryLogDetail = (
  token: string,
  options: {
    account_name: string;
    task_name: string;
    created_at: string;
  }
) => {
  const params = new URLSearchParams();
  params.append("account_name", options.account_name);
  params.append("task_name", options.task_name);
  params.append("created_at", options.created_at);
  return request<TaskHistoryLogDetail>(`/logs/tasks/item?${params.toString()}`, {}, token);
};

export const clearTaskHistoryLogs = (token: string) =>
  request<{ success: boolean; cleared: number; message: string }>(
    "/logs/tasks/clear",
    { method: "POST" },
    token
  );

export const deleteTaskHistoryLog = (
  token: string,
  options: {
    account_name: string;
    task_name: string;
    created_at: string;
  }
) => {
  const params = new URLSearchParams();
  params.append("account_name", options.account_name);
  params.append("task_name", options.task_name);
  params.append("created_at", options.created_at);
  return request<{ success: boolean; message: string }>(
    `/logs/tasks/item?${params.toString()}`,
    { method: "DELETE" },
    token
  );
};

export interface DailyLogStatItem {
  date: string;
  label: string;
  success: number;
  failed: number;
  total: number;
}

export const getDailyTaskStats = (token: string, days: number = 7) =>
  request<DailyLogStatItem[]>(`/logs/stats/daily?days=${encodeURIComponent(String(days))}`, {}, token);

export interface LedgerPointItem {
  date: string;
  raw: string;
  num?: number | null;
}

export interface PointsLedgerItem {
  account_name: string;
  workflow_id: string;
  workflow_name: string;
  latest_raw: string;
  latest_num?: number | null;
  unit: string;
  previous_num?: number | null;
  delta?: number | null;
  success_runs: number;
  total_runs: number;
  streak_days: number;
  last_updated: string;
  recent_points: LedgerPointItem[];
}

export const getPointsLedger = (token: string, accountName?: string) => {
  const params = new URLSearchParams();
  if (accountName) params.append("account_name", accountName);
  const q = params.toString();
  return request<PointsLedgerItem[]>(`/logs/ledger${q ? `?${q}` : ""}`, {}, token);
};

export const exportPointsLedgerCsv = async (token: string, accountName?: string): Promise<Blob> => {
  const params = new URLSearchParams();
  if (accountName) params.append("account_name", accountName);
  const q = params.toString();
  const res = await fetch(`${API_BASE}/logs/ledger/export${q ? `?${q}` : ""}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return res.blob();
};

export const exportTaskLogsCsv = async (
  token: string,
  options?: {
    account_name?: string;
    date?: string;
    task_name?: string;
    status_filter?: string;
    limit?: number;
  }
): Promise<Blob> => {
  const params = new URLSearchParams();
  if (options?.limit) params.append("limit", String(options.limit));
  if (options?.account_name) params.append("account_name", options.account_name);
  if (options?.date) params.append("date", options.date);
  if (options?.task_name) params.append("task_name", options.task_name);
  if (options?.status_filter) params.append("status_filter", options.status_filter);
  const q = params.toString();
  const res = await fetch(`${API_BASE}/logs/tasks/export${q ? `?${q}` : ""}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return res.blob();
};

// ============ 签到任务管理 ============

export interface SignTaskChat {
  chat_id: number;
  name: string;
  actions: any[];
  delete_after?: number;
  action_interval: number;
  message_thread_id?: number;
}

export interface LastRunInfo {
  time: string;
  success: boolean;
  message?: string;
}

export interface SignTask {
  name: string;
  account_name: string;
  account_names?: string[];
  sign_at: string;
  chats: SignTaskChat[];
  random_seconds: number;
  sign_interval: number;
  enabled: boolean;
  last_run?: LastRunInfo | null;
  execution_mode?: "fixed" | "range" | "listen";
  range_start?: string;
  range_end?: string;
  notify_on_failure?: boolean;
  task_group_id?: string;
  last_run_account_name?: string;
}

export interface CreateSignTaskRequest {
  name: string;
  account_name: string;
  account_names?: string[];
  sign_at: string;
  chats: SignTaskChat[];
  random_seconds?: number;
  sign_interval?: number;
  execution_mode?: "fixed" | "range" | "listen";
  range_start?: string;
  range_end?: string;
  notify_on_failure?: boolean;
}

export interface UpdateSignTaskRequest {
  account_names?: string[];
  sign_at?: string;
  chats?: SignTaskChat[];
  random_seconds?: number;
  sign_interval?: number;
  execution_mode?: "fixed" | "range" | "listen";
  range_start?: string;
  range_end?: string;
  notify_on_failure?: boolean;
}

export interface ChatInfo {
  id: number;
  title?: string;
  username?: string;
  type: string;
  first_name?: string;
}

export interface ChatSearchResponse {
  items: ChatInfo[];
  total: number;
  limit: number;
  offset: number;
}

export async function listSignTasks(token: string, accountName?: string, forceRefresh?: boolean): Promise<SignTask[]> {
  const params = new URLSearchParams();
  if (accountName) params.append('account_name', accountName);
  if (forceRefresh) params.append('force_refresh', 'true');
  if (!accountName) params.append('aggregate', 'true');
  const url = `/sign-tasks${params.toString() ? `?${params.toString()}` : ''}`;
  return request<SignTask[]>(url, {}, token);
}

export const getSignTask = (token: string, name: string, accountName?: string) => {
  const params = new URLSearchParams();
  if (accountName) params.append("account_name", accountName);
  const url = `/sign-tasks/${encodeURIComponent(name)}${params.toString() ? `?${params.toString()}` : ""}`;
  return request<SignTask>(url, {}, token);
};

export const createSignTask = (token: string, data: CreateSignTaskRequest) =>
  request<SignTask>("/sign-tasks", {
    method: "POST",
    body: JSON.stringify(data),
  }, token);

export const updateSignTask = (token: string, name: string, data: UpdateSignTaskRequest, accountName?: string) =>
  request<SignTask>(`/sign-tasks/${encodeURIComponent(name)}${accountName ? `?account_name=${encodeURIComponent(accountName)}` : ''}`, {
    method: "PUT",
    body: JSON.stringify(data),
  }, token);

export const deleteSignTask = (token: string, name: string, accountName?: string) =>
  request<{ ok: boolean }>(`/sign-tasks/${encodeURIComponent(name)}${accountName ? `?account_name=${encodeURIComponent(accountName)}` : ''}`, {
    method: "DELETE",
  }, token);

export const runSignTask = (token: string, name: string, accountName: string) =>
  request<{ success: boolean; output: string; error: string }>(`/sign-tasks/${encodeURIComponent(name)}/run?account_name=${encodeURIComponent(accountName)}`, {
    method: "POST",
  }, token);

export interface SignTaskRunStatus {
  run_id: string;
  state: "idle" | "stale" | "running" | "finished" | string;
  success?: boolean | null;
  error?: string;
  output?: string;
  started_at?: string | null;
  finished_at?: string | null;
}

export const startSignTaskRun = (token: string, name: string, accountName: string) =>
  request<SignTaskRunStatus>(`/sign-tasks/${encodeURIComponent(name)}/run/start?account_name=${encodeURIComponent(accountName)}`, {
    method: "POST",
  }, token);

export const getSignTaskRunStatus = (
  token: string,
  name: string,
  accountName: string,
  runId?: string
) => {
  const params = new URLSearchParams();
  params.append("account_name", accountName);
  if (runId) params.append("run_id", runId);
  return request<SignTaskRunStatus>(
    `/sign-tasks/${encodeURIComponent(name)}/run/status?${params.toString()}`,
    {},
    token
  );
};

export const getAccountChats = (token: string, accountName: string, forceRefresh?: boolean) =>
  request<ChatInfo[]>(`/sign-tasks/chats/${encodeURIComponent(accountName)}${forceRefresh ? '?force_refresh=true' : ''}`, {}, token);

export const searchAccountChats = (
  token: string,
  accountName: string,
  query: string,
  limit: number = 50,
  offset: number = 0
) => {
  const params = new URLSearchParams();
  params.append("q", query);
  params.append("limit", String(limit));
  params.append("offset", String(offset));
  return request<ChatSearchResponse>(`/sign-tasks/chats/${encodeURIComponent(accountName)}/search?${params.toString()}`, {}, token);
};

export const getSignTaskLogs = (token: string, name: string, accountName?: string) => {
    const params = new URLSearchParams();
    if (accountName) params.append("account_name", accountName);
    const url = `/sign-tasks/${encodeURIComponent(name)}/logs${params.toString() ? `?${params.toString()}` : ""}`;
    return request<string[]>(url, {}, token);
};

export interface SignTaskHistoryItem {
  time: string;
  success: boolean;
  message?: string;
  flow_logs?: string[];
  flow_truncated?: boolean;
  flow_line_count?: number;
  account_name?: string;
  last_target_message?: string;
}

export const getSignTaskHistory = (
  token: string,
  name: string,
  accountName?: string,
  limit: number = 20
) => {
  const params = new URLSearchParams();
  if (accountName) params.append("account_name", accountName);
  params.append("limit", String(limit));
  return request<SignTaskHistoryItem[]>(
    `/sign-tasks/${encodeURIComponent(name)}/history?${params.toString()}`,
    {},
    token
  );
};

// ============ 工作流管理 ============

export type WorkflowStepType =
  | "start_bot"
  | "auto_join_required"
  | "join_chat"
  | "verify_group"
  | "send_message"
  | "click_button"
  | "check_result"
  | "condition"
  | "switch_target"
  | "wait"
  | "forward_message"
  | "push_notify"
  | "reply_message"
  | "ai_reply"
  | "http_request";

export type WorkflowCategory = "scheduled" | "monitor" | "workflow";

export interface WorkflowMonitorConfig {
  listen_chats: string;
  keywords: string;
  exclude_keywords: string;
  match_mode: "contains" | "exact" | "regex";
  case_sensitive: boolean;
  ignore_self: boolean;
  ignore_bots: boolean;
  cooldown_seconds: number;
  quiet_hours?: string;
}

export interface WorkflowEdge {
  id: string;
  source: string;
  target: string;
}

export interface WorkflowStep {
  id: string;
  type: WorkflowStepType;
  enabled: boolean;
  delay_after?: string;
  retry_count?: number;
  on_error?: "stop" | "continue";
  x?: number;
  y?: number;
  // start_bot (legacy)
  bot_url?: string;
  wait_reply_seconds?: number;
  // auto_join_required & join_chat
  target?: string;
  auto_extract_from_reply?: boolean;
  verify_button_text?: string;
  resend_start_after_join?: boolean;
  auto_verify_group?: boolean;
  verify_timeout?: number;
  use_ai_verify?: boolean;
  join_interval?: string;
  wait_timeout?: number;
  max_joins?: number;
  ignore_errors?: boolean;
  // join_chat
  targets?: string;
  // verify_group
  verify_keywords?: string;
  use_ai?: boolean;
  ai_prompt?: string;
  // check_result
  success_keywords?: string;
  failure_keywords?: string;
  extract_regex?: string;
  save_as?: string;
  // http_request
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE" | string;
  url?: string;
  headers?: string;
  timeout?: number;
  extract_path?: string;
  expect_status?: string;
  // send_message
  text?: string;
  reply_to_trigger?: boolean;
  // click_button
  button_text?: string;
  optional?: boolean;
  // forward_message
  target_chat?: string;
  mode?: "forward" | "copy";
  copy_prefix?: string;
  // push_notify
  channel?: "default" | "telegram" | "bark" | "webhook";
  title?: string;
  body?: string;
  include_url?: boolean;
  // reply_message
  quote_trigger?: boolean;
  // ai_reply
  prompt?: string;
  action?: "reply" | "forward" | "push";
  // condition
  operator?: "contains" | "not_contains" | "regex";
  keywords?: string;
  on_match?: "continue" | "stop_success";
  true_step_id?: string;
  false_step_id?: string;
  // switch_target
  auto_start?: boolean;
  // wait (legacy)
  seconds?: string;
}

export interface WorkflowLastRun {
  run_id?: string;
  state: string;
  success?: boolean | null;
  total_accounts: number;
  success_count: number;
  failed_count: number;
  started_at?: string | null;
  finished_at?: string | null;
}

export type WorkflowTriggerMode = "manual" | "daily" | "range" | "interval" | "monitor";

export interface WorkflowItem {
  id: string;
  name: string;
  description: string;
  category?: WorkflowCategory;
  target_bot?: string;
  target_bots?: string[];
  target_interval?: string;
  continue_on_target_error?: boolean;
  auto_start_target?: boolean;
  account_names: string[];
  account_interval: string;
  trigger_mode?: WorkflowTriggerMode;
  schedule_time?: string;
  daily_times?: string[];
  range_start?: string;
  range_end?: string;
  interval_minutes?: number;
  quiet_hours?: string;
  schedule_days?: number[];
  retry_failed_after_minutes?: number;
  max_consecutive_failures?: number;
  consecutive_failures?: number;
  webhook_enabled?: boolean;
  webhook_secret?: string;
  next_run_at?: string | null;
  monitor_config?: WorkflowMonitorConfig;
  monitor_active?: boolean;
  enabled?: boolean;
  pinned?: boolean;
  steps: WorkflowStep[];
  edges?: WorkflowEdge[];
  created_at: string;
  updated_at: string;
  is_running: boolean;
  last_run?: WorkflowLastRun | null;
}

export interface WorkflowTemplate {
  id: string;
  category?: WorkflowCategory;
  tags?: string[];
  name_zh: string;
  name_en: string;
  description_zh: string;
  description_en: string;
  trigger_mode?: WorkflowTriggerMode;
  schedule_time?: string;
  range_start?: string;
  range_end?: string;
  auto_start_target?: boolean;
  target_bot?: string;
  target_bots?: string[];
  monitor_config?: WorkflowMonitorConfig;
  steps: WorkflowStep[];
}

export interface WorkflowAccountResult {
  account_name: string;
  status: "pending" | "running" | "success" | "failed" | "cancelled" | string;
  error: string;
  extracted?: string;
  steps_completed: number;
  steps_total: number;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface WorkflowRunStatus {
  workflow_id: string;
  workflow_name?: string;
  run_id: string;
  state: "idle" | "running" | "finished" | "cancelled" | string;
  success?: boolean | null;
  total_accounts: number;
  success_count: number;
  failed_count: number;
  started_at?: string | null;
  finished_at?: string | null;
  logs: string[];
  account_results: WorkflowAccountResult[];
}

export interface WorkflowHistoryItem {
  run_id: string;
  state: string;
  success: boolean;
  total_accounts: number;
  success_count: number;
  failed_count: number;
  started_at?: string | null;
  finished_at?: string | null;
  account_results: WorkflowAccountResult[];
  logs: string[];
}

export interface SaveWorkflowPayload {
  name: string;
  description?: string;
  category?: WorkflowCategory;
  target_bot?: string;
  target_bots?: string[];
  target_interval?: string;
  continue_on_target_error?: boolean;
  auto_start_target?: boolean;
  account_names: string[];
  account_interval?: string;
  trigger_mode?: WorkflowTriggerMode;
  schedule_time?: string;
  daily_times?: string[];
  range_start?: string;
  range_end?: string;
  interval_minutes?: number;
  quiet_hours?: string;
  schedule_days?: number[];
  retry_failed_after_minutes?: number;
  max_consecutive_failures?: number;
  webhook_enabled?: boolean;
  next_run_at?: string | null;
  monitor_config?: WorkflowMonitorConfig;
  enabled?: boolean;
  pinned?: boolean;
  steps: WorkflowStep[];
  edges?: WorkflowEdge[];
}

export const listWorkflows = (token: string) =>
  request<WorkflowItem[]>("/workflows", {}, token);

export const listWorkflowTemplates = (token: string) =>
  request<WorkflowTemplate[]>("/workflows/templates", {}, token);

export const createWorkflowFromTemplate = (
  token: string,
  templateId: string,
  payload?: {
    name?: string;
    target_bot?: string;
    target_bots?: string[];
    account_names?: string[];
    schedule_time?: string;
    range_start?: string;
    range_end?: string;
    keywords?: string;
    listen_chats?: string;
    enabled?: boolean;
  }
) =>
  request<WorkflowItem>(
    `/workflows/from-template/${encodeURIComponent(templateId)}`,
    {
      method: "POST",
      body: JSON.stringify(payload || {}),
    },
    token
  );

export const createWorkflow = (token: string, payload: SaveWorkflowPayload) =>
  request<WorkflowItem>(
    "/workflows",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const updateWorkflow = (
  token: string,
  workflowId: string,
  payload: Partial<SaveWorkflowPayload>
) =>
  request<WorkflowItem>(
    `/workflows/${encodeURIComponent(workflowId)}`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
    token
  );

export const deleteWorkflow = (token: string, workflowId: string) =>
  request<{ ok: boolean }>(
    `/workflows/${encodeURIComponent(workflowId)}`,
    { method: "DELETE" },
    token
  );

export const duplicateWorkflow = (token: string, workflowId: string) =>
  request<WorkflowItem>(
    `/workflows/${encodeURIComponent(workflowId)}/duplicate`,
    { method: "POST" },
    token
  );

export const startWorkflowRun = (
  token: string,
  workflowId: string,
  accountNames?: string[]
) =>
  request<WorkflowRunStatus>(
    `/workflows/${encodeURIComponent(workflowId)}/run/start`,
    {
      method: "POST",
      body: JSON.stringify(accountNames ? { account_names: accountNames } : {}),
    },
    token
  );

export const stopWorkflowRun = (token: string, workflowId: string) =>
  request<WorkflowRunStatus>(
    `/workflows/${encodeURIComponent(workflowId)}/run/stop`,
    { method: "POST" },
    token
  );

export const getWorkflowRunStatus = (token: string, workflowId: string) =>
  request<WorkflowRunStatus>(
    `/workflows/${encodeURIComponent(workflowId)}/run/status`,
    {},
    token
  );

export const getWorkflowHistory = (
  token: string,
  workflowId: string,
  limit: number = 20
) =>
  request<WorkflowHistoryItem[]>(
    `/workflows/${encodeURIComponent(workflowId)}/history?limit=${limit}`,
    {},
    token
  );

export interface WorkflowInspectMessage {
  id: number;
  text: string;
  buttons: string[];
  date: string;
}

export interface WorkflowInspectTargetResult {
  chat_id: number | string;
  chat_title: string;
  username: string;
  messages: WorkflowInspectMessage[];
  buttons: string[];
}

export const previewMonitorRule = (
  token: string,
  payload: {
    monitor_config: Partial<WorkflowMonitorConfig>;
    sample_text: string;
    is_self?: boolean;
    is_bot?: boolean;
  }
) =>
  request<{ matched: boolean; match_info?: { keyword: string; match: string; group1: string } | null }>(
    "/workflows/test-monitor-preview",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const inspectWorkflowTarget = (
  token: string,
  payload: { account_name: string; target: string; limit?: number }
) =>
  request<WorkflowInspectTargetResult>(
    "/workflows/inspect-target",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const exportSingleWorkflow = (token: string, workflowId: string) =>
  request<Record<string, any>>(
    `/workflows/${encodeURIComponent(workflowId)}/export`,
    {},
    token
  );

export interface WorkflowBatchActionResult {
  action: "enable" | "disable" | "delete" | "export" | string;
  affected: number;
  missing: string[];
  items: Record<string, any>[];
}

export const batchWorkflowAction = (
  token: string,
  payload: { workflow_ids: string[]; action: "enable" | "disable" | "delete" | "export" }
) =>
  request<WorkflowBatchActionResult>(
    "/workflows/batch-action",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export interface ImportWorkflowsBatchResult {
  imported: number;
  skipped: number;
  renamed: number;
  created_ids: string[];
  errors: string[];
}

export const importWorkflowsBatch = (
  token: string,
  payload: { workflows: Record<string, any>[]; conflict_mode: "rename" | "skip" | "overwrite" }
) =>
  request<ImportWorkflowsBatchResult>(
    "/workflows/import-batch",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export interface ScheduleHourBucket {
  hour: number;
  label: string;
  count: number;
  workflow_ids: string[];
}

export interface ScheduleConflictCluster {
  window: string;
  count: number;
  workflow_ids: string[];
  workflow_names: string[];
}

export interface ScheduleOverviewItem {
  id: string;
  name: string;
  trigger_mode: "daily" | "range" | string;
  schedule_time: string;
  range_start: string;
  range_end: string;
  schedule_days: number[];
  next_run_at?: string | null;
  start_minute: number;
  end_minute: number;
  hour: number;
  accounts_count: number;
  targets_count: number;
}

export interface ScheduleOverviewResponse {
  total_scheduled: number;
  daily_count: number;
  range_count: number;
  peak_hour: number | null;
  peak_count: number;
  hours: ScheduleHourBucket[];
  conflicts: ScheduleConflictCluster[];
  items: ScheduleOverviewItem[];
}

export interface StaggerSchedulesResponse {
  gap_minutes: number;
  updated_count: number;
  changes: { id: string; name: string; before: string; after: string }[];
}

export const getWorkflowScheduleOverview = (token: string) =>
  request<ScheduleOverviewResponse>("/workflows/schedule-overview", {}, token);

export const staggerWorkflowSchedules = (token: string, gapMinutes: number = 5) =>
  request<StaggerSchedulesResponse>(
    "/workflows/stagger-schedules",
    {
      method: "POST",
      body: JSON.stringify({ gap_minutes: gapMinutes }),
    },
    token
  );

export interface WorkflowMacroItem {
  id: string;
  name: string;
  description: string;
  category: WorkflowCategory | string;
  builtin: boolean;
  steps: WorkflowStep[];
  created_at?: string;
}

export const listWorkflowMacros = (token: string) =>
  request<WorkflowMacroItem[]>("/workflows/macros", {}, token);

export const createWorkflowMacro = (
  token: string,
  payload: {
    name: string;
    description?: string;
    category?: WorkflowCategory | string;
    steps: WorkflowStep[];
  }
) =>
  request<WorkflowMacroItem>(
    "/workflows/macros",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const deleteWorkflowMacro = (token: string, macroId: string) =>
  request<{ ok: boolean; id: string }>(
    `/workflows/macros/${encodeURIComponent(macroId)}`,
    { method: "DELETE" },
    token
  );

export interface AIGenerateWorkflowResult {
  draft: WorkflowItem;
  mode: "ai" | "local" | string;
  summary: string;
  warnings: string[];
}

export const aiGenerateWorkflow = (
  token: string,
  payload: { prompt: string; preferred_category?: WorkflowCategory }
) =>
  request<AIGenerateWorkflowResult>(
    "/workflows/ai-generate",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export interface NLEditWorkflowResult {
  workflow: WorkflowItem;
  change_summary: string;
  mode: "ai" | "local" | string;
  applied: boolean;
  warnings: string[];
}

export const nlEditWorkflow = (
  token: string,
  workflowId: string,
  payload: { prompt: string; apply?: boolean }
) =>
  request<NLEditWorkflowResult>(
    `/workflows/${encodeURIComponent(workflowId)}/nl-edit`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export interface WorkflowHealthCheckItem {
  level: "ok" | "warning" | "error";
  title: string;
  detail: string;
}

export interface WorkflowHealthReport {
  ok: boolean;
  checks: WorkflowHealthCheckItem[];
}

export const validateWorkflowHealth = (token: string, workflowId: string) =>
  request<WorkflowHealthReport>(
    `/workflows/${encodeURIComponent(workflowId)}/validate`,
    { method: "POST" },
    token
  );

export interface WorkflowFailureFinding {
  code: string;
  severity: "high" | "medium" | "low" | "info" | string;
  title: string;
  explanation: string;
  occurrences: number;
  affected_accounts: string[];
  sample_error: string;
  patch_id: string | null;
  patch_label: string | null;
  action_hint: "open_accounts" | "open_settings" | "open_dry_run" | null | string;
}

export interface WorkflowDiagnosisReport {
  workflow_id: string;
  analyzed_runs: number;
  failed_samples: number;
  healthy: boolean;
  findings: WorkflowFailureFinding[];
}

export const diagnoseWorkflowFailures = (token: string, workflowId: string) =>
  request<WorkflowDiagnosisReport>(
    `/workflows/${encodeURIComponent(workflowId)}/diagnose`,
    {},
    token
  );

export const applyWorkflowAutoFix = (
  token: string,
  workflowId: string,
  patchId: string
) =>
  request<{ ok: boolean; patch_id: string; summary: string; workflow: WorkflowItem }>(
    `/workflows/${encodeURIComponent(workflowId)}/auto-fix`,
    {
      method: "POST",
      body: JSON.stringify({ patch_id: patchId }),
    },
    token
  );

export const retryFailedWorkflowAccounts = (token: string, workflowId: string) =>
  request<WorkflowRunStatus>(
    `/workflows/${encodeURIComponent(workflowId)}/run/retry-failed`,
    { method: "POST" },
    token
  );

export interface WorkflowDryRunStepTrace {
  index: number;
  id: string;
  type: WorkflowStepType | string;
  status: "pass" | "stopped" | "error" | "skipped" | string;
  target: string;
  summary: string;
  detail: string;
  rendered_preview: string;
}

export interface WorkflowDryRunResult {
  ok: boolean;
  triggered: boolean;
  trigger_summary: string;
  resolved_accounts: string[];
  targets: string[];
  final_vars: Record<string, string>;
  steps: WorkflowDryRunStepTrace[];
}

export const dryRunWorkflow = (
  token: string,
  workflowId: string,
  payload?: {
    sample_reply?: string;
    account_name?: string;
    sample_is_self?: boolean;
    sample_is_bot?: boolean;
  }
) =>
  request<WorkflowDryRunResult>(
    `/workflows/${encodeURIComponent(workflowId)}/dry-run`,
    {
      method: "POST",
      body: JSON.stringify(payload || {}),
    },
    token
  );

export const migrateLegacySignTask = (
  token: string,
  payload: { task_name: string; account_name?: string }
) =>
  request<WorkflowItem>(
    "/workflows/migrate-legacy",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

// ============ 轻量网页聊天 (Web Chat) ============

export interface WebChatStatus {
  connected: boolean;
  active_account: string | null;
  idle_seconds: number;
  idle_ttl_seconds: number;
}

export interface WebChatFolder {
  id: number;
  title: string;
  emoticon: string;
  pinned_chat_ids: number[];
  include_chat_ids: number[];
  exclude_chat_ids: number[];
  contacts: boolean;
  non_contacts: boolean;
  groups: boolean;
  broadcasts: boolean;
  bots: boolean;
  exclude_muted: boolean;
  exclude_read: boolean;
  exclude_archived: boolean;
}

export interface WebChatDialog {
  chat_id: number;
  title: string;
  username: string;
  type: "private" | "bot" | "group" | "supergroup" | "channel" | string;
  unread_count: number;
  is_pinned: boolean;
  is_archived?: boolean;
  is_contact?: boolean;
  is_forum?: boolean;
  photo_file_id?: string;
  last_message: string;
  last_message_date?: string | null;
}

export interface WebChatTopic {
  id: number;
  title: string;
  icon_color?: string;
  unread_count: number;
  is_pinned: boolean;
  is_closed: boolean;
  last_message: string;
  last_message_date?: string | null;
}

export interface WebChatInlineButton {
  text: string;
  callback_data?: string | null;
  url?: string | null;
  is_webapp?: boolean;
}

export interface WebChatMediaInfo {
  file_name: string;
  mime_type: string;
  file_size: number;
  is_image: boolean;
  can_download: boolean;
}

export interface WebChatMessage {
  id: number;
  text: string;
  formatted_html?: string;
  media_type?: string | null;
  media_info?: WebChatMediaInfo | null;
  date?: string | null;
  is_outgoing: boolean;
  is_edited?: boolean;
  message_thread_id?: number | null;
  sender_name: string;
  chat_id?: number;
  chat_title?: string;
  reply_to?: { id?: number | null; text: string } | null;
  inline_buttons: WebChatInlineButton[][];
  reply_keyboard: string[][];
}

export interface WebChatMessagesResponse {
  chat_id: number;
  topic_id?: number | null;
  messages: WebChatMessage[];
  has_more: boolean;
}

export const getWebChatStatus = (token: string) =>
  request<WebChatStatus>("/web-chat/status", {}, token);

export const listWebChatFolders = (token: string, accountName: string) => {
  const params = new URLSearchParams({ account_name: accountName });
  return request<WebChatFolder[]>(`/web-chat/folders?${params.toString()}`, {}, token);
};

export const listWebChatDialogs = (
  token: string,
  accountName: string,
  options?: { limit?: number; archived?: boolean; folder_id?: number }
) => {
  const params = new URLSearchParams({
    account_name: accountName,
    limit: String(options?.limit ?? 25),
  });
  if (options?.archived) params.append("archived", "true");
  if (options?.folder_id !== undefined && options?.folder_id !== null) {
    params.append("folder_id", String(options.folder_id));
  }
  return request<WebChatDialog[]>(`/web-chat/dialogs?${params.toString()}`, {}, token);
};

export const resolveWebChatTarget = (token: string, accountName: string, target: string) =>
  request<WebChatDialog>(
    "/web-chat/resolve",
    {
      method: "POST",
      body: JSON.stringify({ account_name: accountName, target }),
    },
    token
  );

export const listWebChatTopics = (
  token: string,
  accountName: string,
  chatId: number,
  limit = 25
) => {
  const params = new URLSearchParams({
    account_name: accountName,
    chat_id: String(chatId),
    limit: String(limit),
  });
  return request<WebChatTopic[]>(`/web-chat/topics?${params.toString()}`, {}, token);
};

export const fetchWebChatAvatarBlobUrl = async (
  token: string,
  accountName: string,
  fileId: string
): Promise<string | null> => {
  if (!fileId) return null;
  const params = new URLSearchParams({ account_name: accountName, file_id: fileId });
  try {
    const res = await fetch(`${API_BASE}/web-chat/avatar?${params.toString()}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) return null;
    const blob = await res.blob();
    return window.URL.createObjectURL(blob);
  } catch {
    return null;
  }
};

export const getWebChatMessages = (
  token: string,
  accountName: string,
  chatId: number,
  options?: { limit?: number; before_id?: number; after_id?: number; topic_id?: number; mark_read?: boolean }
) => {
  const params = new URLSearchParams({
    account_name: accountName,
    chat_id: String(chatId),
    limit: String(options?.limit ?? 20),
  });
  if (options?.before_id) params.append("before_id", String(options.before_id));
  if (options?.after_id) params.append("after_id", String(options.after_id));
  if (options?.topic_id) params.append("topic_id", String(options.topic_id));
  if (options?.mark_read) params.append("mark_read", "true");
  return request<WebChatMessagesResponse>(`/web-chat/messages?${params.toString()}`, {}, token);
};

export const sendWebChatMessage = (
  token: string,
  payload: {
    account_name: string;
    chat_id: number;
    text: string;
    reply_to_message_id?: number;
    topic_id?: number;
  }
) =>
  request<WebChatMessage>(
    "/web-chat/send",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const clickWebChatButton = (
  token: string,
  payload: { account_name: string; chat_id: number; message_id: number; callback_data: string }
) =>
  request<{ ok: boolean; message: string; url: string }>(
    "/web-chat/click-button",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const editWebChatMessage = (
  token: string,
  payload: { account_name: string; chat_id: number; message_id: number; text: string }
) =>
  request<WebChatMessage>(
    "/web-chat/edit",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const markWebChatRead = (
  token: string,
  payload: { account_name: string; chat_id: number; read?: boolean; max_id?: number }
) =>
  request<{ ok: boolean; chat_id: number; read: boolean }>(
    "/web-chat/mark-read",
    {
      method: "POST",
      body: JSON.stringify({ read: true, ...payload }),
    },
    token
  );

export const setWebChatArchive = (
  token: string,
  payload: { account_name: string; chat_id: number; archived: boolean }
) =>
  request<{ ok: boolean; chat_id: number; archived: boolean }>(
    "/web-chat/archive",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const deleteWebChatMessage = (
  token: string,
  payload: { account_name: string; chat_id: number; message_id: number; revoke?: boolean }
) =>
  request<{ ok: boolean }>(
    "/web-chat/delete",
    {
      method: "POST",
      body: JSON.stringify({ revoke: true, ...payload }),
    },
    token
  );

export const disconnectWebChat = (token: string, accountName?: string) =>
  request<{ ok: boolean } & WebChatStatus>(
    "/web-chat/disconnect",
    {
      method: "POST",
      body: JSON.stringify(accountName ? { account_name: accountName } : {}),
      keepalive: true,
    },
    token
  );

export interface WebChatSnippet {
  id: string;
  label: string;
  text: string;
}

export const listWebChatSnippets = (token: string) =>
  request<WebChatSnippet[]>("/web-chat/snippets", {}, token);

export const createWebChatSnippet = (token: string, payload: { label: string; text: string }) =>
  request<WebChatSnippet>(
    "/web-chat/snippets",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const deleteWebChatSnippet = (token: string, snippetId: string) =>
  request<{ ok: boolean }>(
    `/web-chat/snippets/${encodeURIComponent(snippetId)}`,
    { method: "DELETE" },
    token
  );

export const fetchWebChatMediaBlobUrl = async (
  token: string,
  accountName: string,
  chatId: number,
  messageId: number,
  download = false
): Promise<{ url: string; fileName: string; mimeType: string }> => {
  const params = new URLSearchParams({
    account_name: accountName,
    chat_id: String(chatId),
    message_id: String(messageId),
  });
  if (download) params.append("download", "true");
  const res = await fetch(`${API_BASE}/web-chat/media?${params.toString()}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    let msg = "媒体加载失败";
    try {
      const err = await res.json();
      msg = err.detail || msg;
    } catch {}
    throw new Error(msg);
  }
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const mimeType = res.headers.get("content-type") || blob.type || "application/octet-stream";
  const disp = res.headers.get("content-disposition") || "";
  const match = disp.match(/filename\*=UTF-8''([^;]+)/i);
  const fileName = match ? decodeURIComponent(match[1]) : `media_${messageId}`;
  return { url, fileName, mimeType };
};

export const sendWebChatMedia = async (
  token: string,
  payload: {
    account_name: string;
    chat_id: number;
    file: File;
    caption?: string;
    reply_to_message_id?: number;
    topic_id?: number;
  }
): Promise<WebChatMessage> => {
  const form = new FormData();
  form.append("account_name", payload.account_name);
  form.append("chat_id", String(payload.chat_id));
  form.append("caption", payload.caption || "");
  if (payload.reply_to_message_id) {
    form.append("reply_to_message_id", String(payload.reply_to_message_id));
  }
  if (payload.topic_id) {
    form.append("topic_id", String(payload.topic_id));
  }
  form.append("file", payload.file);
  const res = await fetch(`${API_BASE}/web-chat/send-media`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: form,
  });
  if (!res.ok) {
    let msg = "发送附件失败";
    try {
      const err = await res.json();
      msg = err.detail || msg;
    } catch {}
    throw new Error(msg);
  }
  return res.json();
};

export const forwardWebChatMessage = (
  token: string,
  payload: {
    account_name: string;
    from_chat_id: number;
    message_id: number;
    to_chat_id: number;
  }
) =>
  request<{ ok: boolean; message?: WebChatMessage | null }>(
    "/web-chat/forward",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const searchWebChatMessages = (
  token: string,
  accountName: string,
  query: string,
  options?: { chat_id?: number; limit?: number }
) => {
  const params = new URLSearchParams({
    account_name: accountName,
    query,
    limit: String(options?.limit ?? 20),
  });
  if (options?.chat_id !== undefined) {
    params.append("chat_id", String(options.chat_id));
  }
  return request<WebChatMessage[]>(`/web-chat/search?${params.toString()}`, {}, token);
};

export const pinWebChatDialog = (
  token: string,
  payload: { account_name: string; chat_id: number; pinned: boolean }
) =>
  request<{ ok: boolean; chat_id: number; pinned: boolean }>(
    "/web-chat/pin",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const muteWebChatDialog = (
  token: string,
  payload: { account_name: string; chat_id: number; muted: boolean }
) =>
  request<{ ok: boolean; chat_id: number; muted: boolean }>(
    "/web-chat/mute",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

// ============ 配置快照与一键回滚 ============

export interface ConfigSnapshotItem {
  id: string;
  label: string;
  created_at: string;
  size_bytes: number;
  workflows_count: number;
  sign_tasks_count: number;
  monitor_tasks_count: number;
}

export const listConfigSnapshots = (token: string) =>
  request<ConfigSnapshotItem[]>("/config/backups", {}, token);

export const createConfigSnapshot = (token: string, label?: string) =>
  request<ConfigSnapshotItem>(
    "/config/backups",
    {
      method: "POST",
      body: JSON.stringify({ label: label || "" }),
    },
    token
  );

export const restoreConfigSnapshot = (token: string, snapshotId: string) =>
  request<{
    signs_imported: number;
    workflows_imported: number;
    settings_imported: number;
    errors: string[];
    message: string;
  }>(
    `/config/backups/${encodeURIComponent(snapshotId)}/restore`,
    { method: "POST" },
    token
  );

export const deleteConfigSnapshot = (token: string, snapshotId: string) =>
  request<{ success: boolean; message: string }>(
    `/config/backups/${encodeURIComponent(snapshotId)}`,
    { method: "DELETE" },
    token
  );

export const getAccountVars = (token: string, accountName: string) =>
  request<{ account_name: string; vars: Record<string, string> }>(
    `/accounts/${encodeURIComponent(accountName)}/vars`,
    {},
    token
  );

export const updateAccountVars = (
  token: string,
  accountName: string,
  vars: Record<string, string>
) =>
  request<{ ok: boolean; account_name: string; vars: Record<string, string> }>(
    `/accounts/${encodeURIComponent(accountName)}/vars`,
    {
      method: "PUT",
      body: JSON.stringify({ vars }),
    },
    token
  );

export const rotateWorkflowWebhookSecret = (token: string, workflowId: string) =>
  request<WorkflowItem>(
    `/workflows/${encodeURIComponent(workflowId)}/webhook/rotate`,
    { method: "POST" },
    token
  );
