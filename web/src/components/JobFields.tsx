/**
 * The fields a job is described with, shared by creating a job and editing one:
 * pay range, places, and the details form and summary.
 */

import { useState } from "react";
import type { JobDetail, JobLocation, JobPatch } from "../api/client";
import { formatPay, PAY_INTERVALS, payDraft, payFields, payProblem, type PayDraft, type PayInterval } from "../pay";
import { COUNTRIES, formatPlace } from "../places";
import { FormattedTextEditor } from "./FormattedTextEditor";
import { FormattedText } from "../formatting";
import { AiAssist } from "./AiAssist";

/** An empty cell that says so, rather than a dash a screen reader reads aloud. */
export function Unrecorded() {
  return <span className="unrecorded" aria-label="Not recorded">—</span>;
}

/** The pay range inputs, shared by creating a job and editing one. */
export function PayRangeFields({ idPrefix, value, onChange, note }: {
  idPrefix: string;
  value: PayDraft;
  onChange: (next: PayDraft) => void;
  note?: string;
}) {
  const problem = payProblem(value);
  const set = (patch: Partial<PayDraft>) => onChange({ ...value, ...patch });
  return (
    <fieldset className="pay-range">
      <legend>Pay range (optional)</legend>
      <div className="pair">
        <div>
          <label htmlFor={`${idPrefix}-min`}>Minimum</label>
          <input id={`${idPrefix}-min`} type="number" min={0} step="any" value={value.min}
            onChange={(event) => set({ min: event.target.value })} />
        </div>
        <div>
          <label htmlFor={`${idPrefix}-max`}>Maximum</label>
          <input id={`${idPrefix}-max`} type="number" min={0} step="any" value={value.max}
            onChange={(event) => set({ max: event.target.value })} />
        </div>
      </div>
      <div className="pair">
        <div>
          <label htmlFor={`${idPrefix}-currency`}>Currency</label>
          <input id={`${idPrefix}-currency`} maxLength={3} placeholder="GBP" value={value.currency}
            onChange={(event) => set({ currency: event.target.value.toUpperCase() })} />
        </div>
        <div>
          <label htmlFor={`${idPrefix}-interval`}>Per</label>
          <select id={`${idPrefix}-interval`} value={value.interval}
            onChange={(event) => set({ interval: event.target.value as PayInterval })}>
            {PAY_INTERVALS.map((interval) => <option key={interval} value={interval}>{interval}</option>)}
          </select>
        </div>
      </div>
      <p className="muted">{note ?? "Shown on the careers site when the job is published."}</p>
      {problem && <p className="error" role="alert">{problem}</p>}
    </fieldset>
  );
}

/** A location as typed into a form: blank strings until it is sent. */
export interface LocationDraft {
  city: string;
  region: string;
  country_code: string;
}

export function locationDrafts(places: JobLocation[]): LocationDraft[] {
  return places.map((place) => ({
    city: place.city ?? "", region: place.region ?? "", country_code: place.country_code,
  }));
}

/** What the API takes. A remote job's places are countries, so the rest is dropped. */
export function locationFields(drafts: LocationDraft[], remote: boolean): JobLocation[] {
  return drafts
    .filter((row) => row.country_code || row.city.trim() || row.region.trim())
    .map((row) => ({
      city: remote ? null : row.city.trim() || null,
      region: remote ? null : row.region.trim() || null,
      country_code: row.country_code,
    }));
}

export function locationProblem(drafts: LocationDraft[]): string | null {
  return drafts.some((row) => !row.country_code && (row.city.trim() || row.region.trim()))
    ? "Choose a country for every location."
    : null;
}

