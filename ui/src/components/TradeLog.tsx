import { useEffect, useRef, useState } from "react";
import { TradeRow } from "../hooks/useLiveFeed";

function fmt(v: number | null, dp = 2) {
  return v == null ? "—" : v.toFixed(dp);
}

function DirectionBadge({ d }: { d: string }) {
  const cls =
    d === "BUY"
      ? "bg-green-900 text-green-300"
      : "bg-red-900 text-red-300";
  return <span className={`text-xs font-bold px-1.5 py-0.5 rounded ${cls}`}>{d}</span>;
}

const REASON_STYLES: Record<string, string> = {
  SL:      "text-red-400",
  TRAIL:   "text-green-400",
  TIMEOUT: "text-zinc-400",
  FLATTEN: "text-yellow-400",
};

function ReasonCell({ r }: { r: string | null }) {
  const cls = REASON_STYLES[r ?? ""] ?? "text-zinc-400";
  return <span className={`text-xs font-mono ${cls}`}>{r ?? "—"}</span>;
}

function PnlCell({ v }: { v: number | null }) {
  if (v == null) return <span className="text-zinc-500">—</span>;
  const cls = v >= 0 ? "text-green-400" : "text-red-400";
  return <span className={`font-mono ${cls}`}>{v >= 0 ? "+" : ""}{v.toFixed(4)}</span>;
}

export function TradeLog({ trades }: { trades: TradeRow[] }) {
  const [highlight, setHighlight] = useState<number | null>(null);
  const prevIds = useRef<Set<number>>(new Set());

  useEffect(() => {
    const newIds = trades
      .filter((t) => t.id != null && !prevIds.current.has(t.id))
      .map((t) => t.id);

    if (newIds.length > 0) {
      setHighlight(newIds[0]);
      const timer = setTimeout(() => setHighlight(null), 3000);
      newIds.forEach((id) => prevIds.current.add(id));
      return () => clearTimeout(timer);
    }

    trades.forEach((t) => t.id != null && prevIds.current.add(t.id));
  }, [trades]);

  if (trades.length === 0) {
    return (
      <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4">
        <h2 className="text-sm font-semibold text-zinc-400 uppercase tracking-widest mb-3">Trade Log</h2>
        <p className="text-sm text-zinc-600 text-center py-4">No trades today</p>
      </div>
    );
  }

  return (
    <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4">
      <h2 className="text-sm font-semibold text-zinc-400 uppercase tracking-widest mb-3">Trade Log</h2>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-xs text-zinc-500 border-b border-zinc-800">
              <th className="text-left pb-2 pr-3">Time</th>
              <th className="text-left pb-2 pr-3">Dir</th>
              <th className="text-right pb-2 pr-3">Entry</th>
              <th className="text-right pb-2 pr-3">Exit</th>
              <th className="text-left pb-2 pr-3">Reason</th>
              <th className="text-right pb-2 pr-3">Gross</th>
              <th className="text-right pb-2 pr-3">Fee</th>
              <th className="text-right pb-2">Net</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-800">
            {trades.map((t) => (
              <tr
                key={t.id}
                className={`transition-colors duration-700 ${
                  highlight === t.id ? "bg-zinc-700" : ""
                }`}
              >
                <td className="py-1.5 pr-3 font-mono text-xs text-zinc-400 whitespace-nowrap">
                  {t.closed_at ? new Date(t.closed_at).toLocaleTimeString() : "open"}
                </td>
                <td className="py-1.5 pr-3">
                  <DirectionBadge d={t.direction} />
                </td>
                <td className="py-1.5 pr-3 text-right font-mono text-zinc-300">{fmt(t.entry)}</td>
                <td className="py-1.5 pr-3 text-right font-mono text-zinc-300">{fmt(t.exit_price)}</td>
                <td className="py-1.5 pr-3"><ReasonCell r={t.reason} /></td>
                <td className="py-1.5 pr-3 text-right"><PnlCell v={t.gross_pnl} /></td>
                <td className="py-1.5 pr-3 text-right font-mono text-zinc-500 text-xs">
                  {t.fee != null ? t.fee.toFixed(4) : "—"}
                </td>
                <td className="py-1.5 text-right"><PnlCell v={t.net_pnl} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
