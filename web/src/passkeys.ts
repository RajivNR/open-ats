/**
 * Passkeys in the browser (migration 0119). The server sends WebAuthn options
 * as JSON, with binary values in base64url; the browser's WebAuthn calls want
 * ArrayBuffers, and send back ArrayBuffers that the server wants as base64url.
 * Newer browsers convert both ways themselves; this does it for every browser.
 */

import { request } from "./api/client";
import type { components } from "./api/schema";

export type PasskeyRow = components["schemas"]["PasskeyRow"];
type Ceremony = components["schemas"]["Ceremony"];
type Json = Record<string, unknown>;

export function passkeysSupported(): boolean {
  return typeof window !== "undefined" && typeof window.PublicKeyCredential === "function"
    && !!navigator.credentials;
}

function fromB64(value: string): ArrayBuffer {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(value.length / 4) * 4, "=");
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return bytes.buffer;
}

function toB64(buffer: ArrayBuffer | null | undefined): string | null {
  if (!buffer) return null;
  let binary = "";
  for (const byte of new Uint8Array(buffer)) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

type Descriptor = { id: string; type: string; transports?: string[] };
const descriptors = (list: unknown) =>
  ((list as Descriptor[] | undefined) ?? []).map((d) => ({ ...d, id: fromB64(d.id) })) as PublicKeyCredentialDescriptor[];

export function creationOptions(json: Json): PublicKeyCredentialCreationOptions {
  const user = json.user as Json;
  return {
    ...(json as unknown as PublicKeyCredentialCreationOptions),
    challenge: fromB64(json.challenge as string),
    user: { ...(user as unknown as PublicKeyCredentialUserEntity), id: fromB64(user.id as string) },
    excludeCredentials: descriptors(json.excludeCredentials),
  };
}

export function requestOptions(json: Json): PublicKeyCredentialRequestOptions {
  return {
    ...(json as unknown as PublicKeyCredentialRequestOptions),
    challenge: fromB64(json.challenge as string),
    allowCredentials: descriptors(json.allowCredentials),
  };
}

export function credentialJson(credential: PublicKeyCredential): Json {
  const response = credential.response as AuthenticatorAttestationResponse & AuthenticatorAssertionResponse;
  const body: Json = { clientDataJSON: toB64(response.clientDataJSON) };
  if ("attestationObject" in response && response.attestationObject) {
    body.attestationObject = toB64(response.attestationObject);
    body.transports = typeof response.getTransports === "function" ? response.getTransports() : [];
  } else {
    body.authenticatorData = toB64(response.authenticatorData);
    body.signature = toB64(response.signature);
    body.userHandle = toB64(response.userHandle);
  }
  return {
    id: credential.id, rawId: toB64(credential.rawId), type: credential.type, response: body,
    clientExtensionResults: credential.getClientExtensionResults?.() ?? {},
    authenticatorAttachment: credential.authenticatorAttachment ?? null,
  };
}

/** Words for the browser's own refusals, which arrive as DOMExceptions. */
export function passkeyProblem(caught: unknown): string | null {
  if (!(caught instanceof DOMException)) return null;
  if (caught.name === "NotAllowedError") return "The passkey request was cancelled or timed out. Try again when you are ready.";
  if (caught.name === "InvalidStateError") return "This device already has a passkey for your account.";
  if (caught.name === "SecurityError") return "Passkeys only work at the site's own address, over https (or localhost).";
  return `Your browser could not use a passkey: ${caught.message}`;
}

const json = (method: string, body?: unknown): RequestInit => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export const passkeyApi = {
  list: () => request<PasskeyRow[]>("/auth/passkeys"),
  rename: (id: string, name: string) => request<PasskeyRow>(`/auth/passkeys/${id}`, json("PATCH", { name })),
  remove: (id: string) => request<void>(`/auth/passkeys/${id}`, json("DELETE")),
  /** Ask the device for a new passkey and keep it under this account. */
  async add(password: string, name: string): Promise<PasskeyRow> {
    const ceremony = await request<Ceremony>("/auth/passkeys/options", json("POST", { password }));
    const credential = await navigator.credentials.create({ publicKey: creationOptions(ceremony.options) });
    if (!credential) throw new DOMException("No passkey was made.", "NotAllowedError");
    return request<PasskeyRow>("/auth/passkeys", json("POST", {
      challenge_id: ceremony.challenge_id, name, credential: credentialJson(credential as PublicKeyCredential),
    }));
  },
  /** Sign in with whichever passkey the person picks. The session cookie is set on success. */
  async signIn(orgSlug?: string): Promise<void> {
    const ceremony = await request<Ceremony>("/auth/login/passkey/options", json("POST"));
    const credential = await navigator.credentials.get({ publicKey: requestOptions(ceremony.options) });
    if (!credential) throw new DOMException("No passkey was chosen.", "NotAllowedError");
    await request("/auth/login/passkey", json("POST", {
      challenge_id: ceremony.challenge_id, credential: credentialJson(credential as PublicKeyCredential),
      org_slug: orgSlug ?? null,
    }));
  },
};
