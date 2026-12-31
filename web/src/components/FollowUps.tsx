import { useEffect, useState } from "react";
import { Link } from "react-router";
import { automation, type FollowUp } from "../api/automation";
import { dropRow, useOptimistic } from "../optimistic";
import { Icon } from "./ui";
import { errorMessage } from "../api/client";
import { formatDate } from "../dates";

/** Follow-ups assigned to the signed-in person. Loads on its own, so a failure here leaves the rest of the overview alone. */
export function FollowUps() {
  const [items, setItems] = useState<FollowUp[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  // Marking something done is a decision already taken, so the row leaves the
  // list on the click and comes back, where it was, if the server refuses.
  const { run, working, error: refused } = useOptimistic();
  useEffect(() => {
    let live = true;
    automation.followUps().then(rows => { if (live) { setItems(rows); setError(""); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load follow-ups.")); });
    return () => { live = false; };
  }, [version]);

  const complete = (item: FollowUp) => void run({
    key: item.id,
    apply: () => dropRow(setItems, row => row.id === item.id),
    send: () => automation.complete(item.id),
    fallback: "Could not complete the follow-up.",
  });

  // Nothing while it loads, and nothing when there is nothing: this panel
  // appears only when it has something for this person, so a skeleton here
  // would promise a section that may never arrive.
  if (!items?.length && !error) return null;
  const now = Date.now();
  return <section className="panel" aria-labelledby="follow-ups-heading">
    <header className="panel-head"><div><h2 id="follow-ups-heading">Your follow-ups <span className="count-pill">{items?.length ?? 0}</span></h2><p>Waiting on you, soonest due first.</p></div></header>
    {error && <p role="alert" className="error">{error} <button onClick={() => setVersion(v => v + 1)}>Retry</button></p>}
    {refused && <p role="alert" className="error">{refused}</p>}
    <div className="table-scroll"><table>
      <thead><tr><th>Follow-up</th><th>Candidate</th><th>Due</th><th><span className="sr-only">Done</span></th></tr></thead>
      <tbody>{items?.map(item => <tr key={item.id}>
        <td>{item.title}<small>{item.rule_name}</small></td>
        <td><Link to={`/candidates/${item.candidate_id}`}>{item.candidate_name ?? "Unnamed candidate"}</Link><small>{item.job_title}</small></td>
        <td className={new Date(item.due_at).getTime() < now - 86_400_000 ? "error" : undefined}>{formatDate(item.due_at)}</td>
        <td><button className="secondary" disabled={working(item.id)} onClick={() => complete(item)}><Icon name="check" size={16} />Done<span className="sr-only">: {item.title}</span></button></td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}
