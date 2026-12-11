import { useEffect, useReducer, useRef } from "react";

export interface LiveState {
  status: string;
  bid: number | null;
  ask: number | null;
  buy_stop: number | null;
  sell_stop: number | null;
  direction: string | null;
  entry: number | null;
  current_sl: number | null;
  peak: number | null;
  unrealised_pnl: number | null;
  bars_held: number;
  trailing: boolean;
  loss_streak: number;
  bars_since_close: number;
  updated_at: string;
}

export interface TradeRow {
  id: number;
  direction: string;
  contracts: number;
  entry: number;
  exit_price: number | null;
  initial_sl: number | null;
  peak: number | null;
  reason: string | null;
  gross_pnl: number | null;
  fee: number | null;
  net_pnl: number | null;
  opened_at: string;
  closed_at: string | null;
}

export interface TradeSummary {
  total_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  total_net_pnl: number;
  profit_factor: number | null;
}

export interface BalancePoint {
  ts: string;
  balance: number;
  equity: number | null;
}

interface FeedState {
  state: LiveState | null;
  trades: TradeRow[];
  summary: TradeSummary | null;
  balanceHistory: BalancePoint[];
  isConnected: boolean;
}

type Action =
  | { type: "connected" }
  | { type: "disconnected" }
  | { type: "reset" }
  | { type: "state"; data: LiveState }
  | { type: "trade"; data: TradeRow }
  | { type: "trades"; data: TradeRow[] }
  | { type: "summary"; data: TradeSummary }
  | { type: "balance"; data: BalancePoint }
  | { type: "balance_history"; data: BalancePoint[] };

function reducer(s: FeedState, a: Action): FeedState {
  switch (a.type) {
    case "connected":
      return { ...s, isConnected: true };
    case "disconnected":
      return { ...s, isConnected: false };
    case "reset":
      return { ...s, trades: [], summary: null, balanceHistory: [] };
    case "state":
      return { ...s, state: a.data };
    case "trades":
      return { ...s, trades: a.data };
    case "trade": {
      const existing = s.trades.find((t) => t.id === a.data.id);
      if (existing) {
        return { ...s, trades: s.trades.map((t) => (t.id === a.data.id ? a.data : t)) };
      }
      return { ...s, trades: [a.data, ...s.trades] };
    }
    case "summary":
      return { ...s, summary: a.data };
    case "balance_history":
      return { ...s, balanceHistory: a.data };
    case "balance":
      return { ...s, balanceHistory: [...s.balanceHistory, a.data] };
    default:
      return s;
  }
}

const INITIAL: FeedState = {
  state: null,
  trades: [],
  summary: null,
  balanceHistory: [],
  isConnected: false,
};

export function useLiveFeed() {
  const [feed, dispatch] = useReducer(reducer, INITIAL);
  const retryRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let destroyed = false;
    let backoff = 1000;

    function connect() {
      if (destroyed) return;
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${window.location.host}/ws/live`);
      wsRef.current = ws;

      ws.onopen = () => {
        backoff = 1000;
        dispatch({ type: "connected" });
      };

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data as string);
          dispatch(msg as Action);
        } catch {
          // ignore malformed
        }
      };

      ws.onclose = () => {
        if (destroyed) return;
        dispatch({ type: "disconnected" });
        retryRef.current = setTimeout(() => {
          backoff = Math.min(backoff * 1.5, 15000);
          connect();
        }, backoff);
      };

      ws.onerror = () => ws.close();
    }

    connect();

    return () => {
      destroyed = true;
      if (retryRef.current) clearTimeout(retryRef.current);
      wsRef.current?.close();
    };
  }, []);

  return { ...feed, dispatch };
}
