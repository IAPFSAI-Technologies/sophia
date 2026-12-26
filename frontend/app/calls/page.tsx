"use client";
import { useState } from "react";
import { CallTable } from "@/components/calltable";
import { useMe } from "@/components/shell";
import { Empty, Page, Problem, Waiting, WardPick } from "@/components/ui";
import { count, label, OUTCOMES, query, useLoad, type CallRow } from "@/lib/api";

export default function Calls() {
  const me = useMe();
  const [ward, setWard] = useState("");
  const [outcome, setOutcome] = useState("");
  const [page, setPage] = useState(1);
  const list = useLoad<{ total: number; rows: CallRow[] }>(`/calls${query({ ward, outcome, page })}`, 15000);
  return (
    <Page title="Calls" actions={<>
      <WardPick wards={me.wards} value={ward} onChange={(w) => { setWard(w); setPage(1); }} />
      <label className="field"><span>Result</span>
        <select className="input min-w-44" value={outcome} onChange={(e) => { setOutcome(e.target.value); setPage(1); }}>
          <option value="">All results</option>
          {[...OUTCOMES, "no_answer", "busy", "switched_off", "invalid_number", "dropped", "failed"].map((o) => <option key={o} value={o}>{label(o)}</option>)}
        </select>
      </label>
    </>}>
      <Problem text={list.error} />
      {!list.data ? !list.error && <Waiting what="calls" /> : !list.data.rows.length ? <Empty>No calls match.</Empty> : <>
        <CallTable rows={list.data.rows} />
        <div className="mt-3 flex items-center justify-between text-soft">
          <span>{count(list.data.total)} calls</span>
          {list.data.total > 50 && <span className="flex items-center gap-2"><button className="btn" disabled={page === 1} onClick={() => setPage(page - 1)}>Newer</button>Page {page}<button className="btn" disabled={page * 50 >= list.data.total} onClick={() => setPage(page + 1)}>Older</button></span>}
        </div>
      </>}
    </Page>
  );
}
