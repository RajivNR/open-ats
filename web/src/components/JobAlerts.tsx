/**
 * Job alerts and the talent community on the careers site (migration 0096).
 *
 * The sign-up sits under the list of roles: an address, and optionally what
 * kind of job. Nothing is sent until the person follows the link we email
 * them, and every alert email opens the alert again to change or stop it.
 * Joining the talent community is a separate, unticked box, because being kept
 * on file is its own consent.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import { api, errorMessage, type CareersJobList } from "../api/client";
import { careersSiteApi, type AlertOptions, type AlertView } from "../api/careersSite";
import { arrange, indent } from "../departments";
import { CareersPage } from "./CareersSite";

/**
 * The departments offered, drawn as the tree they are.
 *
 * Choosing one covers everything inside it (migration 0148), so a flat list
 * would hide what the choice is actually asking for: picking "Engineering"
 * with "Platform" listed beside it as an equal reads like one of several, not
 * like the one that includes the other.
 */
function departmentOptions(departments: AlertOptions["departments"]) {
  return arrange(departments.map((row) => ({
    id: String(row.id), name: row.name, parent_id: row.parent_id ? String(row.parent_id) : null,
  })));
}

/** Said once, wherever the choice is made, and only when there is a tree to explain. */
const INCLUDES_INSIDE = "Choosing a department includes the teams inside it.";

function nested(departments: AlertOptions["departments"]) {
  return departments.some((row) => row.parent_id);
}

