import { useEffect, useState } from "react";

interface ShadowStrategy {
  strategy:        string;
  today_trades:    number;
  today_wins:      number;
  today_losses:    number;
  today_wr:        number;
  today_net_rs:    number;
  current_state:   string;
  direction:       string | null;
  entry:           number | null;
  current_sl:      number | null;
  bsc:             number;
  streak:          number;
  cooldown_needed: number;
  in_session:      boolean;
}

const LABELS: Record<string, string> = {
  "N03":      "N03 Boom",
  "V12":      "V12 Consv",
  "V22-shad": "V22 NY ★",
  "N11":      "N11 Golden",
  "N12":      "N12 Overlap",
};

const BORDER_COLORS: Record<string, string> = {
  "N03":      "#f97316",
  "V12":      "#f59e0b",
  "V22-shad": "#2dd4bf",
  "N11":      "#4ade80",
  "N12":      "#86efac",
};

export function ShadowPanel() {
  const [data, setData] = useState<ShadowStrategy[]>([]);

  useEffect(() => {
    const load = () =>
      fetch("/api/shadow-summary")
        .then((r) => r.json())
        .then(setData)
        .catch(() => {});
    load();
    const id = setInterval(load, 30_000);
    return () => clearInterval(id);
  }, []);

  if (data.length === 0) return null;

  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
      <p className="mb-3 text-xs font-medium uppercase tracking-widest text-zinc-500">
        Strategy Competition — Today (shadow, 1 contract)
      </p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-5">
        {data.map((s) => (
          <div
            key={s.strategy}
            className="rounded-md bg-zinc-950 p-3"
            style={{ borderLeft: `3px solid ${BORDER_COLORS[s.strategy] ?? "#555"}` }}
          >
            <div
              className="mb-1 text-xs font-semibold"
              style={{ color: BORDER_COLORS[s.strategy] ?? "#aaa" }}
            >
              {LABELS[s.strategy] ?? s.strategy}
            </div>

            <div className="text-xl font-bold text-zinc-100">
              {s.today_net_rs >= 0 ? "+" : ""}
              {s.today_net_rs.toFixed(0)}
              <span className="ml-1 text-xs font-normal text-zinc-500">Rs</span>
            </div>

            <div className="mt-1 text-xs text-zinc-500">
              {s.today_trades} trades · {s.today_wr}% WR
            </div>

            <div
              className="mt-1 text-xs"
              style={{
                color:
                  s.current_state === "ACTIVE"
                    ? "#4ade80"
                    : s.current_state === "PENDING"
                    ? "#facc15"
                    : "#52525b",
              }}
            >
              {s.current_state}
              {s.direction ? ` · ${s.direction}` : ""}
            </div>

            {/* Next-check timing */}
            <div className="mt-1.5 border-t border-zinc-800 pt-1.5 text-[10px] leading-snug space-y-0.5">
              {s.current_state === "ACTIVE" ? (
                <span className="text-zinc-500">In trade</span>
              ) : s.bsc >= s.cooldown_needed ? (
                <span className="text-green-500">
                  {s.in_session ? "Ready — next bar" : "Ready (off-session)"}
                </span>
              ) : (
                <span className="text-yellow-600">
                  CD {s.bsc}/{s.cooldown_needed}
                  {s.streak > 0 ? ` · streak ${s.streak}` : ""}
                </span>
              )}
              {!s.in_session && s.current_state !== "ACTIVE" && (
                <div className="text-zinc-600">off-session</div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
