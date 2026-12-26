"use client";
import { useState, type FormEvent } from "react";
import { useMe } from "@/components/shell";
import { Act, Page, Problem, Waiting } from "@/components/ui";
import { api, count, label, useLoad } from "@/lib/api";

type Settings = {
  values: Record<string, number | string | boolean | string[]>; wards: { name: string; control: boolean }[]; do_not_call: number;
  users: { id: number; username: string; name: string; role: string; wards: string[]; active: boolean }[];
};
const NUMBERS: [string, string][] = [["max_attempts", "Attempts for each owner"], ["retry_gap_days", "Days between attempts"], ["calls_at_once", "Calls at the same time"], ["reminder_days_before", "Remind this many days before the promised date"], ["reminder_days_after", "Follow up this many days after"], ["retention_days", "Delete calls and recordings after (days)"], ["rate_phone_per_min", "Phone line cost per minute (₹)"]];

export default function SettingsPage() {
  const me = useMe();
  const admin = me.role === "administrator";
  const [error, setError] = useState<string>();
  const [saved, setSaved] = useState("");
  const { data, error: failed, reload } = useLoad<Settings>("/settings");
  if (!data) return <Page title="Settings">{failed ? <Problem text={failed} /> : <Waiting what="settings" />}</Page>;
  const v = data.values;
  const send = async (work: Promise<unknown>, done: string) => { setError(undefined); setSaved(""); try { await work; setSaved(done); reload(); return true; } catch (e) { setError((e as Error).message); return false; } };
  function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const body: Record<string, unknown> = { window_start: f.get("window_start"), window_end: f.get("window_end"), call_on_sundays: f.has("call_on_sundays"), holidays: String(f.get("holidays")).split(/[\s,]+/).filter(Boolean) };
    for (const [k] of NUMBERS) body[k] = Number(f.get(k));
    send(api("/settings", { method: "PUT", body }), "Rules saved. New campaigns will use them.");
  }
  async function addUser(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    if (await send(api("/users", { body: { ...Object.fromEntries(f), wards: f.getAll("wards") } }), "User added.")) form.reset();
  }
  async function block(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    if (await send(api("/do-not-call", { body: { phone: new FormData(form).get("phone") } }), "Number added. It will not be called again.")) form.reset();
  }
  return (
    <Page title="Settings">
      <Problem text={error ?? failed} />
      {saved && <p role="status" className="mb-4 rounded-md bg-leaf-wash px-4 py-3">{saved}</p>}
      <div className="grid items-start gap-5 xl:grid-cols-2">
        <form className="sheet p-5" onSubmit={save}>
          <h2>Calling rules</h2>
          <p className="mb-4 text-soft">A campaign keeps the rules it was created with.</p>
          <fieldset disabled={!admin} className="grid gap-4 sm:grid-cols-2">
            <label className="field"><span>Start calling at</span><input className="input" type="time" name="window_start" defaultValue={String(v.window_start)} required /></label>
            <label className="field"><span>Stop calling at</span><input className="input" type="time" name="window_end" defaultValue={String(v.window_end)} required /></label>
            {NUMBERS.map(([k, name]) => <label key={k} className="field justify-between"><span>{name}</span><input className="input" type="number" min={0} step={k === "rate_phone_per_min" ? 0.01 : 1} name={k} defaultValue={Number(v[k])} required /></label>)}
            <label className="field sm:col-span-2"><span>Holidays, as 2027-01-26, separated by commas</span><textarea className="input" name="holidays" rows={2} defaultValue={(v.holidays as string[]).join(", ")} /></label>
            <label className="flex items-center gap-2"><input type="checkbox" name="call_on_sundays" defaultChecked={Boolean(v.call_on_sundays)} />Call on Sundays</label>
          </fieldset>
          {admin && <button className="btn btn-main mt-5">Save rules</button>}
        </form>
        <div className="space-y-5">
          <section className="sheet p-5">
            <h2>Wards</h2><p className="mb-3 text-soft">Keep one ward uncalled to see how much the calls really help.</p>
            <ul className="divide-y divide-line">{data.wards.map((w) => <li key={w.name} className="flex items-center justify-between gap-3 py-2"><span>{w.name}{w.control && <span className="text-soft"> (not called)</span>}</span>{admin && <Act className="btn btn-quiet" onError={setError} run={() => send(api(`/wards/${encodeURIComponent(w.name)}?control=${!w.control}`, { method: "PUT" }), "Ward updated.")}>{w.control ? "Allow calls" : "Do not call this ward"}</Act>}</li>)}</ul>
          </section>
          <section className="sheet p-5">
            <h2>Do not call list</h2><p className="mb-3 text-soft">{count(data.do_not_call)} {data.do_not_call === 1 ? "number" : "numbers"}. Owners who ask are added during the call.</p>
            {admin && <form className="flex gap-2" onSubmit={block}><input className="input" name="phone" inputMode="tel" aria-label="Mobile number" placeholder="Mobile number" required /><button className="btn">Add number</button></form>}
          </section>
        </div>
        <section className="sheet p-5 xl:col-span-2">
          <h2 className="mb-3">Users</h2>
          <div className="overflow-x-auto"><table className="table"><thead><tr><th>Name</th><th>Username</th><th>Role</th><th>Wards</th><th /></tr></thead>
            <tbody>{data.users.map((u) => <tr key={u.id}><td>{u.name}</td><td>{u.username}</td><td>{label(u.role)}</td><td>{u.role === "officer" ? u.wards.join(", ") : "All"}</td><td className="num">{admin && u.id !== me.id && <Act className="btn btn-quiet" onError={setError} run={() => send(api(`/users/${u.id}/active?active=${!u.active}`, { method: "POST" }), "User updated.")}>{u.active ? "Switch off" : "Switch on"}</Act>}{!u.active && !admin && "Off"}</td></tr>)}</tbody></table></div>
          {admin && <details className="mt-4"><summary className="text-leaf">Add a user</summary>
            <form className="mt-3 space-y-4" onSubmit={addUser}>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <label className="field"><span>Name</span><input className="input" name="name" required minLength={2} /></label>
                <label className="field"><span>Username</span><input className="input" name="username" required pattern="[a-z0-9._\-]{3,60}" autoCapitalize="none" autoComplete="off" /></label>
                <label className="field"><span>Role</span><select className="input" name="role"><option value="officer">Officer</option><option value="supervisor">Supervisor</option><option value="auditor">Auditor</option><option value="administrator">Administrator</option></select></label>
                <label className="field"><span>Password, 12 characters or more</span><input className="input" name="password" type="password" minLength={12} required autoComplete="new-password" /></label>
              </div>
              <fieldset><legend className="text-soft">Wards, for an officer</legend><div className="flex flex-wrap gap-x-5">{data.wards.map((w) => <label key={w.name} className="flex items-center gap-2 py-1"><input type="checkbox" name="wards" value={w.name} />{w.name}</label>)}</div></fieldset>
              <button className="btn">Add user</button>
            </form></details>}
        </section>
      </div>
    </Page>
  );
}
