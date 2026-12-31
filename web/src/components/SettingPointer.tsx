/**
 * Messages from the server say where to fix something, as in "set it under
 * Integrations → Email". For someone who can open that page the place becomes a
 * link to it; everyone else reads the same sentence as plain text.
 */
import { Fragment } from "react";
import { Link } from "react-router";
import { useIdentity } from "../auth";

const PLACES: { name: string; to: string }[] = [
  { name: "Integrations → Email", to: "/integrations/email" },
];

export function SettingPointer({ text }: { text: string }) {
  const identity = useIdentity();
  const canOpen = !!identity && ["owner", "admin"].includes(identity.role);
  const place = canOpen ? PLACES.find((item) => text.includes(item.name)) : undefined;
  if (!place) return <>{text}</>;
  return <>{text.split(place.name).map((part, index) => (
    <Fragment key={index}>{index > 0 && <Link to={place.to}>{place.name}</Link>}{part}</Fragment>
  ))}</>;
}
