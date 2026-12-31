import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./ui";

/** The kinds a browser shows by itself; the server sends anything else as a download. */
export const VIEWABLE = new Set(["application/pdf", "image/png", "image/jpeg"]);

/** A CV or other document read in place, over the profile, with a way to save it. */
export function DocumentViewer({ url, filename, mimeType, onClose }: {
  url: string; filename: string; mimeType: string; onClose: () => void;
}) {
  const close = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    close.current?.focus();
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const shown = `${url}?inline=true`;

  // On the body, so no card on the profile can sit above it or offset it.
  return createPortal(<div className="overlay document-viewer" role="dialog" aria-modal="true" aria-label={`Viewing ${filename}`}
    onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="document-viewer-frame">
      <div className="document-viewer-head">
        <strong title={filename}>{filename}</strong>
        <span className="document-viewer-actions">
          <a className="button secondary" href={url}><Icon name="download" size={16} />Download</a>
          <button ref={close} type="button" className="icon-button" aria-label="Close" onClick={onClose}><Icon name="close" size={16} /></button>
        </span>
      </div>
      {mimeType === "application/pdf"
        ? <iframe className="document-viewer-body" src={shown} title={filename} />
        : <div className="document-viewer-body image"><img src={shown} alt={filename} /></div>}
    </div>
  </div>, document.body);
}
