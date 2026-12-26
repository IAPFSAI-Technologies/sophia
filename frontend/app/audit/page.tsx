"use client";
import { useState } from "react";
import { Page, Problem, Waiting } from "@/components/ui";
import { count, label, moment, query, useLoad } from "@/lib/api";

type Log = { total: number; intact: boolean; actions: string[]; rows: { id: number; at: string; who: string; action: string; subject: string; detail: Record<string, unknown> }[] };

export default function AuditLog() {
  const [page, setPage] = useState(1);
  const [action, setAction] = useState("");
  const { data, error } = useLoad<Log>(`/audit${query({ page, action })}`);
  return (
    <Page title="Audit log" actions={<label className="field"><span>Action</span><select className="input min-w-52" value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }}><option value="">Everything</option>{data?.actions.map((a) => <option key={a} value={a}>{label(a)}</option>)}</select></label>}>
      <Problem text={error} />
      {!data ? !error && <Waiting what="the log" /> : <>
        <p className={`mb-4 rounded-md px-4 py-3 ${data.intact ? "bg-leaf-wash" : "bg-alert-wash text-alert"}`}>{data.intact ? "Checked: no entry has been changed or removed." : "Warning: an entry in this log has been changed or removed."}</p>
        <div className="sheet overflow-x-auto"><table className="table"><thead><tr><th>When</th><th>Who</th><th>Action</th><th>On</th><th>Details</th></tr></thead>
          <tbody>{data.rows.map((r) => <tr key={r.id}><td className="whitespace-nowrap">{moment(r.at)}</td><td>{r.who}</td><td>{label(r.action)}</td><td className="break-all">{r.subject || "–"}</td><td>{Object.entries(r.detail).filter(([, v]) => v !== null).map(([k, v]) => `${k.replaceAll("_", " ")}: ${Array.isArray(v) ? v.join(", ") : v}`).join("; ")}</td></tr>)}</tbody></table></div>
        <div className="mt-3 flex items-center justify-between text-soft"><span>{count(data.total)} entries</span>{data.total > 100 && <span className="flex items-center gap-2"><button className="btn" disabled={page === 1} onClick={() => setPage(page - 1)}>Newer</button>Page {page}<button className="btn" disabled={page * 100 >= data.total} onClick={() => setPage(page + 1)}>Older</button></span>}</div>
      </>}
    </Page>
  );
}
