import type { WorkflowCategory, WorkflowItem } from "../lib/api";

export const resolveWorkflowCategory = (wf: WorkflowItem): WorkflowCategory => {
  if (wf.category === "scheduled" || wf.category === "monitor" || wf.category === "workflow") {
    return wf.category;
  }
  if (wf.trigger_mode === "monitor") return "monitor";
  if (wf.trigger_mode === "daily" || wf.trigger_mode === "range" || wf.trigger_mode === "interval") return "scheduled";
  return "workflow";
};

export const cleanTargetDisplay = (raw: string): string => {
  const s = (raw || "").trim();
  if (!s) return "";
  if (s.toLowerCase() === "me") return "me";
  if (/^-?\d+$/.test(s)) return s;
  return s
    .replace(/^https?:\/\/(t\.me|telegram\.me)\//i, "@")
    .replace(/^@@+/, "@")
    .split("?")[0];
};

export const collectWorkflowTargets = (wf: WorkflowItem): string[] => {
  const list: string[] = [];
  const seen = new Set<string>();
  const push = (v?: string) => {
    const c = cleanTargetDisplay(v || "");
    if (!c) return;
    const key = c.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    list.push(c);
  };
  if (Array.isArray(wf.target_bots) && wf.target_bots.length > 0) {
    wf.target_bots.forEach((b) => push(b));
  } else if (wf.target_bot) {
    push(wf.target_bot);
  }
  for (const s of wf.steps || []) {
    if (s.enabled !== false && s.type === "switch_target" && s.target) {
      push(s.target);
    }
  }
  return list;
};

/**
 * Parse a "YYYY-MM-DD HH:MM" or ISO timestamp and format a compact relative countdown.
 */
export const formatRelativeCountdown = (
  nextRunAt: string | null | undefined,
  locale: "zh" | "en" | string = "zh"
): string => {
  const raw = (nextRunAt || "").trim();
  if (!raw) return "";
  const normalized = /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(raw)
    ? raw.replace(" ", "T")
    : raw;
  const target = new Date(normalized);
  if (Number.isNaN(target.getTime())) return "";

  const diffMs = target.getTime() - Date.now();
  if (diffMs <= 60_000) {
    return locale === "zh" ? "即将执行" : "soon";
  }
  const totalMins = Math.round(diffMs / 60_000);
  const days = Math.floor(totalMins / (60 * 24));
  const hours = Math.floor((totalMins % (60 * 24)) / 60);
  const mins = totalMins % 60;

  if (days > 0) {
    return locale === "zh"
      ? `${days}天${hours > 0 ? `${hours}小时` : ""}后`
      : `in ${days}d${hours > 0 ? ` ${hours}h` : ""}`;
  }
  if (hours > 0) {
    return locale === "zh"
      ? `${hours}小时${mins > 0 ? `${mins}分` : ""}后`
      : `in ${hours}h${mins > 0 ? ` ${mins}m` : ""}`;
  }
  return locale === "zh" ? `${mins}分钟后` : `in ${mins}m`;
};
