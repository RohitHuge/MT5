import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { clsx } from 'clsx'
import { Power, PowerOff, RefreshCw, RotateCcw, Save } from 'lucide-react'
import { EmptyState, ErrorState, LoadingState, Section } from '../components/StateViews'
import { getJson, postJson } from '../lib/api'
import { errorMessage } from '../lib/errors'
import { formatDateTime, pnlTone, signedMoney, toNumber } from '../lib/format'
import type {
  OcoConfig,
  OcoConfigResponse,
  OcoEventList,
  OcoSessionResponse,
  OcoStateResponse,
  OcoTradeList,
} from '../types/api'

const SESSION_OPTIONS = [
  { value: 0, label: 'All sessions' },
  { value: 1, label: 'London + NY' },
  { value: 2, label: 'NY only' },
  { value: 3, label: 'London only' },
  { value: 4, label: 'Off (no new cycles)' },
]

const REFERENCE_OPTIONS = [
  { value: 0, label: 'Last close' },
  { value: 1, label: 'Midpoint' },
  { value: 2, label: 'VWAP approx' },
  { value: 3, label: 'Previous bar mid' },
  { value: 4, label: 'Current open' },
  { value: 5, label: 'Live mid (current price)' },
]

type FieldKind = 'number' | 'bool' | 'session' | 'reference'

const CONFIG_FIELDS: { key: string; label: string; step?: string; kind?: FieldKind }[] = [
  { key: 'lots', label: 'Lot size', step: '0.01' },
  { key: 'distance_pips', label: 'Stop distance (pips)', step: '1' },
  { key: 'initial_sl_pips', label: 'Initial SL (pips)', step: '1' },
  { key: 'sl_from_fill_pips', label: 'SL from fill (pips, 0 = off)', step: '1' },
  { key: 'trail_activation_pips', label: 'Trail activation (pips)', step: '1' },
  { key: 'trail_distance_pips', label: 'Trail distance (pips)', step: '1' },
  { key: 'trail_step_pips', label: 'Trail step (pips)', step: '1' },
  { key: 'use_atr_trail', label: 'ATR trail', kind: 'bool' },
  { key: 'trail_atr_multiplier', label: 'ATR multiplier', step: '0.1' },
  { key: 'hard_tp_pips', label: 'Hard TP (0 = off)', step: '1' },
  { key: 'partial_tp_pips', label: 'Partial TP (0 = off)', step: '1' },
  { key: 'partial_close_pct', label: 'Partial close %', step: '1' },
  { key: 'max_holding_bars', label: 'Max holding (bars)', step: '1' },
  { key: 'pending_expiry_bars', label: 'Pending expiry (bars, 0 = never)', step: '1' },
  { key: 'cooldown_bars', label: 'Cooldown (bars)', step: '1' },
  { key: 'arm_on_close', label: 'Arm on close', kind: 'bool' },
  { key: 'max_cycles_per_bar', label: 'Max cycles / bar (0 = off)', step: '1' },
  { key: 'session_filter', label: 'Session filter', kind: 'session' },
  { key: 'reference_method', label: 'Reference price', kind: 'reference' },
  { key: 'trend_filter', label: 'EMA trend filter', kind: 'bool' },
  { key: 'min_atr_pips', label: 'Min ATR (0 = off)', step: '1' },
  { key: 'max_spread_points', label: 'Max spread (0 = off)', step: '1' },
]

const inputClass =
  'w-full rounded-md border border-border bg-bg px-2.5 py-1.5 text-xs text-slate-200 outline-none transition-colors focus:border-accent/60'

function stateTone(state: string | undefined): string {
  if (state === 'ACTIVE') return 'text-pos'
  if (state === 'PENDING' || state === 'WAITING') return 'text-accent'
  if (state === 'ERROR') return 'text-neg'
  return 'text-muted'
}

type OcoAccountInfo = {
  login: string
  label: string
  online: boolean
  ea_ok?: boolean
  balance?: number | null
  equity?: number | null
  currency?: string
  live_login?: string
  account?: {
    login?: number | string
    balance?: number
    equity?: number
    currency?: string
  } | null
}

