/**
 * An image on the careers site, uploaded here rather than linked from
 * elsewhere, so candidates' browsers never ask a third party for it. The
 * server strips photo metadata such as location before anyone can see it.
 */

import { createContext, useContext, useState } from "react";
import { api, errorMessage } from "../api/client";

export const CareersUploadContext = createContext<((delta: number) => void) | null>(null);

export function careersImageUrl(id: string | null | undefined): string | null {
  return id ? `/api/careers/images/${id}` : null;
}

export function CareersImageField({ id, label, hint, value, onChange, shape = "wide" }: {
  id: string;
  label: string;
  hint?: string;
  value: string | null | undefined;
  onChange: (imageId: string | null) => void;
  /** How the thumbnail is framed: a banner, a logo or a portrait. */
  shape?: "wide" | "logo" | "round";
}) {
  const [busy, setBusy] = useState(false);
  const trackUpload = useContext(CareersUploadContext);
  const [error, setError] = useState("");

  async function upload(file: File) {
    trackUpload?.(1);
    setBusy(true);
    setError("");
    try {
      const image = await api.uploadCareersImage(file);
      onChange(image.id);
    } catch (caught) {
      setError(errorMessage(caught, "That image could not be uploaded."));
    } finally {
      trackUpload?.(-1);
      setBusy(false);
    }
  }

  const url = careersImageUrl(value);
  return (
    <div className="image-field">
      <label htmlFor={id}>{label}</label>
      <div className="image-field-row">
        {url
          ? <img className={`image-field-thumb ${shape}`} src={url} alt="" />
          : <span className={`image-field-thumb ${shape} empty`} aria-hidden="true">No image</span>}
        <div className="image-field-actions">
          <input id={id} type="file" accept="image/png,image/jpeg,image/webp" disabled={busy}
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void upload(file);
            }} />
          {busy && <span className="muted">Uploading…</span>}
          {url && !busy && <button type="button" className="link" onClick={() => onChange(null)}>Remove {label.toLowerCase().replace(/ \(optional\)$/, "")}</button>}
        </div>
      </div>
      {hint && <p className="hint">{hint}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}
