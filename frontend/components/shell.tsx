"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, label, type Me } from "@/lib/api";
import { Problem } from "./ui";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext)!;
export const canEdit = (me: Me) => me.role !== "auditor";
export const canManage = (me: Me) => me.role === "supervisor" || me.role === "administrator";

const PAGES: [string, string, Me["role"][]?][] = [
  ["/", "Worklist"], ["/calls", "Calls"], ["/dashboard", "Dashboard"], ["/campaigns", "Campaigns"], ["/reports", "Reports"], ["/try", "Test call", ["officer", "supervisor", "administrator"]],
  ["/settings", "Settings", ["administrator", "auditor"]], ["/audit", "Audit log", ["administrator", "auditor"]],
];

export function Shell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const path = usePathname();
  useEffect(() => {
    api<Me>("/me").then(setMe, () => setMe(null));
    const out = () => setMe(null);
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  if (me === undefined) return <p role="status" className="p-10 text-center text-soft">Opening…</p>;
  if (me === null) return <SignIn onDone={setMe} />;
  return (
    <MeContext value={me}>
      <div className="min-h-dvh lg:grid lg:grid-cols-[14rem_1fr]">
        <aside className="border-b border-line bg-sheet lg:sticky lg:top-0 lg:flex lg:h-dvh lg:flex-col lg:border-r lg:border-b-0">
          <div className="px-5 pt-4 pb-2 lg:pt-6 lg:pb-5">
            <p className="font-semibold">Property tax calls</p>
            <p className="text-sm text-soft">{me.corporation}</p>
          </div>
          <nav aria-label="Main" className="flex gap-1 overflow-x-auto px-3 pb-3 lg:flex-col">
            {PAGES.filter(([, , roles]) => !roles || roles.includes(me.role)).map(([href, name]) => {
              const here = href === "/" ? path === "/" : path === href || (href === "/calls" && path === "/call");
              return <Link key={href} href={href} aria-current={here ? "page" : undefined} className={`rounded-md px-3 py-2 whitespace-nowrap ${here ? "bg-leaf-wash font-medium text-leaf" : "hover:bg-paper"}`}>{name}</Link>;
            })}
          </nav>
          <div className="flex items-center justify-between gap-2 border-t border-line px-5 py-3 text-sm lg:mt-auto">
            <span>{me.name}{me.name !== label(me.role) && <span className="block text-soft">{label(me.role)}</span>}</span>
            <button className="btn btn-quiet" onClick={() => api("/logout", { method: "POST" }).finally(() => setMe(null))}>Sign out</button>
          </div>
        </aside>
        <main className="min-w-0 px-4 py-6 sm:px-8">
          {me.demo && <p className="mb-5 rounded-md bg-note-wash px-4 py-2 text-note">Demo. Owners, properties and amounts here are made up.</p>}
          {children}
        </main>
      </div>
    </MeContext>
  );
}

function SignIn({ onDone }: { onDone: (me: Me) => void }) {
  const [setupRequired, setSetupRequired] = useState<boolean>();
  const [setupAvailable, setSetupAvailable] = useState<boolean>();
  const [setupError, setSetupError] = useState<string>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ setup_required: boolean; setup_available: boolean }>("/setup/status").then((v) => { setSetupRequired(v.setup_required); setSetupAvailable(v.setup_available); }, (e: Error) => setSetupError(e.message));
  }, []);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const values = Object.fromEntries(new FormData(e.currentTarget));
      const me = setupRequired
        ? await api<Me>("/setup/admin", { body: values })
        : await api<Me>("/login", { body: values });
      onDone(me);
    } catch (x) {
      setError((x as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (setupRequired === undefined || setupAvailable === undefined) return <main className="grid min-h-dvh place-items-center p-4"><div className="sheet w-full max-w-sm p-7"><p className="text-soft">{setupError ?? "Checking administrator setup…"}</p></div></main>;

  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <form onSubmit={submit} className="sheet w-full max-w-sm p-7">
        <h1 className="mb-1">{setupRequired ? "Create administrator" : "Property tax calls"}</h1>
        <p className="mb-6 text-soft">{setupRequired ? "First-time setup. Create the administrator account for this database." : "Sign in with your office account."}</p>
        <Problem text={error} />
        {setupRequired && !setupAvailable ? (
          <p className="mb-4 text-sm text-soft">Administrator setup is locked until the operator configures the temporary INITIAL_ADMIN_SETUP_TOKEN secret in the hosting dashboard. Generate it with a cryptographically secure random generator. Do not put it in source control or application logs.</p>
        ) : setupRequired ? <>
          <label className="field mb-4"><span>One-time setup token</span><input className="input" name="setup_token" autoComplete="off" required /></label>
          <label className="field mb-4"><span>Administrator name</span><input className="input" name="name" autoComplete="name" required minLength={2} maxLength={120} /></label>
          <label className="field mb-4"><span>Username</span><input className="input" name="username" autoComplete="username" autoCapitalize="none" required minLength={3} maxLength={60} pattern="[a-zA-Z0-9_.\\x2d]+" /></label>
          <label className="field mb-6"><span>Create password</span><input className="input" name="password" type="password" autoComplete="new-password" required minLength={12} maxLength={200} /></label>
          <p className="mb-4 text-sm text-soft">Enter the temporary setup authorization token supplied by the system operator. It is never written to application logs. Your password is stored as a secure Argon2 hash in the database.</p>
        </> : <>
          <label className="field mb-4"><span>Username</span><input className="input" name="username" autoComplete="username" autoCapitalize="none" required autoFocus /></label>
          <label className="field mb-6"><span>Password</span><input className="input" name="password" type="password" autoComplete="current-password" required /></label>
        </>}
        <button className="btn btn-main w-full" disabled={busy || (setupRequired && !setupAvailable)}>{busy ? "Please wait…" : setupRequired ? "Create administrator" : "Sign in"}</button>
      </form>
    </main>
  );
}