export function JobAlertSignUp({ slug, open: startOpen = false }: { slug: string; open?: boolean }) {
  const [options, setOptions] = useState<AlertOptions | null>(null);
  const [open, setOpen] = useState(startOpen);
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [department, setDepartment] = useState("");
  const [place, setPlace] = useState("");
  const [keywords, setKeywords] = useState("");
  const [community, setCommunity] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  useEffect(() => {
    careersSiteApi.alertOptions(slug).then(setOptions).catch(() => setOptions(null));
  }, [slug]);
  useEffect(() => setOpen(startOpen), [startOpen]);
  if (!options?.enabled) return null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const answer = await careersSiteApi.signUp(slug, {
        email: email.trim(), name: name.trim() || null, department_id: department || null,
        place: place.trim() || null, keywords: keywords.trim() || null, join_community: community,
      });
      setSent(answer.message);
    } catch (caught) {
      setError(errorMessage(caught, "That did not go through. Please try again."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="job-alerts" aria-labelledby="job-alerts-title">
      <h2 id="job-alerts-title">Hear about new roles</h2>
      {sent ? (
        <p role="status" className="job-alerts-sent">{sent}</p>
      ) : !open ? (
        <>
          <p className="muted">Not the right role yet? Get an email when a job like the one you want goes up.</p>
          <button type="button" className="secondary" onClick={() => setOpen(true)}>Set up a job alert</button>
        </>
      ) : (
        <form onSubmit={submit} className="job-alerts-form">
          <p className="muted">One email at most a day, only when a matching job goes up. Every email has a link to stop them.</p>
          <div className="pair">
            <div>
              <label htmlFor="alert-email">Email</label>
              <input id="alert-email" type="email" required autoComplete="email" maxLength={320}
                value={email} onChange={(e) => setEmail(e.target.value)} />
            </div>
            <div>
              <label htmlFor="alert-name">Name (optional)</label>
              <input id="alert-name" autoComplete="name" maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
            </div>
          </div>
          <div className="pair">
            {options.departments.length > 0 && (
              <div>
                <label htmlFor="alert-department">Department</label>
                <select id="alert-department" value={department} onChange={(e) => setDepartment(e.target.value)}
                  aria-describedby={nested(options.departments) ? "alert-department-note" : undefined}>
                  <option value="">Any department</option>
                  {departmentOptions(options.departments).map(({ entry, depth }) => (
                    <option key={entry.id} value={entry.id}>{indent(depth)}{entry.name}</option>
                  ))}
                </select>
                {nested(options.departments) && <p className="hint" id="alert-department-note">{INCLUDES_INSIDE}</p>}
              </div>
            )}
            <div>
              <label htmlFor="alert-place">City or country (optional)</label>
              <input id="alert-place" maxLength={100} value={place} placeholder="Remote jobs always count"
                onChange={(e) => setPlace(e.target.value)} />
            </div>
          </div>
          <label htmlFor="alert-keywords">Words to look for (optional)</label>
          <input id="alert-keywords" maxLength={200} value={keywords} placeholder="nurse, python, design"
            onChange={(e) => setKeywords(e.target.value)} />
          <label className="check">
            <input type="checkbox" checked={community} onChange={(e) => setCommunity(e.target.checked)} />
            <span>Also join our talent community: keep my name and email on file so a recruiter can tell me about roles that suit me.
              I can withdraw this at any time in the candidate portal.</span>
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <button type="submit" disabled={busy || !email.trim()}>{busy ? "Sending…" : "Email me a link to confirm"}</button>
        </form>
      )}
    </section>
  );
}

/** The organization behind a careers address, for the page's look. */
function useCareersOrg(slug: string | undefined) {
  const [org, setOrg] = useState<CareersJobList["organization"] | null>(null);
  useEffect(() => {
    if (!slug) return;
    api.careersJobs(slug).then((list) => setOrg(list.organization)).catch(() => setOrg(null));
  }, [slug]);
  return org;
}

/** The secret in a link's fragment, which never reaches a server log. */
function tokenFromHash(): string {
  return decodeURIComponent(window.location.hash.replace(/^#/, ""));
}

export function JobAlertConfirmPage() {
  const { slug } = useParams();
  const org = useCareersOrg(slug);
  const [result, setResult] = useState<{ community: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!slug) return;
    const token = tokenFromHash();
    if (!token) { setError("This link is missing its code. Please use the link from the email."); return; }
    careersSiteApi.confirm(slug, token)
      .then((answer) => setResult({ community: answer.community }))
      .catch((caught) => setError(errorMessage(caught, "That link did not work.")));
  }, [slug]);
  return (
    <CareersPage org={org} to={`/careers/${slug}`}>
      <div className="alert-page">
        <h1>Job alerts</h1>
        {!result && !error && <p className="muted" role="status">Confirming…</p>}
        {error && <p className="error" role="alert">{error}</p>}
        {result && (
          <div role="status">
            <p className="lead">You're signed up. We'll email you when a matching job goes up.</p>
            {result.community && <p>You have also joined our talent community, so a recruiter may get in touch about roles that suit you.</p>}
            <p className="muted">Each email has a link to change what you hear about or stop the emails.</p>
          </div>
        )}
        <p><Link to={`/careers/${slug}`}>See the roles open now</Link></p>
      </div>
    </CareersPage>
  );
}

export function JobAlertManagePage() {
  const { slug } = useParams();
  const org = useCareersOrg(slug);
  const [token] = useState(tokenFromHash);
  const [alert, setAlert] = useState<AlertView | null>(null);
  const [options, setOptions] = useState<AlertOptions | null>(null);
  const [department, setDepartment] = useState("");
  const [place, setPlace] = useState("");
  const [keywords, setKeywords] = useState("");
  const [stopped, setStopped] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!slug) return;
    if (!token) { setError("This link is missing its code. Please use the link from the email."); return; }
    careersSiteApi.viewAlert(slug, token).then((found) => {
      setAlert(found);
      setDepartment(found.department_id ?? "");
      setPlace(found.place ?? "");
      setKeywords(found.keywords ?? "");
    }).catch((caught) => setError(errorMessage(caught, "That alert could not be found.")));
    careersSiteApi.alertOptions(slug).then(setOptions).catch(() => setOptions(null));
  }, [slug, token]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!slug) return;
    setNotice(null);
    try {
      setAlert(await careersSiteApi.changeAlert(slug, token, {
        department_id: department || null, place: place.trim() || null, keywords: keywords.trim() || null,
      }));
      setNotice("Saved. New jobs are matched against this from now on.");
    } catch (caught) {
      setError(errorMessage(caught, "That did not save."));
    }
  }

  async function stop() {
    if (!slug) return;
    try {
      await careersSiteApi.stopAlert(slug, token);
      setStopped(true);
    } catch (caught) {
      setError(errorMessage(caught, "That did not work. Please try again."));
    }
  }

  return (
    <CareersPage org={org} to={`/careers/${slug}`}>
      <div className="alert-page">
        <h1>Your job alert</h1>
        {stopped ? (
          <div role="status">
            <p className="lead">Stopped. We won't email you about new jobs, and we have deleted your address from our alerts.</p>
            {alert?.in_community && <p>You are still in our talent community. To leave it, use <Link to={`/careers/${slug}/portal`}>the candidate portal</Link>.</p>}
          </div>
        ) : error ? (
          <p className="error" role="alert">{error}</p>
        ) : !alert ? (
          <p className="muted" role="status">Loading…</p>
        ) : (
          <>
            <p>Emails go to <strong>{alert.email}</strong> when a matching job goes up.</p>
            <form onSubmit={save} className="job-alerts-form">
              {(options?.departments.length ?? 0) > 0 && (
                <>
                  <label htmlFor="manage-department">Department</label>
                  <select id="manage-department" value={department} onChange={(e) => setDepartment(e.target.value)}
                    aria-describedby={nested(options!.departments) ? "manage-department-note" : undefined}>
                    <option value="">Any department</option>
                    {departmentOptions(options!.departments).map(({ entry, depth }) => (
                      <option key={entry.id} value={entry.id}>{indent(depth)}{entry.name}</option>
                    ))}
                  </select>
                  {nested(options!.departments) && <p className="hint" id="manage-department-note">{INCLUDES_INSIDE}</p>}
                </>
              )}
              <label htmlFor="manage-place">City or country</label>
              <input id="manage-place" maxLength={100} value={place} placeholder="Anywhere" onChange={(e) => setPlace(e.target.value)} />
              <label htmlFor="manage-keywords">Words to look for</label>
              <input id="manage-keywords" maxLength={200} value={keywords} placeholder="Any job" onChange={(e) => setKeywords(e.target.value)} />
              {notice && <p role="status" className="muted">{notice}</p>}
              <div className="job-actions">
                <button type="submit">Save changes</button>
                <button type="button" className="secondary danger" onClick={() => void stop()}>Stop these emails</button>
              </div>
            </form>
          </>
        )}
        <p><Link to={`/careers/${slug}`}>See the roles open now</Link></p>
      </div>
    </CareersPage>
  );
}
