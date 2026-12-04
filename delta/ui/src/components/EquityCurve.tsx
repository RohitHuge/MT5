import {
  CategoryScale,
  Chart as ChartJS,
  Filler,
  LinearScale,
  LineElement,
  PointElement,
  Tooltip,
} from "chart.js";
import { useEffect, useState } from "react";
import { Line } from "react-chartjs-2";
import { TradeRow } from "../hooks/useLiveFeed";

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Filler, Tooltip);

interface Props {
  trades: TradeRow[];
}

export function EquityCurve({ trades }: Props) {
  const [points, setPoints] = useState<{ label: string; value: number }[]>([]);

  useEffect(() => {
    const closed = [...trades]
      .filter((t) => t.closed_at != null && t.net_pnl != null)
      .sort((a, b) => (a.closed_at! > b.closed_at! ? 1 : -1));

    let cum = 0;
    const pts = closed.map((t) => {
      cum += t.net_pnl!;
      return {
        label: new Date(t.closed_at!).toLocaleTimeString(),
        value: parseFloat(cum.toFixed(4)),
      };
    });

    setPoints(pts);
  }, [trades]);

  if (points.length === 0) {
    return (
      <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4">
        <h2 className="text-sm font-semibold text-zinc-400 uppercase tracking-widest mb-3">Equity Curve</h2>
        <p className="text-sm text-zinc-600 text-center py-8">Waiting for closed trades…</p>
      </div>
    );
  }

  const lastVal = points[points.length - 1]?.value ?? 0;
  const color = lastVal >= 0 ? "rgb(74,222,128)" : "rgb(248,113,113)";
  const fill = lastVal >= 0 ? "rgba(74,222,128,0.08)" : "rgba(248,113,113,0.08)";

  const data = {
    labels: points.map((p) => p.label),
    datasets: [
      {
        data: points.map((p) => p.value),
        borderColor: color,
        backgroundColor: fill,
        borderWidth: 1.5,
        pointRadius: points.length > 30 ? 0 : 2,
        fill: true,
        tension: 0.3,
      },
    ],
  };

  const options = {
    responsive: true,
    maintainAspectRatio: false,
    plugins: { legend: { display: false } },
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
      <h2 className="text-sm font-semibold text-zinc-400 uppercase tracking-widest mb-3">
        Equity Curve
        <span className={`ml-3 text-sm font-mono ${lastVal >= 0 ? "text-green-400" : "text-red-400"}`}>
          {lastVal >= 0 ? "+" : ""}{lastVal.toFixed(4)} USD
        </span>
      </h2>
      <div style={{ height: 200 }}>
        <Line data={data} options={options} />
      </div>
    </div>
  );
}
