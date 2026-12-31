/**
 * Searches someone keeps on the Candidates page (migration 0093), with how
 * many people are new in each since they last opened it, and an optional
 * daily email when new people match.
 */

import { useEffect, useState } from "react";
import { candidatesApi, type SavedFilters, type SavedSearch } from "../api/candidates";
import { errorMessage } from "../api/client";
import { ConfirmRemove } from "./ui";
import { usePinnedViews } from "./WorkspaceViews";

export function SavedSearches({ current, canSave, onOpen }: {
  current: SavedFilters;
  canSave: boolean;
  onOpen: (filters: SavedFilters, newSince: string | null) => void;
}) {
  const [saved, setSaved] = useState<SavedSearch[]>([]);
  const [pinned, setPinned] = usePinnedViews();
  const [naming, setNaming] = useState(false);
  const [managing, setManaging] = useState(false);
  const [name, setName] = useState("");
  const [alert, setAlert] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);

  useEffect(() => {
    candidatesApi.savedSearches().then(setSaved).catch(() => setSaved([]));
  }, []);

  async function open(search: SavedSearch) {
    setMessage(null);
    try {
      const opened = await candidatesApi.openSearch(search.id);
      setSaved((rows) => rows.map((row) => (row.id === search.id ? { ...row, new_count: 0 } : row)));
      onOpen(opened.filters, search.new_count ? opened.new_since : null);
    } catch (caught) {
      setMessage({ text: errorMessage(caught, "Could not open it."), error: true });
    }
  }

  async function change(search: SavedSearch, body: { alert?: boolean; filters?: SavedFilters }, said: string) {
    try {
      const updated = await candidatesApi.changeSearch(search.id, body);
      setSaved((rows) => rows.map((row) => (row.id === search.id ? updated : row)));
      setMessage({ text: said, error: false });
    } catch (caught) {
      setMessage({ text: errorMessage(caught, "Could not change it."), error: true });
    }
  }

  return (
    <div className="saved-searches">
      {saved.length > 0 && (
        <ul className="saved-search-list" aria-label="Saved searches">
          {saved.map((search) => (
            <li key={search.id}>
              <button type="button" className="saved-search-chip" onClick={() => void open(search)}
                title={search.new_count ? `${search.new_count} new since you last opened it` : "Open this search"}>
                {search.name}
                {search.new_count > 0 && <span className="saved-search-new">{search.new_count} new</span>}
              </button>
            </li>
          ))}
          <li><button type="button" className="link" aria-expanded={managing} onClick={() => setManaging((v) => !v)}>
            {managing ? "Done" : "Manage"}
          </button></li>
        </ul>
      )}
      {canSave && !naming && (
        <button type="button" className="link saved-search-save" onClick={() => { setNaming(true); setMessage(null); }}>
          Save this search
        </button>
      )}
      {naming && (
        <form className="saved-search-form" aria-label="Save this search" onSubmit={(event) => {
          event.preventDefault();
          candidatesApi.saveSearch({ name: name.trim(), filters: current, alert })
            .then((made) => {
              setSaved((rows) => [...rows, made].sort((a, b) => a.name.localeCompare(b.name)));
              setNaming(false);
              setName("");
              setAlert(false);
              setMessage({ text: `Saved “${made.name}”.${made.alert ? " You'll get an email when new people match, at most once a day." : ""}`, error: false });
            })
            .catch((caught) => setMessage({ text: errorMessage(caught, "Could not save it."), error: true }));
        }}>
          <label htmlFor="saved-search-name">Name</label>
          <input id="saved-search-name" required maxLength={120} autoFocus value={name} placeholder="Python engineers in London"
            onChange={(event) => setName(event.target.value)} />
          <label className="check inline">
            <input type="checkbox" checked={alert} onChange={(event) => setAlert(event.target.checked)} />
            <span>Email me when new people match</span>
          </label>
          <button type="submit" disabled={!name.trim()}>Save</button>
          <button type="button" className="link" onClick={() => setNaming(false)}>Cancel</button>
        </form>
      )}
      {managing && saved.length > 0 && (
        <ul className="saved-search-manage" aria-label="Manage saved searches">
          {saved.map((search) => (
            <li key={search.id}>
              <strong>{search.name}</strong>
              <button type="button" className="link" aria-pressed={pinned.some(view => view.href === `/candidates?saved=${encodeURIComponent(search.id)}&show=all`)}
                onClick={() => {
                  const href = `/candidates?saved=${encodeURIComponent(search.id)}&show=all`;
                  setPinned(pinned.some(view => view.href === href) ? pinned.filter(view => view.href !== href)
                    : [...pinned, { name: search.name, href, scope: "candidates" }].slice(0, 50));
                }}>{pinned.some(view => view.href === `/candidates?saved=${encodeURIComponent(search.id)}&show=all`) ? "Unpin" : "Pin to workspace"}</button>
              <label className="check inline">
                <input type="checkbox" checked={search.alert}
                  onChange={(event) => void change(search, { alert: event.target.checked },
                    event.target.checked ? `You'll get an email when new people match “${search.name}”.` : `No more emails about “${search.name}”.`)} />
                <span>Email me about new people</span>
              </label>
              {canSave && <button type="button" className="link"
                onClick={() => void change(search, { filters: current }, `“${search.name}” now uses the filters on screen.`)}>
                Use the filters on screen
              </button>}
              <ConfirmRemove what={search.name} onConfirm={() => {
                candidatesApi.deleteSearch(search.id)
                  .then(() => { setSaved((rows) => rows.filter((row) => row.id !== search.id)); setPinned(pinned.filter(view => view.href !== `/candidates?saved=${encodeURIComponent(search.id)}&show=all`)); })
                  .catch((caught) => setMessage({ text: errorMessage(caught, "Could not delete it."), error: true }));
              }} />
            </li>
          ))}
        </ul>
      )}
      {message && <p className={message.error ? "error" : "muted"} role={message.error ? "alert" : "status"}>{message.text}</p>}
    </div>
  );
}
