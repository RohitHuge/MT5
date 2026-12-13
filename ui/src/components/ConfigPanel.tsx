import { useEffect, useState } from "react";

const STRATEGIES = ["N03", "V12", "V22-shad", "N11", "N12"] as const;
type StrategyName = typeof STRATEGIES[number];

interface Config {
  contracts: number;
  distance_pips: number;
  initial_sl_pips: number;
  trail_activation_pips: number;
  trail_distance_pips: number;
  trail_step_pips: number;
  midpoint_bars: number;
  max_holding_bars: number;
  pending_expiry_bars: number;
  max_daily_loss_usd: number;
  emergency_multiplier: number;
  cooldown_enabled: boolean;
  active_strategy: StrategyName;
}

interface Props {
  status: string;
}

type Toast = "saved" | "error" | null;

function Field({
  label,
  field,
  value,
  onChange,
  disabled,
  step = "1",
}: {
  label: string;
  field: keyof Config;
  value: number;
  onChange: (f: keyof Config, v: number | boolean | string) => void;
  disabled: boolean;
  step?: string;
}) {
  return (
    <div className="flex flex-col gap-0.5">
      <label className="text-xs text-zinc-500">{label}</label>
      <input
        type="number"
        step={step}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(field, parseFloat(e.target.value))}
        className="bg-zinc-800 border border-zinc-700 rounded px-2 py-1 text-sm font-mono text-zinc-200
                   disabled:opacity-40 focus:outline-none focus:border-zinc-500"
      />
    </div>
  );
}

