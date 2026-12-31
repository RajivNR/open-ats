import { useState, type FormEvent } from "react";
import { api, ApiError, request, errorMessage, type Profile, type ProfileRowKind, type SearchHit } from "../api/client";
import { post } from "../api/workflows";
import { useAuth } from "../auth";
import { ConfirmRemove } from "./ui";
import { WorkflowForm } from "./WorkflowForm";

const contactKinds = ["email", "phone", "linkedin", "github", "portfolio", "website", "other"];
const kindLabel = (kind: string) => ({ linkedin: "LinkedIn", github: "GitHub" } as Record<string, string>)[kind] ?? kind.replace(/^./, c => c.toUpperCase());
type Adding = "experience" | "education" | "skill";

/**
 * The profile's Edit tab: personal details, contact details, and adding to the
 * background. Rows already on the profile are corrected or removed where they
 * are shown, on the Overview, so this tab is only for what is not there yet.
 */
export function ProfileManagement({ profile, onChanged }: { profile: Profile; onChanged: () => Promise<void> }) {
  const { identity } = useAuth();
  const [version, setVersion] = useState(0);
  const [adding, setAdding] = useState<Adding>("experience");
  if (!identity || profile.can_edit !== true || !["owner", "admin", "recruiter", "hiring_manager"].includes(identity.role)) return <p className="muted">You can view this profile but cannot edit it.</p>;
  const base = `/candidates/${profile.candidate.id}`;
  async function add(path: string, value: unknown) { await post(base + path, value); await onChanged(); setVersion(n => n + 1); }
  const blanksToNull = (values: Record<string, string>) => Object.fromEntries(Object.entries(values).map(([key, value]) => [key, value || null]));

  return <div className="profile-edit">
    <section className="card notes-card" aria-labelledby="edit-person"><h2 id="edit-person">Personal details</h2>
      <WorkflowForm key={`person-${version}`} submitLabel="Save details" fields={([
        ["first_name", "First name"], ["last_name", "Last name"], ["preferred_name", "Preferred name"], ["headline", "Headline"],
        ["current_title", "Current title"], ["current_company", "Current company"], ["city", "City"], ["region", "Region"], ["country_code", "Country (two-letter code)"],
      ] as [string, string][]).map(([name, label]) => ({ name, label, required: ["first_name", "last_name"].includes(name), value: String(profile.candidate[name as keyof Profile["candidate"]] ?? "") }))} onSubmit={async v => {
        await request(base + "/person", { method: "PATCH", body: JSON.stringify(blanksToNull(v)) }); await onChanged();
      }} />
    </section>

    <ContactDetails profile={profile} onChanged={onChanged} />

    <section className="card notes-card" aria-labelledby="edit-background"><h2 id="edit-background">Add to the background</h2>
      <p className="section-intro">What is already on the profile is corrected or removed on the Overview, where it is shown.</p>
      <div className="segmented" role="group" aria-label="What to add">
        {(["experience", "education", "skill"] as Adding[]).map(kind => <button key={kind} type="button" aria-pressed={adding === kind}
          className={adding === kind ? "active" : ""} onClick={() => setAdding(kind)}>{kind === "experience" ? "Experience" : kind === "education" ? "Education" : "Skill"}</button>)}
      </div>
      {adding === "experience" && <WorkflowForm key={`experience-${version}`} submitLabel="Add experience" fields={[
        { name: "company", label: "Company", required: true }, { name: "title", label: "Title" }, { name: "location", label: "Location" },
        { name: "start_date", label: "Start date", type: "date" }, { name: "end_date", label: "End date", type: "date" },
        { name: "current", label: "Current role", value: "false", options: [{ value: "false", label: "No" }, { value: "true", label: "Yes" }] },
        { name: "description", label: "Description", type: "textarea" },
      ]} onSubmit={v => add("/experience", { company: v.company, title: v.title || null, location: v.location || null, start_date: v.start_date || null, end_date: v.end_date || null, is_current: v.current === "true", description: v.description || null })} />}
      {adding === "education" && <WorkflowForm key={`education-${version}`} submitLabel="Add education" fields={[
        { name: "institution", label: "Institution", required: true }, { name: "degree", label: "Degree" }, { name: "field_of_study", label: "Field of study" },
        { name: "start_date", label: "Start date", type: "date" }, { name: "end_date", label: "End date", type: "date" }, { name: "grade", label: "Grade" },
      ]} onSubmit={v => add("/education", blanksToNull(v))} />}
      {adding === "skill" && <WorkflowForm key={`skill-${version}`} submitLabel="Add skill" fields={[{ name: "name", label: "Skill", required: true }]} onSubmit={v => add("/skills", v)} />}
    </section>

    {["owner", "admin"].includes(identity.role) && <section className="card notes-card" aria-labelledby="edit-merge">
      <h2 id="edit-merge">Merge a duplicate into this profile</h2>
      <MergeDuplicate profile={profile} onMerged={async () => { await onChanged(); setVersion(n => n + 1); }} />
    </section>}
  </div>;
}

