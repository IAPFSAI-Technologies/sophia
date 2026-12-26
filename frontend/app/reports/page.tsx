"use client";
import { useState } from "react";
import { useMe } from "@/components/shell";
import { Page, WardPick } from "@/components/ui";
import { addDays, day, query } from "@/lib/api";

const monday = (d: string) => addDays(d, -((new Date(`${d}T00:00:00Z`).getUTCDay() + 6) % 7));

export default function Reports() {
  const me = useMe();
  const [ward, setWard] = useState("");
  const [week, setWeek] = useState(monday(me.today));
  const [start, setStart] = useState(addDays(me.today, -29));
  const [end, setEnd] = useState(me.today);
  return (
    <Page title="Reports" actions={<WardPick wards={me.wards} value={ward} onChange={setWard} />}>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <section className="sheet p-5">
          <h2>Weekly report</h2>
          <p className="mt-1 mb-4 text-soft">Totals, outcomes, cost per contact, ward comparison and records to correct.</p>
          <label className="field mb-4 max-w-56"><span>Week containing</span><input className="input" type="date" value={week} max={me.today} onChange={(e) => e.target.value && setWeek(monday(e.target.value))} /></label>
          <p className="mb-4">{day(week)} to {day(addDays(week, 6))}</p>
          <div className="flex flex-wrap gap-2"><a className="btn btn-main" href={`/api/reports/weekly.pdf${query({ start: week, ward })}`}>Download PDF</a><a className="btn" href={`/api/reports/weekly.xlsx${query({ start: week, ward })}`}>Download Excel</a></div>
        </section>
        <section className="sheet p-5">
          <h2>Call outcomes for the tax system</h2>
          <p className="mt-1 mb-4 text-soft">One CSV row for each property on each call, with links to the recording and transcript.</p>
          <div className="mb-4 flex flex-wrap gap-3"><label className="field"><span>From</span><input className="input" type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} /></label><label className="field"><span>To</span><input className="input" type="date" value={end} min={start} onChange={(e) => setEnd(e.target.value)} /></label></div>
          <a className="btn btn-main" href={`/api/export/outcomes.csv${query({ start, end, ward })}`}>Download CSV</a>
        </section>
      </div>
    </Page>
  );
}
