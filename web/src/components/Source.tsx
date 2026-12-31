/**
 * The provenance marker.
 *
 * This small component is the whole point of the provenance columns. A value a
 * machine guessed must not look like a value a person confirmed, because a
 * recruiter skimming a profile will otherwise treat both as fact, and the
 * research is explicit that unexplained machine output is what people distrust
 * about the incumbents.
 *
 * So an unreviewed guess is marked, and everything else is quiet.
 */

interface Props {
  source: string;
  confirmedAt: string | null | undefined;
}

export function Source({ source, confirmedAt }: Props) {
  const unreviewed = source === "parsed" && !confirmedAt;

  if (unreviewed) {
    return (
      <span className="source unreviewed" title="Extracted from the resume; nobody has checked it">
        from resume, unchecked
      </span>
    );
  }

  if (source === "parsed") {
    return (
      <span className="source confirmed" title="Extracted from the resume and confirmed">
        confirmed
      </span>
    );
  }

  const who = source === "candidate" ? "candidate" : source === "recruiter" ? "edited" : source;
  return (
    <span className="source person" title={`Entered by ${source}`}>
      {who}
    </span>
  );
}
