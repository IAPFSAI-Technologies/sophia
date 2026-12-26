import { label, length, moment, rupees, total, type CallRow } from "@/lib/api";
import { OwnerLink, result, Tags } from "./ui";

export function CallTable({ rows }: { rows: CallRow[] }) {
  return (
    <div className="sheet overflow-x-auto">
      <table className="table">
        <thead><tr><th>Owner</th><th>Ward</th><th className="num">Dues</th><th>Result</th><th>Details</th><th>Called</th><th className="num">Length</th></tr></thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.id}>
              <td><OwnerLink call={c} /><span className="block text-sm text-soft">{c.phone}</span></td>
              <td>{[...new Set(c.properties.map((p) => p.ward))].join(", ")}</td>
              <td className="num">{rupees(total(c))}</td>
              <td className={c.outcome ? "font-medium" : "text-soft"}>{result(c)}{c.corrected && <span className="block text-sm font-normal text-soft">Corrected by an officer</span>}</td>
              <td><Tags call={c} />{c.promised_date && <span className="block text-sm">Promised {new Date(`${c.promised_date}T12:00:00+05:30`).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</span>}</td>
              <td className="whitespace-nowrap">{moment(c.at)}<span className="block text-sm text-soft">{label(c.channel)}{c.campaign_id ? `, attempt ${c.attempt}` : ""}</span></td>
              <td className="num">{c.seconds ? length(c.seconds) : "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
