import { useEffect, useState } from "react";
import { LiveState } from "../hooks/useLiveFeed";

const STATUS_STYLES: Record<string, string> = {
  STOPPED: "bg-red-900 text-red-300",
  WAITING: "bg-zinc-700 text-zinc-300",
  PENDING: "bg-yellow-900 text-yellow-300",
  ACTIVE:  "bg-green-900 text-green-300",
};

function fmt(v: number | null, dp = 2) {
  return v == null ? "—" : v.toFixed(dp);
}

function PnlValue({ v }: { v: number | null }) {
  if (v == null) return <span className="text-zinc-400">—</span>;
  const cls = v >= 0 ? "text-green-400" : "text-red-400";
  return <span className={cls}>{v >= 0 ? "+" : ""}{v.toFixed(4)}</span>;
}

function useBarCountdown(): number {
  const [secsLeft, setSecsLeft] = useState(0);
  useEffect(() => {
    function update() {
      const now = Math.floor(Date.now() / 1000);
      setSecsLeft(300 - (now % 300));
    }
    update();
    const id = setInterval(update, 1000);
    return () => clearInterval(id);
  }, []);
  return secsLeft;
}

export function LivePanel({ state, cooldownEnabled = true }: { state: LiveState | null; cooldownEnabled?: boolean }) {
  const status = state?.status ?? "STOPPED";
  const badge = STATUS_STYLES[status] ?? "bg-zinc-700 text-zinc-300";
  const spread =
    state?.bid != null && state?.ask != null
      ? ((state.ask - state.bid) * 10).toFixed(1) + " pip"
      : "—";
  const secsLeft = useBarCountdown();
  const mm = String(Math.floor(secsLeft / 60)).padStart(2, "0");
  const ss = String(secsLeft % 60).padStart(2, "0");

  const bsc    = state?.bars_since_close ?? 0;
  const streak = state?.loss_streak ?? 0;
  const cdNeeded = streak >= 3 ? 30 : streak > 0 ? 15 : 5;
  const cdReady  = !cooldownEnabled || status === "ACTIVE" || bsc >= cdNeeded;
  const cdLabel  = !cooldownEnabled
    ? "Ready (cooldown off)"
    : cdReady
    ? "Ready"
    : `Cooldown ${bsc}/${cdNeeded} bars`;

  return (
    <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4 space-y-4">
      <div className="flex items-center justify-between">
        <span className="text-sm font-semibold text-zinc-400 uppercase tracking-widest">Live</span>
        <span className={`text-xs font-bold px-2 py-0.5 rounded-full ${badge}`}>{status}</span>
      </div>

      {/* Timing strip */}
      <div className="flex items-center justify-between rounded-md bg-zinc-800/60 px-3 py-1.5 text-xs">
        <div className="flex items-center gap-1.5 text-zinc-400">
          <span className="font-mono text-zinc-300">{mm}:{ss}</span>
          <span>next bar</span>
        </div>
        <div className={cdReady ? "text-green-400 font-semibold" : "text-yellow-400"}>
          {cdLabel}
          {cooldownEnabled && !cdReady && streak > 0 && (
            <span className="ml-1 text-zinc-500">(streak {streak})</span>
          )}
        </div>
      </div>

      {/* Bid / Ask */}
      <div className="grid grid-cols-3 gap-2 text-center">
        <div>
          <div className="text-xs text-zinc-500 mb-0.5">BID</div>
          <div className="text-xl font-mono font-semibold text-red-400">{fmt(state?.bid ?? null, 2)}</div>
        </div>
        <div>
          <div className="text-xs text-zinc-500 mb-0.5">SPREAD</div>
          <div className="text-sm font-mono text-zinc-400">{spread}</div>
        </div>
        <div>
          <div className="text-xs text-zinc-500 mb-0.5">ASK</div>
          <div className="text-xl font-mono font-semibold text-green-400">{fmt(state?.ask ?? null, 2)}</div>
        </div>
      </div>

      {/* Pending stops */}
      {(status === "PENDING" || status === "WAITING") && (
        <div className="grid grid-cols-2 gap-2 text-sm">
          <div className="bg-zinc-800 rounded-lg p-2">
            <div className="text-xs text-zinc-500 mb-0.5">Buy Stop</div>
            <div className="font-mono text-green-300">{fmt(state?.buy_stop ?? null, 2)}</div>
          </div>
          <div className="bg-zinc-800 rounded-lg p-2">
            <div className="text-xs text-zinc-500 mb-0.5">Sell Stop</div>
            <div className="font-mono text-red-300">{fmt(state?.sell_stop ?? null, 2)}</div>
          </div>
        </div>
      )}

      {/* Active trade details */}
      {status === "ACTIVE" && (
        <div className="space-y-1.5 text-sm">
          <div className="flex justify-between">
            <span className="text-zinc-500">Direction</span>
            <span className={state?.direction === "BUY" ? "text-green-400 font-semibold" : "text-red-400 font-semibold"}>
              {state?.direction ?? "—"}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-zinc-500">Entry</span>
            <span className="font-mono text-zinc-200">{fmt(state?.entry ?? null, 2)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-zinc-500">Stop Loss</span>
            <span className="font-mono text-red-300">{fmt(state?.current_sl ?? null, 2)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-zinc-500">Peak</span>
            <span className="font-mono text-zinc-200">{fmt(state?.peak ?? null, 2)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-zinc-500">Unrealised P&L</span>
            <PnlValue v={state?.unrealised_pnl ?? null} />
          </div>
          <div className="flex justify-between">
            <span className="text-zinc-500">Bars held</span>
            <span className="text-zinc-300">{state?.bars_held ?? 0}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-zinc-500">Trailing SL</span>
            <span className={state?.trailing ? "text-green-400" : "text-zinc-500"}>
              {state?.trailing ? "Active" : "Inactive"}
            </span>
          </div>
        </div>
      )}

      <div className="text-right text-xs text-zinc-600">
        {state?.updated_at ? new Date(state.updated_at).toLocaleTimeString() : "no data"}
      </div>
    </div>
  );
}