export function ConfigPanel({ status }: Props) {
  const [cfg, setCfg] = useState<Config | null>(null);
  const [dirty, setDirty] = useState<Partial<Config>>({});
  const [toast, setToast] = useState<Toast>(null);
  const [saving, setSaving] = useState(false);
  const isActive = status === "ACTIVE";

  useEffect(() => {
    fetch("/api/config")
      .then((r) => r.json())
      .then((d: Config) => setCfg(d))
      .catch(() => {});
  }, []);

  function handleChange(field: keyof Config, v: number | boolean | string) {
    setCfg((prev) => (prev ? { ...prev, [field]: v } : prev));
    setDirty((d) => ({ ...d, [field]: v }));
  }

  async function save() {
    if (!Object.keys(dirty).length) return;
    setSaving(true);
    try {
      const r = await fetch("/api/config", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(dirty),
      });
      if (!r.ok) throw new Error("failed");
      setDirty({});
      setToast("saved");
    } catch {
      setToast("error");
    } finally {
      setSaving(false);
      setTimeout(() => setToast(null), 3500);
    }
  }

  async function control(action: "start" | "stop" | "flatten" | "force_arm") {
    await fetch("/api/control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
  }

  if (!cfg) {
    return (
      <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4">
        <p className="text-sm text-zinc-600">Loading config…</p>
      </div>
    );
  }

  return (
    <div className="rounded-xl bg-zinc-900 border border-zinc-800 p-4 space-y-4">
      <h2 className="text-sm font-semibold text-zinc-400 uppercase tracking-widest">Config & Controls</h2>

      {isActive && (
        <p className="text-xs text-yellow-500 bg-yellow-900/30 rounded px-2 py-1">
          Config edits disabled while ACTIVE — changes take effect between trades.
        </p>
      )}

      {/* Controls */}
      <div className="flex gap-2">
        <button
          onClick={() => control("start")}
          disabled={status === "ACTIVE" || status === "WAITING" || status === "PENDING"}
          className="flex-1 py-1.5 text-sm font-semibold rounded bg-green-800 text-green-200
                     hover:bg-green-700 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
        >
          Start
        </button>
        <button
          onClick={() => control("stop")}
          disabled={status === "STOPPED"}
          className="flex-1 py-1.5 text-sm font-semibold rounded bg-zinc-700 text-zinc-200
                     hover:bg-zinc-600 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
        >
          Stop
        </button>
        <button
          onClick={() => control("flatten")}
          className="flex-1 py-1.5 text-sm font-semibold rounded bg-red-900 text-red-200
                     hover:bg-red-800 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
        >
          Flatten
        </button>
        <button
          onClick={() => control("force_arm")}
          disabled={status === "ACTIVE"}
          title="Reset cooldown streak — arms at next bar close"
          className="flex-1 py-1.5 text-sm font-semibold rounded bg-yellow-800 text-yellow-200
                     hover:bg-yellow-700 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
        >
          Force Arm
        </button>
      </div>

      <hr className="border-zinc-800" />

      {/* Config fields */}
      <div className="grid grid-cols-2 gap-3">
        <Field label="Contracts" field="contracts" value={cfg.contracts} onChange={handleChange} disabled={isActive} />
        <Field label="Distance (pips)" field="distance_pips" value={cfg.distance_pips} onChange={handleChange} disabled={isActive} step="0.1" />
        <Field label="Initial SL (pips)" field="initial_sl_pips" value={cfg.initial_sl_pips} onChange={handleChange} disabled={isActive} step="0.1" />
        <Field label="Trail activate (pips)" field="trail_activation_pips" value={cfg.trail_activation_pips} onChange={handleChange} disabled={isActive} step="0.1" />
        <Field label="Trail distance (pips)" field="trail_distance_pips" value={cfg.trail_distance_pips} onChange={handleChange} disabled={isActive} step="0.1" />
        <Field label="Trail step (pips)" field="trail_step_pips" value={cfg.trail_step_pips} onChange={handleChange} disabled={isActive} step="0.1" />
        <Field label="Midpoint bars" field="midpoint_bars" value={cfg.midpoint_bars} onChange={handleChange} disabled={isActive} />
        <Field label="Max holding bars" field="max_holding_bars" value={cfg.max_holding_bars} onChange={handleChange} disabled={isActive} />
        <Field label="Pending expiry bars" field="pending_expiry_bars" value={cfg.pending_expiry_bars} onChange={handleChange} disabled={isActive} />
        <Field label="Max daily loss ($)" field="max_daily_loss_usd" value={cfg.max_daily_loss_usd} onChange={handleChange} disabled={isActive} step="0.01" />
      </div>

      {/* Emergency Guard — highlighted section */}
      <div className="rounded-lg border border-orange-800/60 bg-orange-950/30 p-3 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-orange-400 uppercase tracking-widest">
            Emergency Guard
          </span>
          <span className="text-xs text-orange-300/70">
            {cfg.emergency_multiplier === 0 ? (
              <span className="font-mono font-bold text-zinc-500">DISABLED</span>
            ) : (
              <>
                fires at&nbsp;
                <span className="font-mono font-bold text-orange-300">
                  {(cfg.initial_sl_pips * cfg.emergency_multiplier).toFixed(0)} pips
                </span>
                &nbsp;intra-bar
              </>
            )}
          </span>
        </div>
        <div className="flex items-center gap-3">
          <input
            type="range"
            min="0"
            max="20"
            step="0.5"
            value={cfg.emergency_multiplier}
            disabled={isActive}
            onChange={(e) => handleChange("emergency_multiplier", parseFloat(e.target.value))}
            className="flex-1 accent-orange-500 disabled:opacity-40"
          />
          <span className={`text-sm font-mono font-bold w-8 text-right ${cfg.emergency_multiplier === 0 ? "text-zinc-500" : "text-orange-300"}`}>
            {cfg.emergency_multiplier === 0 ? "OFF" : `${cfg.emergency_multiplier}×`}
          </span>
        </div>
        <p className="text-[10px] text-zinc-500 leading-snug">
          0× = fully disabled (bar-close SL only, matches backtest) &nbsp;·&nbsp;
          4× = recommended (40 pip guard) &nbsp;·&nbsp;
          10–20× = flash-crash only
        </p>
      </div>

      {/* Active Strategy selector */}
      <div className="rounded-lg border border-blue-800/60 bg-blue-950/30 p-3 space-y-2">
        <div>
          <span className="text-xs font-semibold text-blue-400 uppercase tracking-widest">
            Active Strategy
          </span>
          <p className="text-[10px] text-zinc-500 mt-0.5">
            Live engine follows this strategy's signals only. All 5 shadows keep running.
          </p>
        </div>
        <div className="flex gap-2 flex-wrap">
          {STRATEGIES.map((s) => (
            <button
              key={s}
              disabled={isActive}
              onClick={() => handleChange("active_strategy", s)}
              className={`px-3 py-1 text-xs font-mono font-semibold rounded transition-colors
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

      {/* Cooldown toggle */}
      <div className="rounded-lg border border-zinc-700 bg-zinc-800/50 p-3 space-y-1.5">
        <div className="flex items-center justify-between">
          <div>
            <span className="text-xs font-semibold text-zinc-300 uppercase tracking-widest">
              Dynamic Cooldown
            </span>
            <p className="text-[10px] text-zinc-500 mt-0.5">
              win=5 bars · loss=15 bars · streak≥3 → 30 bars
            </p>
          </div>
          <button
            role="switch"
            aria-checked={cfg.cooldown_enabled}
            disabled={isActive}
            onClick={() => handleChange("cooldown_enabled", !cfg.cooldown_enabled)}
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
            Warning: cooldown disabled — bot will arm every bar regardless of streak
          </p>
        )}
      </div>

      <div className="flex items-center gap-3">
        <button
          onClick={save}
          disabled={isActive || saving || !Object.keys(dirty).length}
          className="px-4 py-1.5 text-sm font-semibold rounded bg-blue-800 text-blue-200
                     hover:bg-blue-700 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
        >
          {saving ? "Saving…" : "Save"}
        </button>

        {toast === "saved" && (
          <span className="text-xs text-green-400">Saved — takes effect between trades</span>
        )}
        {toast === "error" && (
          <span className="text-xs text-red-400">Save failed — check api logs</span>
        )}
      </div>
    </div>
  );
}
