import { TradeSummary } from "../hooks/useLiveFeed";

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="flex flex-col items-center px-4 py-2">
      <span className="text-xs text-zinc-500 uppercase tracking-widest mb-0.5">{label}</span>
      <span className="text-base font-semibold font-mono text-zinc-100">{value}</span>
      {sub && <span className="text-xs text-zinc-500">{sub}</span>}
    </div>
  );
}

interface Props {
  summary: TradeSummary | null;
  isConnected: boolean;
}

export function SummaryBar({ summary, isConnected }: Props) {
  const pnl = summary?.total_net_pnl ?? 0;
  const pnlClass = pnl > 0 ? "text-green-400" : pnl < 0 ? "text-red-400" : "text-zinc-400";
  const pnlStr = `${pnl >= 0 ? "+" : ""}${pnl.toFixed(4)}`;

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-zinc-900 border border-zinc-800 px-2 py-1">
      {/* Connection status */}
      <div className="flex items-center gap-1.5 px-3">
        <span className={`w-2 h-2 rounded-full ${isConnected ? "bg-green-400 animate-pulse" : "bg-red-500"}`} />
        <span className="text-xs text-zinc-400">{isConnected ? "Live" : "Disconnected"}</span>
      </div>

      <div className="flex flex-wrap divide-x divide-zinc-800">
        <Stat label="Trades today" value={String(summary?.total_trades ?? 0)} />
        <Stat
          label="W / L"
          value={`${summary?.wins ?? 0} / ${summary?.losses ?? 0}`}
        />
        <Stat
          label="Win rate"
          value={summary ? `${summary.win_rate_pct.toFixed(0)}%` : "—"}
        />
        <div className="flex flex-col items-center px-4 py-2">
          <span className="text-xs text-zinc-500 uppercase tracking-widest mb-0.5">Net P&L</span>
          <span className={`text-base font-semibold font-mono ${pnlClass}`}>{pnlStr}</span>
          <span className="text-xs text-zinc-500">USD today</span>
        </div>
        <Stat
          label="Profit factor"
          value={summary?.profit_factor != null ? summary.profit_factor.toFixed(2) : "—"}
        />
      </div>
    </div>
  );
}
