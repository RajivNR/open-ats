/**
 * Who is signed in.
 *
 * There is no token to hold: the session is an httpOnly cookie the browser
 * sends on its own, which is the point of that design. So this asks the server
 * once on load and keeps the answer.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { api, ApiError, errorMessage, type Identity } from "./api/client";

interface AuthState {
  identity: Identity | null;
  loading: boolean;
  error: string | null;
  signIn: (email: string, password: string, orgSlug?: string) => Promise<void>;
  /** After signIn is refused with `two_factor_required`. */
  completeTwoFactor: (code: string) => Promise<void>;
  /** After signIn is refused with `two_factor_setup_required`: returns the
   *  recovery codes, which are shown once. The session cookie is set, but the
   *  identity is deliberately not, so the codes can be read before the
   *  workspace replaces the sign-in page. `refresh` finishes the sign-in. */
  enrolTwoFactor: (code: string) => Promise<string[]>;
  signOut: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

const CANDIDATE_PAGES = /^\/(careers|schedule|reference|survey|outreach\/stop|offer\/sign|portal)(\/|$)/;
// Whether this page load has asked for the session yet: a candidate page skips
// it, so the workspace asks when someone moves on from one without reloading.
let sessionAsked = false;
export function sessionChecked(): boolean {
  return sessionAsked;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // A late session check must not replace a newer sign-in or restore a session
  // after sign-out. StrictMode also starts more than one initial check.
  const revision = useRef(0);
  // Settled before any child's effect runs (children's effects run first), so the
  // workspace asks only when this provider really did skip the check.
  useState(() => { if (!CANDIDATE_PAGES.test(window.location.pathname)) sessionAsked = true; });

  const refresh = useCallback(async () => {
    sessionAsked = true;
    const current = ++revision.current;
    setLoading(true);
    setError(null);
    try {
      const next = await api.me();
      if (current === revision.current) setIdentity(next);
    } catch (caught) {
      if (current !== revision.current) return;
      // A 401 here is the ordinary "not signed in" case, not a failure.
      if (caught instanceof ApiError && caught.status === 401) {
        setIdentity(null);
      } else {
        setError(errorMessage(caught, "Could not check your session. Try again."));
        throw caught;
      }
    } finally {
      if (current === revision.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Pages for candidates, referees and people contacted never have a staff
    // session to find; asking would only be a refused request on every visit.
    if (CANDIDATE_PAGES.test(window.location.pathname)) {
      setLoading(false);
      return;
    }
    // The failure is rendered by the workspace with a retry. Other callers
    // still receive the rejection so their own action can report failure.
    void refresh().catch(() => {});
    return () => { ++revision.current; };
  }, [refresh]);

  const value = useMemo<AuthState>(
    () => ({
      identity,
      loading,
      error,
      refresh,
      signIn: async (email, password, orgSlug) => {
        const next = await api.login(email, password, orgSlug);
        ++revision.current;
        setError(null);
        setLoading(false);
        setIdentity(next);
      },
      completeTwoFactor: async (code) => {
        const next = await api.completeTwoFactorLogin(code);
        ++revision.current;
        setError(null);
        setLoading(false);
        setIdentity(next);
      },
      enrolTwoFactor: async (code) => (await api.enrolTwoFactor(code)).recovery_codes,
      signOut: async () => {
        await api.logout();
        ++revision.current;
        setError(null);
        setLoading(false);
        setIdentity(null);
      },
    }),
    [identity, loading, error, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

/** Who is signed in, or null; for small pieces that may also render outside the provider. */
export function useIdentity(): Identity | null {
  return useContext(AuthContext)?.identity ?? null;
}
