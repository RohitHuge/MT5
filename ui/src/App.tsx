import { useEffect, useState } from "react";
import { BalanceChart } from "./components/BalanceChart";
import { ConfigPanel } from "./components/ConfigPanel";
import { EquityCurve } from "./components/EquityCurve";
import { LivePanel } from "./components/LivePanel";
import { ShadowPanel } from "./components/ShadowPanel";
import { SidebarControls } from "./components/SidebarControls";
import { SummaryBar } from "./components/SummaryBar";
import { TradeLog } from "./components/TradeLog";
import { useLiveFeed } from "./hooks/useLiveFeed";

export default function App() {
  const { state, trades, summary, balanceHistory, isConnected, dispatch } = useLiveFeed();
  const [resetting, setResetting] = useState(false);
  const [cooldownEnabled, setCooldownEnabled] = useState(true);

  useEffect(() => {
    fetch("/api/config")
      .then((r) => r.json())
      .then((d) => setCooldownEnabled(d.cooldown_enabled ?? true))
      .catch(() => {});
    const id = setInterval(() => {
      fetch("/api/config")
        .then((r) => r.json())
        .then((d) => setCooldownEnabled(d.cooldown_enabled ?? true))
        .catch(() => {});
    }, 15_000);
    return () => clearInterval(id);
  }, []);

  async function handleReset() {
    setResetting(true);
    try {
      await fetch("/api/reset", { method: "POST" });
      dispatch({ type: "reset" });
    } finally {
      setResetting(false);
    }
  }

  return (
    <div className="min-h-screen bg-zinc-950 p-4 space-y-4 max-w-5xl mx-auto">
      <header className="flex items-center justify-between py-2">
        <h1 className="text-lg font-bold text-zinc-100 tracking-tight">
          Delta OCO
          <span className="ml-2 text-xs font-normal text-zinc-500">BTCUSD perpetual</span>
        </h1>
        <span className="text-xs text-zinc-600">{new Date().toLocaleDateString()}</span>
      </header>

      <SummaryBar summary={summary} isConnected={isConnected} />

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="md:col-span-1 flex flex-col gap-4">
          <LivePanel state={state} cooldownEnabled={cooldownEnabled} />
          <SidebarControls status={state?.status ?? "STOPPED"} />
        </div>
        <div className="md:col-span-2">
          <ConfigPanel status={state?.status ?? "STOPPED"} />
        </div>
      </div>

      <BalanceChart
        history={balanceHistory}
        onReset={handleReset}
        resetting={resetting}
      />

      <ShadowPanel />

      <EquityCurve trades={trades} />

      <TradeLog trades={trades} />
    </div>
  );
}