export function LocationsFields({ idPrefix, remote, value, onChange }: {
  idPrefix: string;
  remote: boolean;
  value: LocationDraft[];
  onChange: (next: LocationDraft[]) => void;
}) {
  const problem = locationProblem(value);
  const set = (index: number, patch: Partial<LocationDraft>) =>
    onChange(value.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  const noun = remote ? "country" : "location";
  return (
    <fieldset className="pay-range locations">
      <legend>{remote ? "Countries hires can live in" : "Locations"}</legend>
      {value.map((row, index) => (
        <div className="location-row" key={index}>
          {!remote && (
            <div className="pair">
              <div>
                <label htmlFor={`${idPrefix}-${index}-city`}>City</label>
                <input id={`${idPrefix}-${index}-city`} value={row.city}
                  onChange={(event) => set(index, { city: event.target.value })} />
              </div>
              <div>
                <label htmlFor={`${idPrefix}-${index}-region`}>Region or state</label>
                <input id={`${idPrefix}-${index}-region`} value={row.region}
                  onChange={(event) => set(index, { region: event.target.value })} />
              </div>
            </div>
          )}
          <div className="pair">
            <div>
              <label htmlFor={`${idPrefix}-${index}-country`}>Country</label>
              <select id={`${idPrefix}-${index}-country`} value={row.country_code}
                onChange={(event) => set(index, { country_code: event.target.value })}>
                <option value="">Choose a country</option>
                {COUNTRIES.map((country) => <option key={country.code} value={country.code}>{country.name}</option>)}
              </select>
            </div>
            <div className="location-remove">
              <button type="button" className="review-remove"
                onClick={() => onChange(value.filter((_, i) => i !== index))}>
                Remove {noun}
              </button>
            </div>
          </div>
        </div>
      ))}
      <button type="button" className="location-add"
        onClick={() => onChange([...value, { city: "", region: "", country_code: "" }])}>
        Add a {noun}
      </button>
      <p className="muted">
        {remote
          ? "A remote job lists the countries its hires may live in."
          : "Where the work is done."}{" "}
        Google for Jobs lists a published job only when it has at least one country.
      </p>
      {problem && <p className="error" role="alert">{problem}</p>}
    </fieldset>
  );
}

export function JobDetailsSummary({ job }: { job: JobDetail }) {
  const places = job.locations.map(formatPlace).join("; ");
  return (
    <section className="card job-details">
      <h2>Job details</h2>
      <p className="muted">
        {job.is_remote ? "Remote" : "Location"}{job.is_remote && places ? ", from" : ""}: {places || (job.is_remote ? "anywhere" : "not stated")}
      </p>
      <p className="muted">Pay: {formatPay(job) ?? "not stated"}</p>
      {job.experience_min_years != null && job.experience_max_years != null
        && <p className="muted">Experience: {job.experience_min_years} to {job.experience_max_years} years</p>}
      <h3>Description</h3>
      {job.description_md ? <FormattedText className="job-body posting-preview formatted" text={job.description_md} /> : <p className="muted">None written.</p>}
      <h3>Requirements</h3>
      {job.requirements_md ? <FormattedText className="job-body posting-preview formatted" text={job.requirements_md} /> : <p className="muted">None written.</p>}
    </section>
  );
}

export type DetailsPatch = Pick<JobPatch, "title" | "openings" | "description_md" | "requirements_md"
  | "salary_min" | "salary_max" | "salary_currency" | "salary_interval" | "is_remote" | "locations" | "target_filled_by"
  | "experience_min_years" | "experience_max_years">;

export function JobDetailsForm({ job, busy, onSave }: {
  job: JobDetail;
  busy: boolean;
  onSave: (patch: DetailsPatch) => Promise<boolean>;
}) {
  const [title, setTitle] = useState(job.title);
  const [openings, setOpenings] = useState(job.openings);
  const [fillBy, setFillBy] = useState(job.target_filled_by ?? "");
  const [description, setDescription] = useState(job.description_md ?? "");
  const [requirements, setRequirements] = useState(job.requirements_md ?? "");
  const [pay, setPay] = useState<PayDraft>(payDraft(job));
  const [remote, setRemote] = useState(job.is_remote);
  const [places, setPlaces] = useState<LocationDraft[]>(locationDrafts(job.locations));
  const [minYears, setMinYears] = useState(job.experience_min_years == null ? "" : String(job.experience_min_years));
  const [maxYears, setMaxYears] = useState(job.experience_max_years == null ? "" : String(job.experience_max_years));
  const [saved, setSaved] = useState(false);

  const payChanged = JSON.stringify(payFields(pay)) !== JSON.stringify(payFields(payDraft(job)));
  const placesChanged = remote !== job.is_remote || JSON.stringify(locationFields(places, remote))
    !== JSON.stringify(locationFields(locationDrafts(job.locations), job.is_remote));
  const fillByChanged = fillBy !== (job.target_filled_by ?? "");
  const years = (text: string) => (text.trim() === "" ? null : Number(text));
  const experienceChanged = years(minYears) !== (job.experience_min_years ?? null) || years(maxYears) !== (job.experience_max_years ?? null);
  const experienceProblem = (years(minYears) == null) !== (years(maxYears) == null)
    ? "Give both the fewest and the most years, or neither."
    : (years(minYears) ?? 0) > (years(maxYears) ?? 50) ? "The fewest years cannot be more than the most." : null;
  const changed = title.trim() !== job.title || openings !== job.openings || fillByChanged
    || description !== (job.description_md ?? "") || requirements !== (job.requirements_md ?? "")
    || payChanged || placesChanged || experienceChanged;
  const problem = payProblem(pay) ?? locationProblem(places) ?? experienceProblem;
  const edited = <T,>(setter: (value: T) => void) => (value: T) => { setter(value); setSaved(false); };

  return (
    <form
      className="card job-details"
      onSubmit={(event) => {
        event.preventDefault();
        if (problem) return;
        setSaved(false);
        void onSave({
          title: title.trim(), openings, description_md: description || null, requirements_md: requirements || null,
          // Pay goes only when it changed, so saving a title never trips over a range.
          ...(payChanged ? payFields(pay) : {}),
          ...(placesChanged ? { is_remote: remote, locations: locationFields(places, remote) } : {}),
          ...(fillByChanged ? { target_filled_by: fillBy || null } : {}),
          ...(experienceChanged ? { experience_min_years: years(minYears), experience_max_years: years(maxYears) } : {}),
        }).then(setSaved);
      }}
    >
      <h2>Job details</h2>
      <div className="pair">
        <div>
          <label htmlFor="edit-title">Title</label>
          <input id="edit-title" required value={title} onChange={(event) => edited(setTitle)(event.target.value)} />
        </div>
        <div>
          <label htmlFor="edit-openings">Openings</label>
          <input id="edit-openings" type="number" min={1} max={999} value={openings}
            onChange={(event) => edited(setOpenings)(Number(event.target.value) || 1)} />
        </div>
      </div>
      <label htmlFor="edit-fill-by">Fill by (optional)</label>
      <input id="edit-fill-by" type="date" value={fillBy} onChange={(event) => edited(setFillBy)(event.target.value)} />
      <label htmlFor="edit-description">Description</label>
      <FormattedTextEditor id="edit-description" label="Description" rows={6} value={description} onChange={edited(setDescription)} />
      <AiAssist ask={{ purpose: "job_description", job_id: job.job_id }} onUse={edited(setDescription)} useLabel="Put it in the description" />
      <label htmlFor="edit-requirements">Requirements</label>
      <FormattedTextEditor id="edit-requirements" label="Requirements" rows={5} value={requirements} onChange={edited(setRequirements)} />
      <fieldset className="pair experience-range">
        <legend>Experience asked for (optional, years)</legend>
        <div>
          <label htmlFor="edit-experience-min">Fewest</label>
          <input id="edit-experience-min" type="number" min={0} max={50} inputMode="numeric" value={minYears}
            onChange={(event) => edited(setMinYears)(event.target.value)} />
        </div>
        <div>
          <label htmlFor="edit-experience-max">Most</label>
          <input id="edit-experience-max" type="number" min={0} max={50} inputMode="numeric" value={maxYears}
            onChange={(event) => edited(setMaxYears)(event.target.value)} />
        </div>
      </fieldset>
      {experienceProblem && <p className="error" role="alert">{experienceProblem}</p>}
      <PayRangeFields idPrefix="edit-salary" value={pay} onChange={edited(setPay)}
        note={job.is_published ? "The careers site shows pay changes as soon as they are saved." : undefined} />
      <label className="check">
        <input type="checkbox" checked={remote} onChange={(event) => edited(setRemote)(event.target.checked)} />
        <span>Remote</span>
      </label>
      <LocationsFields idPrefix="edit-location" remote={remote} value={places} onChange={edited(setPlaces)} />
      <p className="muted">The careers site shows the posting wording below, which is published separately.</p>
      <div className="job-actions">
        <button type="submit" disabled={busy || !changed || !title.trim() || !!problem}>Save details</button>
        {saved && !changed && <span role="status" className="muted">Saved.</span>}
      </div>
    </form>
  );
}

