import { useEffect, useState } from "react";

const STRATEGIES = ["N03", "V12", "V22-shad", "N11", "N12"] as const;
type StrategyName = typeof STRATEGIES[number];

interface SidebarCfg {
  emergency_multiplier: number;
  initial_sl_pips: number;
  active_strategy: StrategyName;
  cooldown_enabled: boolean;
}

type Toast = "saved" | "error" | null;

interface Props {
  status: string;
}

export function SidebarControls({ status }: Props) {
  const [cfg, setCfg] = useState<SidebarCfg | null>(null);
  const [toast, setToast] = useState<Toast>(null);
  const isActive = status === "ACTIVE";

  useEffect(() => {
    fetch("/api/config")
      .then((r) => r.json())
      .then((d: SidebarCfg) => setCfg(d))
      .catch(() => {});
  }, []);

  async function patch(fields: Partial<SidebarCfg>) {
    try {
      const r = await fetch("/api/config", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(fields),
      });
      if (!r.ok) throw new Error("failed");
      setToast("saved");
    } catch {
      setToast("error");
    } finally {
      setTimeout(() => setToast(null), 2500);
    }
  }

  function setStrategy(s: StrategyName) {
    setCfg((prev) => prev ? { ...prev, active_strategy: s } : prev);
    patch({ active_strategy: s });
  }

  function toggleCooldown() {
    if (!cfg) return;
    const next = !cfg.cooldown_enabled;
    setCfg((prev) => prev ? { ...prev, cooldown_enabled: next } : prev);
    patch({ cooldown_enabled: next });
  }

  function setEmergency(val: number) {
    setCfg((prev) => prev ? { ...prev, emergency_multiplier: val } : prev);
  }

  function saveEmergency() {
    if (!cfg) return;
    patch({ emergency_multiplier: cfg.emergency_multiplier });
  }

  if (!cfg) return null;

  return (
    <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4 space-y-3">

      {/* Active Strategy */}
      <div className="rounded-lg border border-blue-800/60 bg-blue-950/30 p-3 space-y-2">
        <div>
          <span className="text-xs font-semibold text-blue-400 uppercase tracking-widest">
            Active Strategy
          </span>
          <p className="text-[10px] text-zinc-500 mt-0.5">
            Live engine follows this strategy's signals only.
          </p>
        </div>
        <div className="flex gap-1.5 flex-wrap">
          {STRATEGIES.map((s) => (
            <button
              key={s}
              disabled={isActive}
              onClick={() => setStrategy(s)}
              className={`px-2.5 py-1 text-xs font-mono font-semibold rounded transition-colors
                disabled:opacity-40 disabled:cursor-not-allowed
                ${cfg.active_strategy === s
                  ? "bg-blue-700 text-blue-100 ring-1 ring-blue-400"
                  : "bg-zinc-700 text-zinc-300 hover:bg-zinc-600"
                }`}
            >
              {s}
            </button>
          ))}
        </div>
      </div>

      {/* Emergency Guard */}
      <div className="rounded-lg border border-orange-800/60 bg-orange-950/30 p-3 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-orange-400 uppercase tracking-widest">
            Emergency Guard
          </span>
          <span className="text-xs text-orange-300/70">
            {cfg.emergency_multiplier === 0 ? (
              <span className="font-mono font-bold text-zinc-500">OFF</span>
            ) : (
              <span className="font-mono font-bold text-orange-300">
                {(cfg.initial_sl_pips * cfg.emergency_multiplier).toFixed(0)}p
              </span>
            )}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <input
            type="range"
            min="0"
            max="20"
            step="0.5"
            value={cfg.emergency_multiplier}
            disabled={isActive}
            onChange={(e) => setEmergency(parseFloat(e.target.value))}
            onMouseUp={saveEmergency}
            onTouchEnd={saveEmergency}
            className="flex-1 accent-orange-500 disabled:opacity-40"
          />
          <span className={`text-xs font-mono font-bold w-7 text-right ${cfg.emergency_multiplier === 0 ? "text-zinc-500" : "text-orange-300"}`}>
            {cfg.emergency_multiplier === 0 ? "OFF" : `${cfg.emergency_multiplier}×`}
          </span>
        </div>
      </div>

      {/* Dynamic Cooldown */}
      <div className="rounded-lg border border-zinc-700 bg-zinc-800/50 p-3 space-y-1.5">
        <div className="flex items-center justify-between">
          <div>
            <span className="text-xs font-semibold text-zinc-300 uppercase tracking-widest">
              Cooldown
            </span>
            <p className="text-[10px] text-zinc-500 mt-0.5">
              win=5 · loss=15 · streak≥3→30 bars
            </p>
          </div>
          <button
            role="switch"
            aria-checked={cfg.cooldown_enabled}
            disabled={isActive}
            onClick={toggleCooldown}
            className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors
              disabled:opacity-40 disabled:cursor-not-allowed
              ${cfg.cooldown_enabled ? "bg-blue-600" : "bg-zinc-600"}`}
          >
            <span
              className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform
                ${cfg.cooldown_enabled ? "translate-x-6" : "translate-x-1"}`}
            />
          </button>
        </div>
        {!cfg.cooldown_enabled && (
          <p className="text-[10px] text-yellow-500 leading-snug">
            Disabled — arms every bar regardless of streak
          </p>
        )}
      </div>

      {toast === "saved" && (
        <p className="text-[10px] text-green-400 text-center">Saved</p>
      )}
      {toast === "error" && (
        <p className="text-[10px] text-red-400 text-center">Save failed</p>
      )}
    </div>
  );
}
