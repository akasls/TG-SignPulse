import type { TokenResponse } from "./types";
import { API_BASE, clearReadCache, request } from "./apiClient";

export { API_BASE, clearReadCache };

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

export const logoutSession = (token: string, allSessions = false) =>
  request<{ success: boolean; message: string }>(
    "/auth/logout",
    {
      method: "POST",
      body: JSON.stringify({ all_sessions: allSessions }),
    },
    token
  );

export const createWsTicket = (token: string) =>
  request<{ ticket: string; expires_in: number }>(
    "/auth/ws-ticket",
    { method: "POST" },
    token
  );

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
  request<{ success: boolean; message: string }>(`/accounts/${encodeURIComponent(accountName)}`, {
    method: "DELETE",
  }, token);

export const checkAccountExists = (token: string, accountName: string) =>
  request<{ exists: boolean; account_name: string }>(`/accounts/${encodeURIComponent(accountName)}/exists`, {}, token);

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
  request<{ success: boolean; message: string; account?: AccountInfo | null }>(`/accounts/${encodeURIComponent(accountName)}`, {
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

// ============ 配置管理 ============

export interface SqliteBackupItem {
  filename: string;
  size_bytes: number;
  modified_at: string;
}

export const listSqliteBackups = (token: string) =>
  request<SqliteBackupItem[]>("/config/db-backups", {}, token);

export const triggerSqliteBackup = (token: string) =>
  request<{ success: boolean; created?: SqliteBackupItem | null; items: SqliteBackupItem[] }>(
    "/config/db-backups",
    { method: "POST" },
    token
  );

export const deleteSqliteBackup = (token: string, filename: string) =>
  request<{ success: boolean; filename: string; items: SqliteBackupItem[] }>(
    `/config/db-backups/${encodeURIComponent(filename)}`,
    { method: "DELETE" },
    token
  );

export const restoreSqliteBackup = (token: string, filename: string) =>
  request<{ success: boolean; restored: string; safety_backup?: string | null; items: SqliteBackupItem[] }>(
    `/config/db-backups/${encodeURIComponent(filename)}/restore`,
    { method: "POST" },
    token
  );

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
    account_metadata_imported?: number;
    settings_imported: number;
    errors: string[];
    message: string;
  }>("/config/import/all", {
    method: "POST",
    body: JSON.stringify({ config_json: configJson, overwrite }),
  }, token);

// ============ 用户设置 ============

export const changePassword = (token: string, oldPassword: string, newPassword: string) =>
  request<{ success: boolean; message: string; access_token?: string }>("/user/password", {
    method: "PUT",
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
  }, token);

export const getTOTPStatus = (token: string) =>
  request<{ enabled: boolean; secret?: string; recovery_codes_remaining?: number }>("/user/totp/status", {}, token);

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
  request<{ success: boolean; message: string; recovery_codes?: string[] }>("/user/totp/enable", {
    method: "POST",
    body: JSON.stringify({ totp_code: totpCode }),
  }, token);

export const regenerateTOTPRecoveryCodes = (token: string, password: string) =>
  request<{ success: boolean; message: string; recovery_codes?: string[] }>(
    "/user/totp/recovery-codes/regenerate",
    {
      method: "POST",
      body: JSON.stringify({ password }),
    },
    token
  );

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
  sign_interval?: number | null; // null 表示随机 1-120 秒
  log_retention_days?: number; // 日志保留天数，默认 7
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
  captcha_provider?: string | null;
  captcha_api_key?: string | null;
  captcha_proxy?: string | null;
  captcha_base_url?: string | null;
  control_bot_enabled?: boolean;
  daily_digest_enabled?: boolean;
  daily_digest_time?: string | null;
  account_health_check_enabled?: boolean;
  account_health_check_time?: string | null;
  daily_catchup_enabled?: boolean;
  daily_catchup_time?: string | null;
  proxy_strict_no_direct?: boolean;
  proxy_auto_failover?: boolean;
  spambot_check_enabled?: boolean;
  humanize_typing?: boolean;
  daily_account_action_budget?: number;
  alpha_radar_enabled?: boolean;
  alpha_radar_chats?: string;
  alpha_radar_min_score?: number;
  alpha_radar_push_min_score?: number;
  warmup_enabled?: boolean;
  warmup_channels?: string;
  warmup_interval_hours?: number;
  warmup_react_enabled?: boolean;
  account_breaker_threshold?: number;
  account_breaker_cooldown_hours?: number;
  loot_auto_redeem_retry_enabled?: boolean;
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

export const triggerDailyCatchup = (token: string) =>
  request<{ checked: number; triggered: number; skipped_running: string[]; workflows: Array<{ workflow_id: string; workflow_name: string; missed_accounts: string[] }> }>(
    "/config/catchup/run",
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

export const detectTelegramBotChatId = (
  token: string,
  telegramBotToken?: string | null
) =>
  request<{
    ok: boolean;
    chat_id: string;
    message_thread_id?: number | null;
    chat_title: string;
    chats?: Array<{
      chat_id: string;
      message_thread_id?: number | null;
      chat_title: string;
      chat_type?: string;
    }>;
    message: string;
  }>(
    "/config/settings/detect-bot-chat-id",
    {
      method: "POST",
      body: JSON.stringify({ telegram_bot_token: telegramBotToken || null }),
    },
    token
  );

export const testCaptchaProvider = (
  token: string,
  payload?: {
    captcha_provider?: string | null;
    captcha_api_key?: string | null;
    captcha_base_url?: string | null;
  }
) =>
  request<{
    ok: boolean;
    provider?: string;
    base_url?: string;
    balance?: number | null;
    unit?: string;
    message: string;
  }>(
    "/config/settings/test-captcha",
    {
      method: "POST",
      body: JSON.stringify(payload || {}),
    },
    token
  );

export const testPushNotification = (
  token: string,
  payload?: {
    notify_channel?: string | null;
    telegram_bot_token?: string | null;
    telegram_bot_chat_id?: string | null;
    telegram_bot_message_thread_id?: number | null;
    notify_bark_url?: string | null;
    notify_webhook_url?: string | null;
    notify_webhook_preset?: string | null;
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
  request<AccountLog[]>(`/accounts/${encodeURIComponent(accountName)}/logs?limit=${limit}`, {}, token);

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
    `/accounts/${encodeURIComponent(accountName)}/logs/clear`,
    { method: "POST" },
    token
  );

export const exportAccountLogs = async (token: string, accountName: string) => {
  const res = await fetch(`${API_BASE}/accounts/${encodeURIComponent(accountName)}/logs/export`, {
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
    offset?: number;
    date?: string;
    signal?: AbortSignal;
  }
) => {
  const params = new URLSearchParams();
  if (options?.limit) params.append("limit", String(options.limit));
  if (options?.offset) params.append("offset", String(options.offset));
  if (options?.date) params.append("date", options.date);
  const query = params.toString();
  return request<LoginAuditLog[]>(
    `/logs/login${query ? `?${query}` : ""}`,
    options?.signal ? { signal: options.signal } : {},
    token
  );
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
    offset?: number;
    account_name?: string;
    date?: string;
    signal?: AbortSignal;
  }
) => {
  const params = new URLSearchParams();
  if (options?.limit) params.append("limit", String(options.limit));
  if (options?.offset) params.append("offset", String(options.offset));
  if (options?.account_name) params.append("account_name", options.account_name);
  if (options?.date) params.append("date", options.date);
  const query = params.toString();
  return request<TaskHistoryLog[]>(
    `/logs/tasks${query ? `?${query}` : ""}`,
    options?.signal ? { signal: options.signal } : {},
    token
  );
};

export const getTaskHistoryLogDetail = (
  token: string,
  options: {
    account_name: string;
    task_name: string;
    created_at: string;
    signal?: AbortSignal;
  }
) => {
  const params = new URLSearchParams();
  params.append("account_name", options.account_name);
  params.append("task_name", options.task_name);
  params.append("created_at", options.created_at);
  return request<TaskHistoryLogDetail>(
    `/logs/tasks/item?${params.toString()}`,
    options.signal ? { signal: options.signal } : {},
    token
  );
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
  success_rate?: number;
  consecutive_failures?: number;
  avg_daily_delta?: number | null;
  days_since_last_success?: number | null;
  health_status?: "healthy" | "stagnant" | "zombie";
  workflow_enabled?: boolean;
  recent_points: LedgerPointItem[];
}

export const getPointsLedger = (
  token: string,
  accountName?: string,
  signal?: AbortSignal
) => {
  const params = new URLSearchParams();
  if (accountName) params.append("account_name", accountName);
  const q = params.toString();
  return request<PointsLedgerItem[]>(
    `/logs/ledger${q ? `?${q}` : ""}`,
    signal ? { signal } : {},
    token
  );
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

export const getAccountChats = (
  token: string,
  accountName: string,
  forceRefresh?: boolean,
  signal?: AbortSignal
) =>
  request<ChatInfo[]>(
    `/sign-tasks/chats/${encodeURIComponent(accountName)}${forceRefresh ? '?force_refresh=true' : ''}`,
    signal ? { signal } : {},
    token
  );

// ============ 工作流管理 ============

export type WorkflowStepType =
  | "smart_checkin"
  | "start_bot"
  | "auto_join_required"
  | "join_chat"
  | "verify_group"
  | "send_message"
  | "click_button"
  | "open_webapp"
  | "check_result"
  | "condition"
  | "switch_target"
  | "wait"
  | "forward_message"
  | "push_notify"
  | "reply_message"
  | "ai_reply"
  | "http_request"
  | "set_var"
  | "run_workflow"
  | "react_message"
  | "loop"
  | "run_script";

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
  dedup_window_minutes?: number;
  dedup_regex?: string;
  quiet_hours?: string;
  dispatch_mode?: "all" | "race" | "round_robin";
  race_max_accounts?: number;
  rr_once_per_day?: boolean;
}

export interface WorkflowEdge {
  id: string;
  source: string;
  target: string;
  branch?: "true" | "false";
}

export interface WorkflowStep {
  id: string;
  type: WorkflowStepType;
  enabled: boolean;
  delay_after?: string;
  retry_count?: number;
  retry_delay?: number;
  on_error?: "stop" | "continue";
  x?: number;
  y?: number;
  // click_button / react_message / loop
  follow_url?: boolean;
  emojis?: string;
  count?: number;
  mark_read?: boolean;
  react_trigger_message?: boolean;
  max_iterations?: number;
  target_step_id?: string;
  break_pattern?: string;
  break_match_mode?: "contains" | "regex";
  iteration_delay?: string;
  // smart_checkin
  action_hint?: string;
  auto_join?: boolean;
  auto_verify?: boolean;
  max_rounds?: number;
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
  save_to_vault?: boolean;
  vault_category?: "voucher" | "code" | "link" | "reward" | "other";
  vault_expire_days?: number;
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
  click_trigger_message?: boolean;
  // open_webapp
  webapp_url?: string;
  fetch_page?: boolean;
  captcha_auto_solve?: boolean;
  confirm_button_text?: string;
  post_click_text?: string;
  post_click_selector?: string;
  actions?: Array<{
    type: "wait" | "click_text" | "click_selector" | "extract_text" | "extract_api_json";
    value?: string;
    json_path?: string;
    save_as?: string;
    optional?: boolean;
  }>;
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
  operator?: "contains" | "not_contains" | "regex" | "gte" | "lte" | "gt" | "lt" | "eq_num";
  keywords?: string;
  source_template?: string;
  on_match?: "continue" | "stop_success";
  true_step_id?: string;
  false_step_id?: string;
  // set_var
  var_name?: string;
  value_template?: string;
  persist_to_account?: boolean;
  increment?: boolean;
  // run_workflow
  target_workflow_id?: string;
  pass_vars?: string;
  wait_completion?: boolean;
  // ephemeral join hygiene
  ephemeral_keep_days?: number;
  auto_mute?: boolean;
  auto_archive?: boolean;
  // switch_target
  auto_start?: boolean;
  // run_script
  script_path?: string;
  timeout_seconds?: number;
  extra_env?: string;
  // wait (legacy)
  seconds?: string;
}

export interface WorkflowLastRun {
  run_id?: string;
  state: string;
  queue_position?: number | null;
  success?: boolean | null;
  total_accounts: number;
  success_count: number;
  failed_count: number;
  started_at?: string | null;
  finished_at?: string | null;
  duration_ms?: number | null;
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
  shuffle_accounts?: boolean;
  max_accounts_per_run?: number;
  referral_mode?: "off" | "star" | "ring";
  referral_var?: string;
  auto_reschedule_cooldown?: boolean;
  snipe_enabled?: boolean;
  snipe_time?: string;
  last_failure_snapshot?: WorkflowFailureSnapshot | null;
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
  next_cooldown_at?: string | null;
  monitor_config?: WorkflowMonitorConfig;
  monitor_active?: boolean;
  enabled?: boolean;
  pinned?: boolean;
  steps: WorkflowStep[];
  edges?: WorkflowEdge[];
  created_at: string;
  updated_at: string;
  is_running: boolean;
  queue_position?: number | null;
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
  duration_ms?: number | null;
  failed_step_id?: string | null;
}

export interface WorkflowRunStatus {
  workflow_id: string;
  workflow_name?: string;
  run_id: string;
  state: "idle" | "queued" | "running" | "finished" | "cancelled" | string;
  queue_position?: number | null;
  success?: boolean | null;
  total_accounts: number;
  success_count: number;
  failed_count: number;
  started_at?: string | null;
  finished_at?: string | null;
  duration_ms?: number | null;
  current_step_id?: string | null;
  failed_step_id?: string | null;
  completed_step_ids?: string[];
  logs: string[];
  account_results: WorkflowAccountResult[];
  next_cooldown_at?: string | null;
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
  duration_ms?: number | null;
  failed_step_id?: string | null;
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
  shuffle_accounts?: boolean;
  max_accounts_per_run?: number;
  referral_mode?: "off" | "star" | "ring";
  referral_var?: string;
  auto_reschedule_cooldown?: boolean;
  snipe_enabled?: boolean;
  snipe_time?: string;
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
  webapp_buttons?: string[];
  suggested_steps?: WorkflowStep[];
  suggested_auto_start?: boolean;
  suggested_summary?: string;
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
  payload: { account_name: string; target: string; limit?: number; send_start?: boolean }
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

export const exportWorkflowRecipe = (token: string, workflowId: string) =>
  request<{ recipe: string; name: string; redacted_fields: string[] }>(
    `/workflows/${encodeURIComponent(workflowId)}/recipe`,
    {},
    token
  );

export const importWorkflowRecipe = (
  token: string,
  payload: { recipe: string; name?: string; enabled?: boolean }
) =>
  request<WorkflowItem>(
    "/workflows/import-recipe",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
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

// ============ 账号会话选择器 (Read-Only Chat Picker) ============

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

export interface WebChatFolder {
  id: number;
  title: string;
  emoticon?: string;
  pinned_chat_ids?: number[];
  include_chat_ids?: number[];
  exclude_chat_ids?: number[];
  bots?: boolean;
  groups?: boolean;
  broadcasts?: boolean;
  contacts?: boolean;
  non_contacts?: boolean;
}

export const listWebChatFolders = (
  token: string,
  accountName: string,
  signal?: AbortSignal
) => {
  const params = new URLSearchParams({ account_name: accountName });
  return request<WebChatFolder[]>(
    `/web-chat/folders?${params.toString()}`,
    signal ? { signal } : {},
    token
  );
};

export const listWebChatDialogs = (
  token: string,
  accountName: string,
  options?: { limit?: number; archived?: boolean; folder_id?: number; signal?: AbortSignal }
) => {
  const params = new URLSearchParams({
    account_name: accountName,
    limit: String(options?.limit ?? 25),
  });
  if (options?.archived) params.append("archived", "true");
  if (options?.folder_id !== undefined && options?.folder_id !== null) {
    params.append("folder_id", String(options.folder_id));
  }
  return request<WebChatDialog[]>(
    `/web-chat/dialogs?${params.toString()}`,
    options?.signal ? { signal: options.signal } : {},
    token
  );
};

export const fetchWebChatAvatar = async (
  token: string,
  accountName: string,
  fileId: string,
  signal?: AbortSignal
): Promise<string | null> => {
  const params = new URLSearchParams({
    account_name: accountName,
    file_id: fileId,
  });
  try {
    const res = await fetch(`${API_BASE}/web-chat/avatar?${params.toString()}`, {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
    if (!res.ok) return null;
    const blob = await res.blob();
    if (!blob || blob.size === 0) return null;
    return URL.createObjectURL(blob);
  } catch {
    return null;
  }
};

export const resolveWebChatTarget = (
  token: string,
  accountName: string,
  target: string
) =>
  request<WebChatDialog>(
    "/web-chat/resolve",
    {
      method: "POST",
      body: JSON.stringify({ account_name: accountName, target }),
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

// ============ AI 智能体 API / MCP 密钥管理 ============

export type AgentTokenScope = "read" | "control" | "write";

export interface AgentTokenInfo {
  id: string;
  name: string;
  prefix: string;
  scope: AgentTokenScope | string;
  created_at: string;
  last_used_at?: string | null;
  expires_at?: string | null;
  expired: boolean;
}

export interface CreateAgentTokenResponse extends AgentTokenInfo {
  token: string;
}

export const listAgentTokens = (token: string) =>
  request<AgentTokenInfo[]>("/agent/tokens", {}, token);

export const createAgentToken = (
  token: string,
  payload: { name: string; scope: AgentTokenScope; expires_days: number }
) =>
  request<CreateAgentTokenResponse>(
    "/agent/tokens",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token
  );

export const revokeAgentToken = (token: string, tokenId: string) =>
  request<{ ok: boolean; id: string }>(
    `/agent/tokens/${encodeURIComponent(tokenId)}`,
    { method: "DELETE" },
    token
  );

export interface AgentAuditLogItem {
  timestamp: string;
  channel: "mcp" | "rest" | string;
  action: string;
  actor: string;
  scope: string;
  target: string;
  ok: boolean;
  detail: string;
}

export const listAgentAuditLogs = (token: string, limit = 30) =>
  request<AgentAuditLogItem[]>(`/agent/audit-logs?limit=${limit}`, {}, token);

export const clearAgentAuditLogs = (token: string) =>
  request<{ ok: boolean; cleared: number }>("/agent/audit-logs/clear", { method: "POST" }, token);

// ============ 战利品 / 卡密凭证库 ============

export interface LootItem {
  id: number;
  workflow_id?: string | null;
  workflow_name: string;
  account_name: string;
  source_target: string;
  category: "voucher" | "code" | "link" | "reward" | "other" | string;
  value: string;
  note: string;
  status: "unused" | "used" | "expired" | string;
  expires_at?: string | null;
  reminded_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  is_expired?: boolean;
  expiring_soon?: boolean;
}

export interface LootSummary {
  total: number;
  unused: number;
  used: number;
  expired: number;
  expiring_soon: number;
}

export interface LootListResponse {
  items: LootItem[];
  summary: LootSummary;
}

export const listLootItems = (
  token: string,
  params?: { status?: string; category?: string; account_name?: string; q?: string; limit?: number; offset?: number; signal?: AbortSignal }
) => {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.category) qs.set("category", params.category);
  if (params?.account_name) qs.set("account_name", params.account_name);
  if (params?.q) qs.set("q", params.q);
  if (params?.limit) qs.set("limit", String(params.limit));
  if (params?.offset) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return request<LootListResponse>(`/loot${suffix}`, params?.signal ? { signal: params.signal } : {}, token);
};

export const createLootItem = (
  token: string,
  payload: { value: string; category?: string; account_name?: string; workflow_name?: string; source_target?: string; note?: string; expire_days?: number; expires_at?: string | null }
) =>
  request<LootItem>("/loot", { method: "POST", body: JSON.stringify(payload) }, token);

export const updateLootItem = (
  token: string,
  itemId: number,
  payload: { status?: string; category?: string; note?: string; expires_at?: string | null; clear_expires_at?: boolean }
) =>
  request<LootItem>(`/loot/${itemId}`, { method: "PATCH", body: JSON.stringify(payload) }, token);

export const deleteLootItem = (token: string, itemId: number) =>
  request<{ ok: boolean; id: number }>(`/loot/${itemId}`, { method: "DELETE" }, token);

export const exportLootCsv = async (token: string, params?: { status?: string; category?: string; q?: string }) => {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.category) qs.set("category", params.category);
  if (params?.q) qs.set("q", params.q);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await fetch(`${API_BASE}/loot/export.csv${suffix}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new Error("Export CSV failed");
  return res.text();
};

export const triggerLootExpiryCheck = (token: string, withinHours = 24) =>
  request<{ ok: boolean; notified: number }>(`/loot/check-expiry?within_hours=${withinHours}`, { method: "POST" }, token);

// ============ 临时加群清理（Ephemeral Join Hygiene） ============

export interface EphemeralJoinItem {
  id: number;
  account_name: string;
  chat_id: string;
  chat_title: string;
  chat_username: string;
  workflow_id?: string | null;
  workflow_name: string;
  status: "active" | "left" | "kept" | "failed";
  auto_muted: boolean;
  auto_archived: boolean;
  leave_after_at?: string | null;
  left_at?: string | null;
  last_error: string;
  created_at?: string | null;
  updated_at?: string | null;
  is_due: boolean;
}

export interface EphemeralJoinSummary {
  total: number;
  active: number;
  due: number;
  left: number;
  kept: number;
}

export const listEphemeralJoins = (
  token: string,
  params?: { status?: string; account_name?: string; limit?: number; signal?: AbortSignal }
) => {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.account_name) qs.set("account_name", params.account_name);
  if (params?.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return request<{ items: EphemeralJoinItem[]; summary: EphemeralJoinSummary }>(
    `/hygiene/joins${suffix}`,
    params?.signal ? { signal: params.signal } : {},
    token
  );
};

export const cleanupEphemeralJoins = (token: string, accountName?: string) => {
  const suffix = accountName ? `?account_name=${encodeURIComponent(accountName)}` : "";
  return request<{ checked: number; left: number; failed: number; items: EphemeralJoinItem[] }>(
    `/hygiene/joins/cleanup${suffix}`,
    { method: "POST" },
    token
  );
};

export const keepEphemeralJoin = (token: string, itemId: number) =>
  request<EphemeralJoinItem>(`/hygiene/joins/${itemId}/keep`, { method: "POST" }, token);

export const leaveEphemeralJoinNow = (token: string, itemId: number) =>
  request<{ checked: number; left: number; failed: number; items: EphemeralJoinItem[] }>(
    `/hygiene/joins/${itemId}/leave`,
    { method: "POST" },
    token
  );

export const deleteEphemeralJoin = (token: string, itemId: number) =>
  request<{ ok: boolean; id: number }>(`/hygiene/joins/${itemId}`, { method: "DELETE" }, token);

// ============ 独立代理池（Proxy Pool） ============

export interface ProxyNodeItem {
  id: number;
  name: string;
  masked_url: string;
  protocol: string;
  status: "unknown" | "healthy" | "dead";
  latency_ms?: number | null;
  exit_ip: string;
  country: string;
  fail_count: number;
  enabled: boolean;
  assigned_accounts: string[];
  assigned_count: number;
  last_checked_at?: string | null;
  last_error: string;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ProxyPoolSummary {
  total: number;
  enabled: number;
  healthy: number;
  dead: number;
  unknown: number;
}

export const listProxyNodes = (token: string, signal?: AbortSignal) =>
  request<{ items: ProxyNodeItem[]; summary: ProxyPoolSummary }>(
    "/proxies",
    signal ? { signal } : {},
    token
  );

export const addProxyNode = (token: string, payload: { url: string; name?: string; enabled?: boolean }) =>
  request<ProxyNodeItem>("/proxies", { method: "POST", body: JSON.stringify(payload) }, token);

export const bulkImportProxies = (token: string, text: string) =>
  request<{ added: number; skipped: number; errors: string[] }>(
    "/proxies/import",
    { method: "POST", body: JSON.stringify({ text }) },
    token
  );

export const checkAllProxies = (token: string) =>
  request<{ checked: number; healthy: number; dead: number }>("/proxies/check-all", { method: "POST" }, token);

export const checkProxyNode = (token: string, nodeId: number) =>
  request<ProxyNodeItem>(`/proxies/${nodeId}/check`, { method: "POST" }, token);

export const autoAssignProxies = (token: string, accountNames?: string[]) =>
  request<{ assigned_count: number; pool_size: number; assignments: Array<{ account_name: string; masked_url: string }> }>(
    "/proxies/auto-assign",
    { method: "POST", body: JSON.stringify({ account_names: accountNames || null }) },
    token
  );

export const updateProxyNode = (token: string, nodeId: number, payload: { name?: string; enabled?: boolean }) =>
  request<ProxyNodeItem>(`/proxies/${nodeId}`, { method: "PATCH", body: JSON.stringify(payload) }, token);

export const deleteProxyNode = (token: string, nodeId: number) =>
  request<{ ok: boolean; id: number }>(`/proxies/${nodeId}`, { method: "DELETE" }, token);

// ============ Bot 改版自愈助手（Self-Heal） ============

export interface WorkflowFailureSnapshot {
  captured_at: string;
  account_name: string;
  failed_step_id?: string | null;
  error: string;
  target: string;
  messages: Array<{
    text: string;
    buttons: Array<{ text: string; kind: string; has_webapp: boolean }>;
  }>;
}

export interface WorkflowHealChange {
  step_id: string;
  step_type: string;
  field: string;
  before: string;
  after: string;
  reason: string;
}

export interface WorkflowHealProposal {
  workflow_id: string;
  workflow_name: string;
  mode: "ai" | "heuristic";
  summary: string;
  snapshot: WorkflowFailureSnapshot;
  changes: WorkflowHealChange[];
  proposed_steps: WorkflowStep[];
}

export const proposeWorkflowHeal = (token: string, workflowId: string) =>
  request<WorkflowHealProposal>(`/workflows/${workflowId}/heal/propose`, { method: "POST" }, token);

export const applyWorkflowHeal = (token: string, workflowId: string, steps: WorkflowStep[]) =>
  request<WorkflowItem>(
    `/workflows/${workflowId}/heal/apply`,
    { method: "POST", body: JSON.stringify({ steps }) },
    token
  );

// ============ 战利品自动核销规则 ============

export interface LootRedeemRuleItem {
  id: number;
  name: string;
  enabled: boolean;
  category_filter: string;
  source_workflow_id?: string | null;
  value_regex: string;
  target_workflow_id: string;
  account_mode: "same" | "workflow_default";
  auto_mark_used: boolean;
}

export const listLootRedeemRules = (token: string) =>
  request<{ items: LootRedeemRuleItem[] }>("/loot/redeem-rules", {}, token);

export const createLootRedeemRule = (
  token: string,
  payload: {
    name?: string;
    enabled?: boolean;
    category_filter?: string;
    source_workflow_id?: string | null;
    value_regex?: string;
    target_workflow_id: string;
    account_mode?: "same" | "workflow_default";
    auto_mark_used?: boolean;
  }
) =>
  request<LootRedeemRuleItem>("/loot/redeem-rules", { method: "POST", body: JSON.stringify(payload) }, token);

export const updateLootRedeemRule = (
  token: string,
  ruleId: number,
  payload: Partial<Omit<LootRedeemRuleItem, "id">>
) =>
  request<LootRedeemRuleItem>(`/loot/redeem-rules/${ruleId}`, { method: "PATCH", body: JSON.stringify(payload) }, token);

export const deleteLootRedeemRule = (token: string, ruleId: number) =>
  request<{ ok: boolean; id: number }>(`/loot/redeem-rules/${ruleId}`, { method: "DELETE" }, token);

// ============ @SpamBot 双向限制探测 ============

export const checkAccountSpambot = (token: string, accountName: string) =>
  request<{ account_name: string; status: string; message: string }>(
    `/accounts/${encodeURIComponent(accountName)}/spambot-check`,
    { method: "POST" },
    token
  );

// ============ 线报频道 AI 聚合雷达 ============

export interface AlphaDropItem {
  id: number;
  title: string;
  summary: string;
  category: string;
  score: number;
  source_chat: string;
  source_url: string;
  bot_links: string[];
  deadline_hint: string;
  status: "new" | "drafted" | "dismissed";
  created_at?: string | null;
}

export const listAlphaDrops = (
  token: string,
  params?: { status?: string; min_score?: number; limit?: number; signal?: AbortSignal }
) => {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.min_score) qs.set("min_score", String(params.min_score));
  if (params?.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return request<{ items: AlphaDropItem[] }>(
    `/alpha/drops${suffix}`,
    params?.signal ? { signal: params.signal } : {},
    token
  );
};

export const ingestAlphaDrop = (
  token: string,
  payload: { text: string; source_chat?: string; source_url?: string }
) =>
  request<AlphaDropItem>("/alpha/ingest", { method: "POST", body: JSON.stringify(payload) }, token);

export const updateAlphaDrop = (token: string, dropId: number, status: "new" | "drafted" | "dismissed") =>
  request<AlphaDropItem>(`/alpha/drops/${dropId}`, { method: "PATCH", body: JSON.stringify({ status }) }, token);

export const deleteAlphaDrop = (token: string, dropId: number) =>
  request<{ ok: boolean; id: number }>(`/alpha/drops/${dropId}`, { method: "DELETE" }, token);

export const draftWorkflowFromDrop = (token: string, dropId: number, save = true) =>
  request<{
    drop: AlphaDropItem;
    draft: any;
    workflow?: { id: string; name: string; enabled?: boolean } | null;
  }>(`/alpha/drops/${dropId}/draft-workflow?save=${save ? "true" : "false"}`, { method: "POST" }, token);

export const unquarantineAccount = (token: string, accountName: string) =>
  request<{ ok: boolean; account_name: string }>(
    `/accounts/${encodeURIComponent(accountName)}/unquarantine`,
    { method: "POST" },
    token
  );

export const triggerAccountWarmup = (token: string) =>
  request<{ checked: number; warmed: number; skipped: number; failed: number }>(
    "/config/warmup/run",
    { method: "POST" },
    token
  );

export const exportAccountVarsBatch = (token: string) =>
  request<{ items: Array<{ account_name: string; vars: Record<string, string> }>; text: string }>(
    "/accounts/vars/export",
    {},
    token
  );

export const importAccountVarsBatch = (
  token: string,
  payload: { raw_text: string; overwrite?: boolean }
) =>
  request<{
    updated_accounts: number;
    updated_vars: number;
    skipped: number;
    errors: string[];
  }>("/accounts/vars/batch-import", { method: "POST", body: JSON.stringify(payload) }, token);

export const batchUnquarantineAccounts = (token: string, accountNames: string[] = []) =>
  request<{ released: number; accounts: string[] }>(
    "/accounts/batch-unquarantine",
    { method: "POST", body: JSON.stringify({ account_names: accountNames }) },
    token
  );

// ============ 本地脚本管理与加密环境变量 ============

export interface ScriptsConfig {
  scripts_dir: string;
  custom_scripts_dir: string;
  exists: boolean;
  python_executable: string;
  python_version: string;
  node_available: boolean;
  shell_available: boolean;
  script_count: number;
  env_count: number;
}

export interface ScriptFileItem {
  path: string;
  name: string;
  folder: string;
  extension: string;
  runnable: boolean;
  size_bytes: number;
  modified_at: string;
}

export interface ScriptFileDetail extends ScriptFileItem {
  content: string;
}

export interface ScriptRunResult {
  ok: boolean;
  exit_code: number;
  timed_out: boolean;
  duration_ms: number;
  output: string;
  truncated: boolean;
  error: string;
  interpreter: string;
  path: string;
}

export interface ScriptEnvItem {
  id: string;
  name: string;
  remark: string;
  enabled: boolean;
  value_masked: string;
  line_count: number;
  has_value: boolean;
  updated_at: string;
}

export const getScriptsConfig = (token: string) =>
  request<ScriptsConfig>("/scripts/config", {}, token);

export const updateScriptsConfig = (token: string, scripts_dir: string) =>
  request<ScriptsConfig>(
    "/scripts/config",
    { method: "PUT", body: JSON.stringify({ scripts_dir }) },
    token
  );

export const listScriptFiles = (token: string, includeNonRunnable = false) =>
  request<{ scripts_dir: string; exists: boolean; items: ScriptFileItem[]; total: number }>(
    `/scripts/files?include_non_runnable=${includeNonRunnable ? "true" : "false"}`,
    {},
    token
  );

export const readScriptFile = (token: string, path: string) =>
  request<ScriptFileDetail>(`/scripts/file?path=${encodeURIComponent(path)}`, {}, token);

export const saveScriptFile = (token: string, path: string, content: string) =>
  request<ScriptFileDetail>(
    "/scripts/file",
    { method: "PUT", body: JSON.stringify({ path, content }) },
    token
  );

export const deleteScriptFile = (token: string, path: string) =>
  request<{ ok: boolean; path: string }>(
    `/scripts/file?path=${encodeURIComponent(path)}`,
    { method: "DELETE" },
    token
  );

export const runScriptOnce = (
  token: string,
  payload: { path: string; timeout_seconds?: number; extra_env_text?: string }
) =>
  request<ScriptRunResult>(
    "/scripts/run",
    { method: "POST", body: JSON.stringify(payload) },
    token
  );

export interface ScriptAsyncRunState {
  run_id: string;
  path: string;
  status: "running" | "finished" | "cancelled" | "failed" | string;
  ok: boolean | null;
  exit_code: number | null;
  timed_out: boolean;
  duration_ms: number;
  interpreter: string;
  output: string;
  line_count: number;
  error: string;
  started_at: string;
  finished_at: string | null;
}

export const startScriptRun = (
  token: string,
  payload: { path: string; timeout_seconds?: number; extra_env_text?: string }
) =>
  request<ScriptAsyncRunState>(
    "/scripts/run/start",
    { method: "POST", body: JSON.stringify(payload) },
    token
  );

export const getScriptRunStatus = (token: string, runId: string) =>
  request<ScriptAsyncRunState>(`/scripts/run/${encodeURIComponent(runId)}`, {}, token);

export const stopScriptRun = (token: string, runId: string) =>
  request<ScriptAsyncRunState>(
    `/scripts/run/${encodeURIComponent(runId)}/stop`,
    { method: "POST" },
    token
  );

export const uploadScriptFile = async (
  token: string,
  file: File,
  folder = "",
  relativePath = ""
): Promise<ScriptFileDetail> => {
  const form = new FormData();
  form.append("file", file);
  if (folder.trim()) {
    form.append("folder", folder.trim());
  }
  if (relativePath.trim()) {
    form.append("relative_path", relativePath.trim());
  }
  const resp = await fetch("/api/scripts/upload", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: form,
  });
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}));
    throw new Error(data?.detail || `Upload failed (${resp.status})`);
  }
  return resp.json();
};

export const batchCreateWorkflowsFromScripts = (
  token: string,
  payload: {
    paths: string[];
    trigger_mode?: WorkflowTriggerMode;
    start_time?: string;
    window_minutes?: number;
    stagger_minutes?: number;
    timeout_seconds?: number;
    enabled?: boolean;
  }
) =>
  request<{
    created: number;
    skipped: number;
    items: Array<{ id: string; name: string; path: string }>;
    errors: string[];
  }>("/scripts/batch-create-workflows", { method: "POST", body: JSON.stringify(payload) }, token);

export const createWorkflowFromScript = (
  token: string,
  payload: {
    path: string;
    name?: string;
    trigger_mode?: WorkflowTriggerMode;
    schedule_time?: string;
    range_start?: string;
    range_end?: string;
    timeout_seconds?: number;
    extra_env_text?: string;
    enabled?: boolean;
  }
) =>
  request<WorkflowItem>(
    "/scripts/create-workflow",
    { method: "POST", body: JSON.stringify(payload) },
    token
  );

export const listScriptEnvs = (token: string) =>
  request<{ items: ScriptEnvItem[]; total: number }>("/scripts/envs", {}, token);

export const createScriptEnv = (
  token: string,
  payload: { name: string; value: string; remark?: string; enabled?: boolean }
) =>
  request<ScriptEnvItem>(
    "/scripts/envs",
    { method: "POST", body: JSON.stringify(payload) },
    token
  );

export const updateScriptEnv = (
  token: string,
  envId: string,
  payload: { name: string; value?: string; remark?: string; enabled?: boolean }
) =>
  request<ScriptEnvItem>(
    `/scripts/envs/${encodeURIComponent(envId)}`,
    { method: "PUT", body: JSON.stringify(payload) },
    token
  );

export const deleteScriptEnv = (token: string, envId: string) =>
  request<{ ok: boolean; id: string }>(
    `/scripts/envs/${encodeURIComponent(envId)}`,
    { method: "DELETE" },
    token
  );

export const batchImportScriptEnvs = (
  token: string,
  payload: { raw_text: string; overwrite?: boolean }
) =>
  request<{ imported: number; skipped: number; errors: string[] }>(
    "/scripts/envs/batch-import",
    { method: "POST", body: JSON.stringify(payload) },
    token
  );
