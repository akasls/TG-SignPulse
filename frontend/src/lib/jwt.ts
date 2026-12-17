export const AUTH_TOKEN_STORAGE_KEY = 'tg-signer-token'

export function getAuthToken(): string {
  if (typeof window === 'undefined' || !window.localStorage) return ''
  try {
    return window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

export function setAuthToken(token: string): void {
  if (typeof window === 'undefined' || !window.localStorage) return
  try {
    window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token)
  } catch {}
}

export function clearAuthToken(): void {
  if (typeof window === 'undefined' || !window.localStorage) return
  try {
    window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY)
  } catch {}
}

export interface JwtPayload {
  sub?: string
  exp?: number
  iat?: number
  [key: string]: unknown
}

/**
 * Decode the payload segment of a JWT using RFC 7515 Base64URL decoding.
 * Standard `atob()` fails whenever a JWT contains `-`, `_`, or omits `=` padding.
 */
export function decodeJwtPayload(token: string): JwtPayload | null {
  if (!token || typeof token !== 'string') return null
  const parts = token.split('.')
  if (parts.length < 2 || !parts[1]) return null
  try {
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/')
    const padLength = (4 - (base64.length % 4)) % 4
    const padded = base64 + '='.repeat(padLength)
    const binary = atob(padded)
    const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0))
    const json = new TextDecoder().decode(bytes)
    const parsed = JSON.parse(json)
    return parsed && typeof parsed === 'object' ? (parsed as JwtPayload) : null
  } catch {
    return null
  }
}

export function isJwtTokenValid(token: string | null | undefined, nowMs = Date.now()): boolean {
  if (!token) return false
  const payload = decodeJwtPayload(token)
  if (!payload) return false
  if (typeof payload.exp === 'number') {
    return payload.exp * 1000 >= nowMs
  }
  return true
}
