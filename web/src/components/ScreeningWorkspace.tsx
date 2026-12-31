import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api, type Profile } from "../api/client";
import { ApplicationWorkflows } from "./ApplicationWorkflows";
import { ApplicationAnswers } from "./ApplicationQuestions";
import { VIEWABLE } from "./DocumentViewer";

/** Review one job application alongside its original evidence. */
export function ScreeningWorkspace({ profile, initialJob, onChanged }: {
  profile: Profile; initialJob?: string; onChanged: () => Promise<void>;
}) {
  const [params, setParams] = useSearchParams();
  const [documentId, setDocumentId] = useState(() =>
    profile.documents.find(d => d.kind === "resume" || d.kind === "cv")?.id ?? profile.documents[0]?.id ?? "");
  const application = profile.applications.find(a => a.application_id === params.get("application"))
    ?? profile.applications.find(a => a.job_id === (params.get("job") ?? initialJob))
    ?? profile.applications.find(a => a.status === "active") ?? profile.applications[0];
  const document = profile.documents.find(d => d.id === documentId);
  const url = document ? api.documentDownloadUrl(profile.candidate.id, document.id) : "";
  return <section className="screening-workspace" aria-label="Candidate screening">
    <div className="screening-evidence panel">
      <header className="screening-document-head">
        <label>Review document<select value={documentId} onChange={event => setDocumentId(event.target.value)}>
          {!profile.documents.length && <option value="">No documents uploaded</option>}
          {profile.documents.map(d => <option key={d.id} value={d.id}>{d.filename}</option>)}
        </select></label>
        {document && <div className="screening-document-links"><a className="button secondary" href={url}>Download document</a>
          <a className="text-link" href={`${url}?inline=true`} target="_blank" rel="noreferrer noopener">Open document<span className="sr-only"> in a new tab</span></a></div>}
      </header>
      {document && VIEWABLE.has(document.mime_type)
        ? document.mime_type === "application/pdf"
          ? <iframe key={document.id} className="screening-document" title={`Review ${document.filename}`} src={`${url}?inline=true`} />
          : <div className="screening-image"><img src={`${url}?inline=true`} alt={document.filename} /></div>
        : <p className="screening-empty">{document ? "Download this document to read it. Preview is available for PDF, PNG and JPEG files." : "No document to preview. You can still review the application and candidate profile."}</p>}
    </div>
    <div className="screening-decision">
      <section className="card">
        <h2>Review an application</h2>
        <p className="muted">Decisions below apply only to the selected job.</p>
        <label>Application<select value={application?.application_id ?? ""} onChange={event => {
          const chosen = profile.applications.find(a => a.application_id === event.target.value);
          if (chosen) setParams(previous => { const next = new URLSearchParams(previous); next.set("job", chosen.job_id); next.set("application", chosen.application_id); return next; });
        }}>
          {!profile.applications.length && <option value="">No applications</option>}
          {profile.applications.map(a => <option key={a.application_id} value={a.application_id}>{a.job_title} · {a.stage_name ?? a.status}</option>)}
        </select></label>
        {!application && <p className="muted">This person has no application to review yet.</p>}
      </section>
      {application && <>
        <ApplicationWorkflows key={application.application_id} profile={{ ...profile, applications: [application] }} compact onChanged={onChanged} />
        <section className="card"><h2>Application answers</h2>
          {application.answers?.length ? <ApplicationAnswers answers={application.answers} /> : <p className="muted">No application answers recorded.</p>}
        </section>
        <Link className="button secondary" to={`?tab=applications&application=${application.application_id}`}>Open full application and offers</Link>
      </>}
      <p className="muted">Use Previous and Next above to keep reviewing this list. Moving or rejecting an application keeps you here to check the result.</p>
    </div>
  </section>;
}
