/** Zero-dependency native W3C WebAuthn Passkey helper. */

export function isWebAuthnSupported(): boolean {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') return false
  if (window.isSecureContext === false) return false
  return Boolean(
    typeof window.PublicKeyCredential !== 'undefined' &&
      navigator.credentials &&
      typeof navigator.credentials.create === 'function' &&
      typeof navigator.credentials.get === 'function'
  )
}

export function base64urlToBytes(input: string): Uint8Array<ArrayBuffer> {
  const clean = String(input || '').trim().replace(/-/g, '+').replace(/_/g, '/')
  const pad = '='.repeat((4 - (clean.length % 4)) % 4)
  const bin = atob(clean + pad)
  const buf = new ArrayBuffer(bin.length)
  const out = new Uint8Array(buf)
  for (let i = 0; i < bin.length; i += 1) {
    out[i] = bin.charCodeAt(i)
  }
  return out
}

export function bytesToBase64url(buffer: ArrayBuffer | Uint8Array): string {
  const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer)
  let bin = ''
  for (let i = 0; i < bytes.length; i += 1) {
    bin += String.fromCharCode(bytes[i]!)
  }
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
}

export async function runPasskeyRegistration(rawOptions: Record<string, any>): Promise<{
  id: string
  clientDataJSON: string
  attestationObject: string
  transports: string[]
}> {
  if (!isWebAuthnSupported()) {
    throw new Error('Current browser or non-HTTPS origin does not support Passkey')
  }
  const publicKey: PublicKeyCredentialCreationOptions = {
    challenge: base64urlToBytes(rawOptions.challenge),
    rp: rawOptions.rp,
    user: {
      ...rawOptions.user,
      id: base64urlToBytes(rawOptions.user.id),
    },
    pubKeyCredParams: rawOptions.pubKeyCredParams,
    timeout: rawOptions.timeout || 120000,
    attestation: rawOptions.attestation || 'none',
    authenticatorSelection: rawOptions.authenticatorSelection,
    excludeCredentials: (rawOptions.excludeCredentials || []).map((c: any) => ({
      type: c.type || 'public-key',
      id: base64urlToBytes(c.id),
      transports: c.transports,
    })),
  }
  const cred = (await navigator.credentials.create({ publicKey })) as PublicKeyCredential | null
  if (!cred) {
    throw new Error('Passkey registration was cancelled')
  }
  const resp = cred.response as AuthenticatorAttestationResponse
  const transports =
    typeof resp.getTransports === 'function' ? resp.getTransports() : []
  return {
    id: bytesToBase64url(cred.rawId),
    clientDataJSON: bytesToBase64url(resp.clientDataJSON),
    attestationObject: bytesToBase64url(resp.attestationObject),
    transports,
  }
}

export async function runPasskeyAuthentication(rawOptions: Record<string, any>): Promise<{
  id: string
  clientDataJSON: string
  authenticatorData: string
  signature: string
}> {
  if (!isWebAuthnSupported()) {
    throw new Error('Current browser or non-HTTPS origin does not support Passkey')
  }
  const publicKey: PublicKeyCredentialRequestOptions = {
    challenge: base64urlToBytes(rawOptions.challenge),
    rpId: rawOptions.rpId,
    timeout: rawOptions.timeout || 120000,
    userVerification: rawOptions.userVerification || 'preferred',
    allowCredentials: (rawOptions.allowCredentials || []).map((c: any) => ({
      type: c.type || 'public-key',
      id: base64urlToBytes(c.id),
      transports: c.transports,
    })),
  }
  const cred = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential | null
  if (!cred) {
    throw new Error('Passkey sign-in was cancelled')
  }
  const resp = cred.response as AuthenticatorAssertionResponse
  return {
    id: bytesToBase64url(cred.rawId),
    clientDataJSON: bytesToBase64url(resp.clientDataJSON),
    authenticatorData: bytesToBase64url(resp.authenticatorData),
    signature: bytesToBase64url(resp.signature),
  }
}

export function formatWebAuthnError(err: any, locale: 'zh' | 'en'): string {
  const name = String(err?.name || '')
  const msg = String(err?.message || '')
  if (name === 'NotAllowedError') {
    return locale === 'zh' ? '已取消操作或验证超时' : 'Operation cancelled or timed out'
  }
  if (name === 'InvalidStateError') {
    return locale === 'zh' ? '该设备已绑定过此 Passkey' : 'This device already has this Passkey registered'
  }
  if (name === 'SecurityError') {
    return locale === 'zh'
      ? 'Passkey 仅支持 HTTPS 域名或 localhost 本地访问'
      : 'Passkey requires HTTPS or localhost'
  }
  return msg || (locale === 'zh' ? 'Passkey 验证失败' : 'Passkey verification failed')
}
