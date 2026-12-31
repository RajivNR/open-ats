import { useEffect, useState } from "react";
import { api } from "./api/client";
import { useAuth } from "./auth";

/** The signed-in organization's name, once known ("" until then). */
export function useOrganizationName(): string {
  const { identity } = useAuth();
  const [name, setName] = useState("");
  const orgId = identity?.org_id;
  useEffect(() => {
    if (!orgId) return;
    let live = true;
    api.organizations()
      .then((rows) => { if (live) setName(rows.find((row) => row.org_id === orgId)?.org_name ?? ""); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [orgId]);
  return name;
}
