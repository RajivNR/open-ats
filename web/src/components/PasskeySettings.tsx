/**
 * Your passkeys (migration 0119): sign in with a fingerprint, face or device
 * PIN instead of a password. Adding one asks for the password again, then the
 * device makes the key; only its public half reaches openATS.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import { formatDate } from "../dates";
import { passkeyApi, passkeyProblem, passkeysSupported, type PasskeyRow } from "../passkeys";

function guessName(): string {
  const agent = navigator.userAgent;
  if (/iPhone/.test(agent)) return "iPhone";
  if (/iPad/.test(agent)) return "iPad";
  if (/Android/.test(agent)) return "Android phone";
  if (/Mac OS X/.test(agent)) return "Mac";
  if (/Windows/.test(agent)) return "Windows computer";
  return "This device";
}

export function PasskeySettings() {
  const [rows, setRows] = useState<PasskeyRow[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [password, setPassword] = useState("");
  const [name, setName] = useState(guessName);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [newName, setNewName] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    passkeyApi.list().then(found => { if (live) setRows(found); })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load your passkeys.")); });
    return () => { live = false; };
  }, []);

  async function act(run: () => Promise<string>) {
    if (busy) return;
    setBusy(true); setError(""); setStatus("");
    try { setStatus(await run()); }
    catch (caught) { setError(passkeyProblem(caught) ?? errorMessage(caught, "That did not work.")); }
    finally { setBusy(false); }
  }

  function add(event: FormEvent) {
    event.preventDefault();
    void act(async () => {
      const made = await passkeyApi.add(password, name.trim() || guessName());
      setRows(current => [...(current ?? []), made]);
      setAdding(false); setPassword("");
      return `Passkey "${made.name}" added. Next time, choose "Sign in with a passkey".`;
    });
  }

  const supported = passkeysSupported();
  return <section className="form-card apply two-factor" aria-labelledby="passkeys-title">
    <h2 id="passkeys-title">Passkeys</h2>
    <p className="muted">Sign in with your fingerprint, face or device PIN instead of a password. A passkey works only on this site, so it cannot be phished, and it counts as two-factor sign-in.</p>
    {!supported && <p className="hint" role="status">This browser cannot use passkeys. Try a current version of Chrome, Edge, Safari or Firefox.</p>}
    {rows && !rows.length && <p>No passkeys yet.</p>}
    {!!rows?.length && <ul className="passkey-list">
      {rows.map(row => <li key={row.id}>
        {renaming === row.id
          ? <form className="passkey-rename" onSubmit={event => { event.preventDefault(); void act(async () => {
              const saved = await passkeyApi.rename(row.id, newName.trim());
              setRows(current => current?.map(item => item.id === row.id ? saved : item) ?? null);
              setRenaming(null); return "Passkey renamed."; }); }}>
              <label htmlFor={`passkey-name-${row.id}`} className="sr-only">New name for {row.name}</label>
              <input id={`passkey-name-${row.id}`} required maxLength={60} value={newName} onChange={event => setNewName(event.target.value)} />
              <button type="submit" disabled={busy || !newName.trim()}>Save</button>
              <button type="button" className="secondary" onClick={() => setRenaming(null)}>Cancel</button>
            </form>
          : <div className="passkey-row">
              <span><strong>{row.name}</strong>{" "}
                <small className="muted">{row.backed_up ? "Synced" : "This device only"} · added {formatDate(row.created_at)}
                  {row.last_used_at ? ` · last used ${formatDate(row.last_used_at)}` : " · not used yet"}</small></span>
              <span className="entry-actions">
                <button type="button" className="secondary" onClick={() => { setRenaming(row.id); setNewName(row.name); }}>Rename</button>
                {removing === row.id
                  ? <><button type="button" disabled={busy} onClick={() => void act(async () => {
                        await passkeyApi.remove(row.id);
                        setRows(current => current?.filter(item => item.id !== row.id) ?? null);
                        setRemoving(null); return `Passkey "${row.name}" removed. Also delete it from the device or password manager.`; })}>Remove {row.name}</button>
                      <button type="button" className="secondary" onClick={() => setRemoving(null)}>Keep it</button></>
                  : <button type="button" className="secondary" onClick={() => setRemoving(row.id)}>Remove…</button>}
              </span>
            </div>}
      </li>)}
    </ul>}
    {adding
      ? <form onSubmit={add} aria-label="Add a passkey">
          <label htmlFor="passkey-name">Name it</label>
          <input id="passkey-name" required maxLength={60} value={name} onChange={event => setName(event.target.value)} />
          <label htmlFor="passkey-password">Your password</label>
          <input id="passkey-password" type="password" autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)} />
          <p className="hint">Your device then asks for your fingerprint, face or PIN.</p>
          <div className="entry-actions">
            <button type="submit" disabled={busy || !password}>{busy ? "Waiting for your device…" : "Add passkey"}</button>
            <button type="button" className="secondary" onClick={() => { setAdding(false); setPassword(""); }}>Cancel</button>
          </div>
        </form>
      : <button type="button" disabled={!supported} onClick={() => { setAdding(true); setStatus(""); }}>Add a passkey</button>}
    {status && <p role="status">{status}</p>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}