function money(value: number | null | undefined, currency = 'USD'): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency,
      maximumFractionDigits: 2,
    }).format(value)
  } catch {
    return `${value.toFixed(2)} ${currency}`
  }
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-md border border-border bg-bg px-2 py-1.5 sm:px-3 sm:py-2">
      <div className="text-[9px] tracking-wide text-muted uppercase sm:text-[10px]">{label}</div>
      <div
        className={clsx(
          'mt-0.5 text-xs font-medium tabular-nums sm:text-sm',
          tone ?? 'text-slate-200',
        )}
      >
        {value}
      </div>
    </div>
  )
}

const IST_OFFSET_MIN = 5 * 60 + 30

/** Minutes until the next open/close boundary for a UTC session window. */
function minutesUntilBoundary(nowUtcMin: number, openUtc: number, closeUtc: number): number {
  const open = openUtc * 60
  const close = closeUtc * 60
  const isOpen = nowUtcMin >= open && nowUtcMin < close
  const next = isOpen ? close : open
  const delta = next - nowUtcMin
  return delta > 0 ? delta : delta + 24 * 60
}

function formatDuration(totalMinutes: number): string {
  const h = Math.floor(totalMinutes / 60)
  const m = totalMinutes % 60
  return h > 0 ? `${h}h ${m}m` : `${m}m`
}

type GateState = {
  trading: boolean
  headline: string
  detail: string
  tone: 'pos' | 'accent' | 'muted' | 'neg'
}

/** Translate the EA's session windows + filter into a plain-language gate. */
function describeGate(
  filter: string,
  sessions: OcoSessionResponse['sessions'],
  nowMinUtc: number,
): GateState {
  if (filter === '4') {
    return {
      trading: false,
      headline: 'Paused by session filter',
      detail: 'Filter is set to Off — no new cycles will be armed.',
      tone: 'neg',
    }
  }
  if (filter === '0') {
    return {
      trading: true,
      headline: 'Trading 24 hours',
      detail: 'No session restriction. Windows below are for reference only.',
      tone: 'pos',
    }
  }

  const allowed =
    filter === '1'
      ? sessions.filter((s) => s.name === 'London' || s.name === 'NewYork')
      : filter === '2'
        ? sessions.filter((s) => s.name === 'NewYork')
        : sessions.filter((s) => s.name === 'London')

  const openNow = allowed.find((s) => s.open)
  if (openNow) {
    const until = minutesUntilBoundary(nowMinUtc, openNow.open_hour_utc, openNow.close_hour_utc)
    return {
      trading: true,
      headline: `${openNow.name} is open`,
      detail: `New cycles allowed. This window closes in ${formatDuration(until)}.`,
      tone: 'pos',
    }
  }

  const next = allowed
    .map((s) => ({
      name: s.name,
      mins: minutesUntilBoundary(nowMinUtc, s.open_hour_utc, s.close_hour_utc),
      openIst: s.open_ist,
    }))
    .sort((a, b) => a.mins - b.mins)[0]

  if (!next) {
    return {
      trading: false,
      headline: 'No session selected',
      detail: 'The filter excludes every window.',
      tone: 'muted',
    }
  }

  return {
    trading: false,
    headline: `Waiting for ${next.name}`,
    detail: `New cycles resume in ${formatDuration(next.mins)} at ${next.openIst} IST.`,
    tone: 'accent',
  }
}

