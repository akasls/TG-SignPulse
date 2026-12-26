/** Redact sensitive tokens, credentials, and encrypted blobs before copying diagnostic logs. */
export function redactDiagnosticText(raw: string): string {
  if (!raw) return ''
  return raw
    .replace(/(Bearer\s+)[A-Za-z0-9._\-+/=]{12,}/gi, '$1[REDACTED]')
    .replace(/(Basic\s+)[A-Za-z0-9._\-+/=]{8,}/gi, '$1[REDACTED]')
    .replace(/((?:X-API-Key|Proxy-Authorization|Cookie)\s*:\s*)[^\s,;]+/gi, '$1[REDACTED]')
    .replace(/\btgsp_[A-Za-z0-9\-_]{16,}\b/g, 'tgsp_[REDACTED]')
    .replace(/(\/api\/workflows\/webhook\/[^/\s]+\/)[A-Za-z0-9\-_]{12,}/gi, '$1[REDACTED]')
    .replace(/\b\d{6,12}:[A-Za-z0-9_-]{20,}\b/g, '[BOT_TOKEN_REDACTED]')
    .replace(/\bsk-[A-Za-z0-9_-]{16,}\b/g, 'sk-[REDACTED]')
    .replace(/enc:v1:[A-Za-z0-9\-_=]{16,}/g, 'enc:v1:[REDACTED]')
    .replace(/((?:tgWebAppData|initData)=)[^&#\s"']+/gi, '$1[REDACTED]')
    .replace(/([?&](?:api_key|apikey|key|clientKey|token|access_token|bot_token|secret|password|auth)=)[^&#\s"']+/gi, '$1[REDACTED]')
    .replace(/(https?|socks5h?|socks4):\/\/([^:\s/@]+):([^@\s/]+)@/gi, '$1://$2:[REDACTED]@')
}