/** Every email, phone and link on the profile, each removable on its own, and a row to add one. */
function ContactDetails({ profile, onChanged }: { profile: Profile; onChanged: () => Promise<void> }) {
  const [kind, setKind] = useState("email");
  const [value, setValue] = useState("");
  const [primary, setPrimary] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const rows: { key: string; kind: ProfileRowKind; id: string; label: string; value: string; primary: boolean }[] = [
    ...profile.emails.map(r => ({ key: `e${r.id}`, kind: "emails" as ProfileRowKind, id: r.id, label: "Email", value: r.email, primary: r.is_primary })),
    ...profile.phones.map(r => ({ key: `p${r.id}`, kind: "phones" as ProfileRowKind, id: r.id, label: "Phone", value: r.phone, primary: r.is_primary })),
    ...profile.links.map(r => ({ key: `l${r.id}`, kind: "links" as ProfileRowKind, id: r.id, label: kindLabel(r.kind), value: r.url, primary: false })),
  ];

  async function run(action: () => Promise<unknown>, failure: string) {
    setBusy(true); setError("");
    try { await action(); await onChanged(); return true; }
    catch (caught) { setError(errorMessage(caught, failure)); return false; }
    finally { setBusy(false); }
  }
  async function addContact(event: FormEvent) {
    event.preventDefault();
    if (!value.trim()) return;
    const body = { kind, value: value.trim(), is_primary: primary && (kind === "email" || kind === "phone") };
    if (await run(() => post(`/candidates/${profile.candidate.id}/contacts`, body), "Could not add the contact detail.")) { setValue(""); setPrimary(false); }
  }

  return <section className="card notes-card" aria-labelledby="edit-contacts"><h2 id="edit-contacts">Contact details</h2>
    {rows.length ? <ul className="settings-list">{rows.map(row => <li key={row.key}>
      <span><span className="muted contact-kind">{row.label}</span> <strong>{row.value}</strong>{row.primary && <span className="muted"> · primary</span>}</span>
      <span className="row-actions"><ConfirmRemove what={`${row.label.toLowerCase()} ${row.value}`} busy={busy}
        onConfirm={() => void run(() => api.deleteProfileRow(profile.candidate.id, row.kind, row.id), "Could not remove it.")} /></span>
    </li>)}</ul> : <p className="muted">No contact details yet.</p>}
    <form className="settings-inline-add contact-add" onSubmit={addContact}>
      <select aria-label="Contact type" value={kind} onChange={event => setKind(event.target.value)}>
        {contactKinds.map(item => <option key={item} value={item}>{kindLabel(item)}</option>)}</select>
      <input aria-label="Address, number or URL" placeholder={kind === "email" ? "name@example.com" : kind === "phone" ? "+44 20 7946 0000" : "https://…"}
        value={value} onChange={event => setValue(event.target.value)} />
      {(kind === "email" || kind === "phone") && <label className="check"><input type="checkbox" checked={primary} onChange={event => setPrimary(event.target.checked)} />Primary</label>}
      <button type="submit" className="secondary" disabled={busy || !value.trim()}>Add contact</button>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}

/**
 * Fold a duplicate record into this one. The database keeps the merged record's
 * history under this candidate and refuses while both hold a live application
 * to the same job, so the only thing to decide here is which record is which.
 */
function MergeDuplicate({ profile, onMerged }: { profile: Profile; onMerged: () => Promise<void> }) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [chosen, setChosen] = useState<SearchHit | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const here = profile.candidate.id;
  const name = [profile.candidate.first_name, profile.candidate.last_name].filter(Boolean).join(" ") || "this candidate";

  async function search(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setBusy(true); setError(""); setChosen(null); setDone("");
    try {
      const results = await api.searchCandidates({ q: query.trim(), limit: 10 });
      setHits(results.hits.filter(hit => hit.candidate_id !== here));
    } catch (caught) {
      setError(errorMessage(caught, "Search failed."));
    } finally { setBusy(false); }
  }

  async function merge() {
    if (!chosen) return;
    setBusy(true); setError("");
    try {
      await api.mergeCandidate(here, chosen.candidate_id);
      setDone(`${chosen.name ?? "The duplicate"} was merged into ${name}.`);
      setChosen(null); setHits(null); setQuery("");
      await onMerged();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The records could not be merged.");
    } finally { setBusy(false); }
  }

  return <div className="merge-duplicate">
    <p className="muted">Find the duplicate record. Its applications, documents, notes and history move to {name}, and the duplicate stops appearing on its own. Administrators only; this cannot be undone here.</p>
    <form className="note-form" onSubmit={search}>
      <label htmlFor="merge-search">Duplicate's name or email</label>
      <input id="merge-search" value={query} onChange={e => setQuery(e.target.value)} />
      <div className="note-form-actions"><span /><button type="submit" disabled={busy || !query.trim()}>Find duplicate</button></div>
    </form>
    {hits && !hits.length && <p className="muted">No other candidates match.</p>}
    {hits && !!hits.length && <ul className="note-list" aria-label="Possible duplicates">{hits.map(hit => <li key={hit.candidate_id} className="note">
      <label className="check"><input type="radio" name="merge-source" checked={chosen?.candidate_id === hit.candidate_id} onChange={() => setChosen(hit)} />
        <span><strong>{hit.name ?? "Unnamed candidate"}</strong> <span className="muted">{[hit.email, hit.current_title, hit.current_company].filter(Boolean).join(" · ")}</span></span></label>
    </li>)}</ul>}
    {chosen && <div className="workflow-details" role="group" aria-label="Confirm merge">
      <p>Merge <strong>{chosen.name ?? "the selected candidate"}</strong>{chosen.email ? ` (${chosen.email})` : ""} into <strong>{name}</strong>?</p>
      <div className="entry-actions"><button type="button" disabled={busy} onClick={() => void merge()}>{busy ? "Merging…" : "Merge records"}</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => setChosen(null)}>Choose again</button></div>
    </div>}
    {error && <p role="alert" className="error">{error}</p>}
    {done && <p role="status">{done}</p>}
  </div>;
}