function SessionClock({
  data,
  onFilterChange,
  pending,
  armOnClose,
  onArmOnCloseChange,
  armPending,
}: {
  data: OcoSessionResponse
  onFilterChange: (value: number) => void
  pending: boolean
  armOnClose: boolean
  onArmOnCloseChange: (value: boolean) => void
  armPending: boolean
}) {
  const [nowMinUtc, setNowMinUtc] = useState(() => {
    const d = new Date()
    return d.getUTCHours() * 60 + d.getUTCMinutes()
  })

  useEffect(() => {
    const id = window.setInterval(() => {
      const d = new Date()
      setNowMinUtc(d.getUTCHours() * 60 + d.getUTCMinutes())
    }, 30_000)
    return () => window.clearInterval(id)
  }, [])

  const istTotal = (nowMinUtc + IST_OFFSET_MIN) % (24 * 60)
  const istLabel = `${String(Math.floor(istTotal / 60)).padStart(2, '0')}:${String(istTotal % 60).padStart(2, '0')}`
  const utcLabel = `${String(Math.floor(nowMinUtc / 60)).padStart(2, '0')}:${String(nowMinUtc % 60).padStart(2, '0')}`

  const gate = describeGate(data.filter, data.sessions, nowMinUtc)

  return (
    <Section
      title="Sessions"
      subtitle={`Now ${istLabel} IST · ${utcLabel} UTC`}
      actions={
        <div className="flex flex-wrap items-center justify-end gap-2">
          <label
            className={clsx(
              'flex items-center gap-1.5 rounded border px-2 py-1 text-[11px] transition-colors',
              armOnClose
                ? 'border-accent/50 bg-accent/10 text-accent'
                : 'border-border bg-bg text-muted',
              armPending && 'opacity-50',
            )}
            title="Place the next OCO pair the moment a trade closes, instead of waiting for the next bar"
          >
            <input
              type="checkbox"
              className="h-3 w-3"
              checked={armOnClose}
              disabled={armPending}
              onChange={(event) => onArmOnCloseChange(event.target.checked)}
            />
            Arm on close
          </label>

          <select
            value={Number(data.filter)}
            disabled={pending}
            onChange={(event) => onFilterChange(Number(event.target.value))}
            className="rounded border border-border bg-bg px-2 py-1 text-[11px] text-slate-200 outline-none transition-colors focus:border-accent/60 disabled:opacity-50"
          >
            {SESSION_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      }
    >
      <div
        className={clsx(
          'mb-3 rounded-md border px-3 py-2',
          gate.tone === 'pos' && 'border-pos/40 bg-pos/10',
          gate.tone === 'accent' && 'border-accent/40 bg-accent/10',
          gate.tone === 'neg' && 'border-neg/40 bg-neg/10',
          gate.tone === 'muted' && 'border-border bg-bg',
        )}
      >
        <div className="flex items-center gap-2">
          <span
            className={clsx(
              'h-1.5 w-1.5 rounded-full',
              gate.tone === 'pos' && 'bg-pos',
              gate.tone === 'accent' && 'bg-accent',
              gate.tone === 'neg' && 'bg-neg',
              gate.tone === 'muted' && 'bg-muted',
            )}
          />
          <span
            className={clsx(
              'text-xs font-semibold',
              gate.tone === 'pos' && 'text-pos',
              gate.tone === 'accent' && 'text-accent',
              gate.tone === 'neg' && 'text-neg',
              gate.tone === 'muted' && 'text-slate-200',
            )}
          >
            {gate.headline}
          </span>
        </div>
        <p className="mt-1 text-[11px] text-muted">{gate.detail}</p>
      </div>

      <div className="flex flex-col gap-2">
        {data.sessions.map((s) => {
          const until = minutesUntilBoundary(nowMinUtc, s.open_hour_utc, s.close_hour_utc)
          return (
            <div
              key={s.name}
              className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-border bg-bg px-3 py-2"
            >
              <span className="text-xs font-medium text-slate-200">{s.name}</span>
              <span
                className={clsx(
                  'rounded px-1.5 py-0.5 text-[10px] font-semibold tracking-wide uppercase',
                  s.open ? 'bg-pos/15 text-pos' : 'bg-muted/15 text-muted',
                )}
              >
                {s.open ? 'open' : 'closed'}
              </span>
              <span className="text-[11px] text-muted">
                {s.open ? 'closes in' : 'opens in'} {formatDuration(until)}
              </span>
              <span className="ml-auto text-[11px] tabular-nums text-muted">
                {s.open_ist}–{s.close_ist} IST
              </span>
            </div>
          )
        })}
      </div>
    </Section>
  )
}

export function OcoLive() {
  const queryClient = useQueryClient()
  const [config, setConfig] = useState<OcoConfig | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // ── account selection ──────────────────────────────────────────────────
  // With OCO_ACCOUNTS configured the backend exposes /api/oco/accounts and
  // scoped routes /api/oco/{login}/*. When it is not configured the legacy
  // /api/oco/* routes are used and `login` stays null (single-account mode).
  const accountsQuery = useQuery({
    queryKey: ['oco-accounts'],
    queryFn: () =>
      getJson<{
        accounts: OcoAccountInfo[]
        count: number
        default: string
        total_balance?: number
      }>('/api/oco/accounts'),
    refetchInterval: 10_000,
    retry: false,
  })

  const [login, setLogin] = useState<string | null>(null)

  useEffect(() => {
    const list = accountsQuery.data?.accounts ?? []
    if (list.length === 0) return
    // keep the current selection if it still exists
    if (login && list.some((a) => a.login === login)) return
    const fallback = accountsQuery.data?.default ?? list[0].login
    setLogin(list.some((a) => a.login === fallback) ? fallback : list[0].login)
  }, [accountsQuery.data, login])

  /** Build a scoped URL, or the legacy one when there is no account dimension. */
  const url = (path: string) =>
    login ? `/api/oco/${login}${path}` : `/api/oco${path}`

  /** Query-key prefix so React Query caches per account. */
  const k = (name: string) => (login ? ['oco', login, name] : ['oco', name])

  const multi = (accountsQuery.data?.count ?? 0) > 1

  const stateQuery = useQuery({
    queryKey: k('state'),
    queryFn: () => getJson<OcoStateResponse>(url('/state')),
    refetchInterval: 2_000,
    retry: false,
    enabled: !!login || accountsQuery.isFetched,
  })

  const configQuery = useQuery({
    queryKey: k('config'),
    queryFn: () => getJson<OcoConfigResponse>(url('/config')),
    retry: false,
    enabled: !!login || accountsQuery.isFetched,
  })

  const tradesQuery = useQuery({
    queryKey: k('trades'),
    queryFn: () => getJson<OcoTradeList>(url('/trades?limit=50')),
    refetchInterval: 5_000,
    retry: false,
    enabled: !!login || accountsQuery.isFetched,
  })

  const eventsQuery = useQuery({
    queryKey: k('events'),
    queryFn: () => getJson<OcoEventList>(url('/events?limit=30')),
    refetchInterval: 5_000,
    retry: false,
    enabled: !!login || accountsQuery.isFetched,
  })

  const sessionsQuery = useQuery({
    queryKey: k('sessions'),
    queryFn: () => getJson<OcoSessionResponse>(url('/sessions')),
    refetchInterval: 30_000,
    retry: false,
    enabled: !!login || accountsQuery.isFetched,
  })

  useEffect(() => {
    if (configQuery.data?.config) setConfig(configQuery.data.config)
  }, [configQuery.data])

  /** Invalidate every query for the selected account. */
  const refreshAll = () => {
    for (const n of ['state', 'config', 'trades', 'events', 'sessions']) {
      void queryClient.invalidateQueries({ queryKey: k(n) })
    }
    void queryClient.invalidateQueries({ queryKey: ['oco-accounts'] })
  }

  const control = useMutation({
    mutationFn: (on: boolean) =>
      postJson<Record<string, unknown>>(url(`/control/${on ? 'enable' : 'disable'}`), {}),
    onSuccess: () => {
      setNotice(null)
      refreshAll()
    },
  })

  const saveConfig = useMutation({
    mutationFn: (payload: OcoConfig) =>
      postJson<Record<string, unknown>>(url('/config'), { ...payload, force: true }),
    onSuccess: (result) => {
      setNotice(result?.ok ? 'Configuration saved' : String(result?.error ?? 'Save failed'))
      refreshAll()
    },
  })

  // Session filter changes apply on their own - no need to press Save config.
  const setSessionFilter = useMutation({
    mutationFn: (value: number) =>
      postJson<Record<string, unknown>>(url('/config'), { session_filter: value, force: true }),
    onSuccess: (result, value) => {
      const label = SESSION_OPTIONS.find((o) => o.value === value)?.label ?? String(value)
      setNotice(
        result?.ok ? `Session filter set to ${label}` : String(result?.error ?? 'Filter change failed'),
      )
      setConfig((prev) => (prev ? { ...prev, session_filter: value } : prev))
      refreshAll()
    },
  })

  // Arm-on-close toggles apply on their own - no need to press Save config.
  const setArmOnClose = useMutation({
    mutationFn: (value: boolean) =>
      postJson<Record<string, unknown>>(url('/config'), { arm_on_close: value, force: true }),
    onSuccess: (result, value) => {
      setNotice(
        result?.ok
          ? `Arm on close ${value ? 'enabled' : 'disabled'}`
          : String(result?.error ?? 'Toggle failed'),
      )
      setConfig((prev) => (prev ? { ...prev, arm_on_close: value } : prev))
      refreshAll()
    },
  })

  const resetFault = useMutation({
    mutationFn: () => postJson<Record<string, unknown>>(url('/control/reset'), {}),
    onSuccess: (result) => {
      setNotice(
        result?.ok
          ? 'Fault cleared — strategy disarmed'
          : String(result?.error ?? 'Reset refused'),
      )
      refreshAll()
    },
  })

  const state = stateQuery.data?.state ?? null
  const trades = tradesQuery.data?.trades ?? []
  const events = eventsQuery.data?.events ?? []

  // The selected account as reported live by its own EA — never the env label,
  // which is only a static hint and goes stale after a re-login.
  const accountList = accountsQuery.data?.accounts ?? []
  const selectedAccount =
    accountList.find((a) => a.login === login) ?? accountList[0] ?? null
  const liveLogin = selectedAccount?.live_login ?? selectedAccount?.login ?? null
  const accountBalance = selectedAccount?.balance ?? null
  const accountCurrency = selectedAccount?.currency ?? 'USD'

  return (
    <div className="flex flex-col gap-3 sm:gap-4 lg:gap-6">
      <header className="flex flex-wrap items-end gap-2 sm:gap-3">
        <div>
          <h1 className="text-base font-semibold sm:text-lg">OCO Live</h1>
          <p className="mt-0.5 hidden text-xs text-muted sm:block">
            The OCO EA runs on the MT5 VPS. This page is a control/telemetry proxy.
          </p>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {liveLogin && (
            <div
              className="flex items-center gap-2 rounded border border-border bg-surface px-2.5 py-1"
              title={`Live login reported by the EA${selectedAccount?.label ? ` (${selectedAccount.label})` : ''}`}
            >
              <span className="text-[10px] uppercase tracking-wide text-muted">Account</span>
              <span className="text-xs font-medium tabular-nums text-slate-200">{liveLogin}</span>
              {selectedAccount?.label && selectedAccount.label !== liveLogin && (
                <span className="text-[10px] text-muted">{selectedAccount.label}</span>
              )}
              <span className="h-3 w-px bg-border" />
              <span className="text-[10px] uppercase tracking-wide text-muted">Balance</span>
              <span className="text-xs font-semibold tabular-nums text-pos">
                {money(accountBalance, accountCurrency)}
              </span>
            </div>
          )}
          {multi && (
            <label className="flex items-center gap-1.5 text-xs text-muted">
              <span className="hidden sm:inline">Account</span>
              <select
                value={login ?? ''}
                onChange={(e) => {
                  setConfig(null)
                  setNotice(null)
                  setLogin(e.target.value)
                }}
                className="rounded border border-border bg-surface px-2 py-1 text-xs text-fg"
                title="Which MT5 instance this page controls"
              >
                {(accountsQuery.data?.accounts ?? []).map((a) => (
                  <option key={a.login} value={a.login}>
                    {a.live_login ?? a.login}
                    {a.label ? ` · ${a.label}` : ''}
                    {a.balance !== null && a.balance !== undefined
                      ? ` · ${money(a.balance, a.currency ?? 'USD')}`
                      : ''}
                    {a.online ? (a.ea_ok ? ' ●' : ' ◐') : ' ○'}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            type="button"
            onClick={() => {
              void stateQuery.refetch()
              void tradesQuery.refetch()
              void eventsQuery.refetch()
              void configQuery.refetch()
              void sessionsQuery.refetch()
            }}
            className="inline-flex items-center gap-1.5 rounded border border-border px-2.5 py-1.5 text-xs text-muted transition-colors hover:border-accent/50 hover:text-accent"
          >
            <RefreshCw size={13} /> Refresh
          </button>
          <button
            type="button"
            disabled={resetFault.isPending || state?.state !== 'ERROR'}
            title="Clear a latched fault when the account is flat"
            onClick={() => resetFault.mutate()}
            className="inline-flex items-center gap-1.5 rounded border border-border px-2.5 py-1.5 text-xs text-muted transition-colors hover:border-accent/50 hover:text-accent disabled:cursor-not-allowed disabled:opacity-40"
          >
            <RotateCcw size={13} /> {resetFault.isPending ? 'Resetting…' : 'Reset fault'}
          </button>
          <button
            type="button"
            disabled={control.isPending || state?.enabled === true}
            onClick={() => control.mutate(true)}
            className="inline-flex items-center gap-1.5 rounded-md bg-accent/80 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Power size={13} /> Enable
          </button>
          <button
            type="button"
            disabled={control.isPending || state?.enabled === false}
            onClick={() => control.mutate(false)}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-xs font-semibold text-slate-200 transition-colors hover:border-neg/50 hover:text-neg disabled:cursor-not-allowed disabled:opacity-50"
          >
            <PowerOff size={13} /> Disable
          </button>
        </div>
      </header>

      {stateQuery.isLoading && <LoadingState label="Loading OCO state…" rows={2} />}
      {stateQuery.isError && (
        <ErrorState
          message={errorMessage(stateQuery.error, 'Could not reach the OCO control service')}
          onRetry={() => void stateQuery.refetch()}
        />
      )}
      {notice && (
        <div className="rounded-md border border-border bg-surface px-3 py-2 text-xs text-muted">
          {notice}
        </div>
      )}

      {sessionsQuery.data && (
        <SessionClock
          data={sessionsQuery.data}
          pending={setSessionFilter.isPending}
          onFilterChange={(value) => setSessionFilter.mutate(value)}
          armOnClose={Boolean(config?.arm_on_close)}
          onArmOnCloseChange={(value) => setArmOnClose.mutate(value)}
          armPending={setArmOnClose.isPending}
        />
      )}

      {stateQuery.isSuccess && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-7">
            <Stat label="State" value={state?.state ?? '—'} tone={stateTone(state?.state)} />
            <Stat label="Enabled" value={state?.enabled ? 'yes' : 'no'} />
            <Stat label="EA live" value={stateQuery.data?.ea_live ? 'yes' : 'no'} />
            <Stat label="Balance" value={money(accountBalance, accountCurrency)} tone="text-pos" />
            <Stat label="Group" value={state?.group || '—'} />
            <Stat label="Magic" value={String(state?.magic ?? '—')} />
            <Stat label="ATR (pips)" value={state ? state.atr_pips.toFixed(2) : '—'} />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Section title="Pending legs" subtitle="OCO pair currently working">
              {state && state.legs.length > 0 ? (
                <>
                  {/* mobile: stacked cards, avoids a 6-column horizontal scroll */}
                  <div className="flex flex-col gap-2 sm:hidden">
                    {state.legs.map((leg) => (
                      <div
                        key={`${leg.ticket}-${leg.type}`}
                        className="rounded-md border border-border bg-bg px-3 py-2"
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-xs font-medium text-slate-200">{leg.type}</span>
                          <span className="text-xs tabular-nums text-muted">{leg.lots.toFixed(2)} lots</span>
                        </div>
                        <div className="mt-1 grid grid-cols-3 gap-2 text-[11px] tabular-nums text-muted">
                          <span>P {leg.price.toFixed(2)}</span>
                          <span>SL {leg.sl.toFixed(2)}</span>
                          <span>TP {leg.tp.toFixed(2)}</span>
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="hidden overflow-x-auto sm:block">
                    <table className="w-full border-collapse text-xs">
                      <thead>
                        <tr className="border-b border-border text-left text-[10px] tracking-wider text-muted uppercase">
                          <th className="py-2 pr-3 font-medium">Type</th>
                          <th className="py-2 pr-3 text-right font-medium">Ticket</th>
                          <th className="py-2 pr-3 text-right font-medium">Price</th>
                          <th className="py-2 pr-3 text-right font-medium">SL</th>
                          <th className="py-2 pr-3 text-right font-medium">TP</th>
                          <th className="py-2 text-right font-medium">Lots</th>
                        </tr>
                      </thead>
                      <tbody>
                        {state.legs.map((leg) => (
                          <tr key={`${leg.ticket}-${leg.type}`} className="border-b border-border/60 last:border-0">
                            <td className="py-2 pr-3 text-slate-200">{leg.type}</td>
                            <td className="py-2 pr-3 text-right tabular-nums text-muted">{leg.ticket}</td>
                            <td className="py-2 pr-3 text-right tabular-nums">{leg.price.toFixed(2)}</td>
                            <td className="py-2 pr-3 text-right tabular-nums">{leg.sl.toFixed(2)}</td>
                            <td className="py-2 pr-3 text-right tabular-nums">{leg.tp.toFixed(2)}</td>
                            <td className="py-2 text-right tabular-nums">{leg.lots.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : (
                <EmptyState title="No pending legs" hint="The strategy is waiting for a cycle." />
              )}
            </Section>

            <Section title="Active trade" subtitle="Trailing stop state">
              {state?.trade ? (
                <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
                  <Stat
                    label="Direction"
                    value={state.trade.direction}
                    tone={state.trade.direction === 'BUY' ? 'text-pos' : 'text-neg'}
                  />
                  <Stat label="Entry" value={state.trade.entry.toFixed(2)} />
                  <Stat label="Current SL" value={state.trade.current_sl.toFixed(2)} />
                  <Stat label="Peak / Lowest" value={`${state.trade.peak.toFixed(2)} / ${state.trade.lowest.toFixed(2)}`} />
                  <Stat label="Lots" value={state.trade.lots.toFixed(2)} />
                  <Stat label="Current price" value={state.trade.current_price.toFixed(2)} />
                  <Stat label="Partial" value={state.trade.partial_done ? 'done' : 'pending'} />
                  <Stat label="Bars since peak" value={String(state.trade.bars_since_peak)} />
                  <Stat label="Opened" value={formatDateTime(state.trade.opened_at)} />
                </div>
              ) : (
                <EmptyState title="No active trade" hint="A pending leg becomes active when price breaks out." />
              )}
            </Section>
          </div>

          {state?.last_error && (
            <div className="rounded-md border border-neg/40 bg-neg/10 px-3 py-2 text-xs text-neg">
              {state.last_error}
            </div>
          )}
        </>
      )}

      <Section
        title="Configuration"
        subtitle="Applied to the live EA immediately (force=true)."
        actions={
          <button
            type="button"
            disabled={!config || saveConfig.isPending}
            onClick={() => config && saveConfig.mutate(config)}
            className="inline-flex items-center gap-1.5 rounded border border-border px-2.5 py-1.5 text-xs font-medium text-muted transition-colors hover:border-accent/50 hover:text-accent disabled:opacity-50"
          >
            <Save size={13} /> {saveConfig.isPending ? 'Saving…' : 'Save config'}
          </button>
        }
      >
        {configQuery.isLoading && <LoadingState label="Loading config…" rows={2} />}
        {configQuery.isError && (
          <ErrorState
            message={errorMessage(configQuery.error, 'Could not load OCO config')}
            onRetry={() => void configQuery.refetch()}
          />
        )}
        {config && (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {CONFIG_FIELDS.map((field) => {
              const raw = config[field.key]
              if (field.kind === 'bool') {
                return (
                  <label key={field.key} className="flex items-center gap-2 rounded-md border border-border bg-bg px-2.5 py-2 text-xs text-slate-200">
                    <input
                      type="checkbox"
                      checked={Boolean(raw)}
                      onChange={(event) =>
                        setConfig((prev) => (prev ? { ...prev, [field.key]: event.target.checked } : prev))
                      }
                    />
                    {field.label}
                  </label>
                )
              }
              if (field.kind === 'session' || field.kind === 'reference') {
                const options = field.kind === 'session' ? SESSION_OPTIONS : REFERENCE_OPTIONS
                return (
                  <label key={field.key} className="flex flex-col gap-1">
                    <span className="text-[10px] tracking-wide text-muted uppercase">{field.label}</span>
                    <select
                      value={Number(raw ?? 0)}
                      onChange={(event) =>
                        setConfig((prev) =>
                          prev ? { ...prev, [field.key]: Number(event.target.value) } : prev,
                        )
                      }
                      className={inputClass}
                    >
                      {options.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </label>
                )
              }
              return (
                <label key={field.key} className="flex flex-col gap-1">
                  <span className="text-[10px] tracking-wide text-muted uppercase">{field.label}</span>
                  <input
                    type="number"
                    step={field.step ?? '1'}
                    value={String(raw ?? '')}
                    onChange={(event) =>
                      setConfig((prev) =>
                        prev
                          ? { ...prev, [field.key]: event.target.value === '' ? 0 : Number(event.target.value) }
                          : prev,
                      )
                    }
                    className={inputClass}
                  />
                </label>
              )
            })}
          </div>
        )}
      </Section>

      <Section title="Closed trades" subtitle="Recorded by the control service in SQLite">
        {tradesQuery.isLoading && <LoadingState label="Loading trades…" rows={2} />}
        {tradesQuery.isError && (
          <ErrorState
            message={errorMessage(tradesQuery.error, 'Could not load OCO trades')}
            onRetry={() => void tradesQuery.refetch()}
          />
        )}
        {tradesQuery.isSuccess && trades.length === 0 && (
          <EmptyState title="No closed trades yet" hint="Trades appear here after the strategy closes a position." />
        )}
        {trades.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[780px] border-collapse text-xs">
              <thead>
                <tr className="border-b border-border text-left text-[10px] tracking-wider text-muted uppercase">
                  <th className="py-2 pr-3 font-medium">Closed</th>
                  <th className="py-2 pr-3 font-medium">Dir</th>
                  <th className="py-2 pr-3 text-right font-medium">Entry</th>
                  <th className="py-2 pr-3 text-right font-medium">Exit</th>
                  <th className="py-2 pr-3 text-right font-medium">Final SL</th>
                  <th className="py-2 pr-3 font-medium">Reason</th>
                  <th className="py-2 pr-3 text-right font-medium">Lots</th>
                  <th className="py-2 pr-3 text-right font-medium">P&amp;L</th>
                  <th className="py-2 text-right font-medium">Bars</th>
                </tr>
              </thead>
              <tbody>
                {trades.map((trade) => {
                  const pnl = toNumber(trade.profit)
                  return (
                    <tr key={`${trade.ticket}-${trade.closed_at}`} className="border-b border-border/60 last:border-0">
                      <td className="py-2 pr-3 text-muted">{formatDateTime(trade.closed_at)}</td>
                      <td className={clsx('py-2 pr-3 font-medium', trade.direction === 'BUY' ? 'text-pos' : 'text-neg')}>
                        {trade.direction}
                      </td>
                      <td className="py-2 pr-3 text-right tabular-nums">{trade.entry.toFixed(2)}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{trade.exit_price.toFixed(2)}</td>
                      <td className="py-2 pr-3 text-right tabular-nums text-muted">{trade.final_sl.toFixed(2)}</td>
                      <td className="py-2 pr-3 text-muted">{trade.reason}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{trade.lots.toFixed(2)}</td>
                      <td className={clsx('py-2 pr-3 text-right tabular-nums', pnlTone(pnl))}>
                        {signedMoney(pnl)}
                      </td>
                      <td className="py-2 text-right tabular-nums text-muted">{trade.bars_held}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section title="Events" subtitle="State transitions, control calls, and EA errors">
        {eventsQuery.isLoading && <LoadingState label="Loading events…" rows={2} />}
        {eventsQuery.isSuccess && events.length === 0 && <EmptyState title="No events yet" />}
        {events.length > 0 && (
          <ul className="flex flex-col gap-1.5">
            {events.map((event) => (
              <li key={event.id} className="flex flex-wrap items-baseline gap-2 rounded border border-border/60 bg-bg px-2.5 py-1.5 text-xs">
                <span className="tabular-nums text-muted">{formatDateTime(event.ts)}</span>
                <span
                  className={clsx(
                    'rounded px-1.5 py-0.5 text-[10px] font-medium uppercase',
                    event.level === 'warn'
                      ? 'bg-neg/15 text-neg'
                      : 'bg-accent/15 text-accent',
                  )}
                >
                  {event.level}
                </span>
                <span className="font-medium text-slate-200">{event.type}</span>
                <span className="min-w-0 flex-1 truncate text-muted" title={event.payload}>
                  {event.payload}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  )
}
