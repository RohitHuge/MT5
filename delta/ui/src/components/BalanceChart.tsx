import {
  CategoryScale,
  Chart as ChartJS,
  Filler,
  LinearScale,
  LineElement,
  PointElement,
  Tooltip,
} from "chart.js";
import { Line } from "react-chartjs-2";
import { BalancePoint } from "../hooks/useLiveFeed";

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Filler, Tooltip);

interface Props {
  history: BalancePoint[];
  onReset: () => void;
  resetting: boolean;
}

export function BalanceChart({ history, onReset, resetting }: Props) {
  const hasData = history.length > 0;
  const latest = hasData ? history[history.length - 1] : null;

  const data = {
    labels: history.map((p) => new Date(p.ts).toLocaleTimeString()),
    datasets: [
      {
        label: "Balance",
        data: history.map((p) => p.balance),
        borderColor: "rgb(96,165,250)",
        backgroundColor: "rgba(96,165,250,0.08)",
        borderWidth: 1.5,
        pointRadius: history.length > 30 ? 0 : 2,
        fill: true,
        tension: 0.3,
      },
      ...(history.some((p) => p.equity != null)
        ? [
            {
              label: "Equity",
              data: history.map((p) => p.equity ?? p.balance),
              borderColor: "rgba(167,139,250,0.7)",
              backgroundColor: "transparent",
              borderWidth: 1,
              pointRadius: 0,
              fill: false,
              tension: 0.3,
            },
          ]
        : []),
    ],
  };

  const options = {
    responsive: true,
    maintainAspectRatio: false,
    plugins: {
      legend: { display: false },
      tooltip: {
        callbacks: {
          label: (ctx: { dataset: { label: string }; parsed: { y: number } }) =>
            `${ctx.dataset.label}: $${ctx.parsed.y.toFixed(4)}`,
        },
      },
    },
    scales: {
      x: {
        ticks: { color: "#52525b", maxTicksLimit: 8, font: { size: 10 } },
        grid: { color: "#27272a" },
      },
      y: {
        ticks: { color: "#52525b", font: { size: 10 } },
        grid: { color: "#27272a" },
      },
    },
  };

  return (
    <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold text-zinc-400 uppercase tracking-widest">
            Account Balance
          </h2>
          {latest && (
            <span className="text-sm font-mono text-blue-400">
              ${latest.balance.toFixed(4)}
            </span>
          )}
          {latest?.equity != null && (
            <span className="text-xs font-mono text-purple-400">
              equity ${latest.equity.toFixed(4)}
            </span>
          )}
        </div>

        {/* Reset history button */}
        <ResetButton onReset={onReset} resetting={resetting} />
      </div>

      {hasData ? (
        <div style={{ height: 180 }}>
          <Line data={data} options={options} />
        </div>
      ) : (
        <p className="text-sm text-zinc-600 text-center py-8">
          Balance snapshots appear after each M1 bar close (live mode only)
        </p>
      )}
    </div>
  );
}


function ResetButton({ onReset, resetting }: { onReset: () => void; resetting: boolean }) {
  const [confirming, setConfirming] = useState(false);

  if (confirming) {
    return (
      <div className="flex items-center gap-2">
        <span className="text-xs text-red-400">Erase all history?</span>
        <button
          onClick={() => { setConfirming(false); onReset(); }}
          className="text-xs px-2 py-0.5 rounded bg-red-900 text-red-200 hover:bg-red-800"
        >
          Yes, reset
        </button>
        <button
          onClick={() => setConfirming(false)}
          className="text-xs px-2 py-0.5 rounded bg-zinc-700 text-zinc-300 hover:bg-zinc-600"
        >
          Cancel
        </button>
      </div>
    );
  }

  return (
    <button
      onClick={() => setConfirming(true)}
      disabled={resetting}
      className="text-xs px-2 py-1 rounded border border-zinc-700 text-zinc-500
                 hover:border-red-700 hover:text-red-400 transition-colors disabled:opacity-30"
    >
      {resetting ? "Resetting…" : "Reset P&L History"}
    </button>
  );
}

import { useState } from "react";
