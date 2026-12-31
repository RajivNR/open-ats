/**
 * The candidate experience survey, reached from its email (migration 0079).
 *
 * No session and no workspace chrome. Four questions, answered once, and kept
 * apart from the person who answered them.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router";
import { ApiError } from "../api/client";
import { BrandedPage } from "../components/CareersSite";
import { STATEMENTS, surveyApi, type SurveyPage as Page } from "../api/survey";

const AGREEMENT = ["Strongly disagree", "Disagree", "Neither", "Agree", "Strongly agree"];

export function SurveyPage() {
  const { token = "" } = useParams();
  const [page, setPage] = useState<Page | null>(null);
  const [loadError, setLoadError] = useState("");
  const [recommend, setRecommend] = useState<number | null>(null);
  const [ratings, setRatings] = useState<Record<string, number>>({});
  const [better, setBetter] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setPage(await surveyApi.page(token));
    } catch (caught) {
      setLoadError(caught instanceof ApiError && caught.status !== 404
        ? caught.message
        : "This survey link does not exist. Check the address in your email.");
    }
  }, [token]);

  useEffect(() => { document.title = "How was applying?"; void load(); }, [load]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (recommend === null) return;
    setBusy(true); setError("");
    try {
      setPage(await surveyApi.answer(token, {
        recommend,
        kept_informed: ratings.kept_informed ?? null,
        treated_well: ratings.treated_well ?? null,
        reasonable_time: ratings.reasonable_time ?? null,
        better: better.trim() || null,
      }));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That did not go through. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  if (loadError) return <div className="careers survey-page"><h1>How was applying?</h1><p role="alert">{loadError}</p></div>;
  if (!page) return <p className="centred muted">Loading…</p>;
  if (page.state === "answered") {
    return <BrandedPage brand={page.brand} className="survey-page">{!page.brand && <p className="muted">{page.organization}</p>}<h1>Thank you</h1>
      <p>Your answers have been added to the others. You can close this page.</p></BrandedPage>;
  }
  if (page.state === "expired") {
    return <BrandedPage brand={page.brand} className="survey-page">{!page.brand && <p className="muted">{page.organization}</p>}<h1>This survey has closed</h1>
      <p>Thank you all the same.</p></BrandedPage>;
  }

  return <BrandedPage brand={page.brand} className="survey-page">
    {!page.brand && <p className="muted">{page.organization}</p>}
    <h1>How was applying for {page.job_title}?</h1>
    <p>Four quick questions. Your answers are anonymous: the team sees totals, never who said what.</p>
    {error && <p className="error" role="alert">{error}</p>}
    <form className="form-card apply survey-form" aria-label="Survey" onSubmit={(event) => void submit(event)}>
      <fieldset className="survey-scale">
        <legend>How likely are you to recommend applying to {page.organization} to a friend? <span className="required">*</span></legend>
        <div className="survey-numbers" role="radiogroup" aria-label="0 is not at all likely, 10 is extremely likely">
          {Array.from({ length: 11 }, (_, n) => <label key={n} className={recommend === n ? "chosen" : ""}>
            <input type="radio" name="recommend" value={n} checked={recommend === n} onChange={() => setRecommend(n)} />
            <span>{n}</span>
          </label>)}
        </div>
        <p className="survey-ends muted"><span>Not at all likely</span><span>Extremely likely</span></p>
      </fieldset>
      {STATEMENTS.map((statement) => <fieldset key={statement.key} className="survey-scale">
        <legend>{statement.text}</legend>
        <div className="survey-agreement">
          {AGREEMENT.map((label, index) => <label key={label} className="check inline">
            <input type="radio" name={statement.key} checked={ratings[statement.key] === index + 1}
              onChange={() => setRatings({ ...ratings, [statement.key]: index + 1 })} />{label}
          </label>)}
        </div>
      </fieldset>)}
      <label htmlFor="survey-better">What is one thing we could do better? (optional)</label>
      <textarea id="survey-better" rows={3} maxLength={2000} value={better} onChange={(event) => setBetter(event.target.value)} />
      <p className="form-hint">Please leave out names and anything that would identify you.</p>
      <button type="submit" disabled={busy || recommend === null}>{busy ? "Sending…" : "Send my answers"}</button>
    </form>
  </BrandedPage>;
}
