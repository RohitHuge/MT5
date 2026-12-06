//+------------------------------------------------------------------+
//| OcoStrategy.mqh — OCO dual-stop breakout with trailing SL        |
//| Pure strategy logic. No HTTP, no Python. Runs identically in the |
//| live terminal and in the MT5 Strategy Tester.                    |
//+------------------------------------------------------------------+
#ifndef __OCO_STRATEGY_MQH__
#define __OCO_STRATEGY_MQH__

#include "OcoTypes.mqh"
#include "OcoConfig.mqh"

class COcoStrategy
{
private:
   StrategyConfig     m_cfg;
   ENUM_OCO_STATE     m_state;
   bool               m_enabled;
   bool               m_fault;
   bool               m_last_retryable;
   bool               m_cancel_required;
   ulong              m_first_fill_order;
   string             m_symbol;
   string             m_group;
   string             m_last_error;
   string             m_pending_exit;
   ulong              m_group_seq;
   datetime           m_last_bar_time;
   datetime           m_pending_since;
   datetime           m_cooldown_until;
   bool               m_arming;            // re-entrancy guard for the cycle engine
   int                m_cycles_this_bar;   // depth cap per bar
   datetime           m_next_arm_attempt;  // backoff after a skipped/failed arm
   double             m_pip;
   double             m_atr;
   double             m_atr_pips;

   int                m_atr_handle;
   int                m_ema_fast_handle;
   int                m_ema_slow_handle;

   OcoLeg             m_legs[2];
   OcoTrade           m_trade;
   OcoClosedRecord    m_closed[];

   int                m_csv;

public:
   COcoStrategy()
   {
      m_state           = OCO_DISARMED;
      m_enabled         = false;
      m_fault           = false;
      m_last_retryable  = false;
      m_cancel_required = false;
      m_first_fill_order = 0;
      m_symbol          = "";
      m_group           = "";
      m_last_error      = "";
      m_pending_exit    = "";
      m_group_seq       = 0;
      m_last_bar_time   = 0;
      m_pending_since   = 0;
      m_cooldown_until  = 0;
      m_arming          = false;
      m_cycles_this_bar = 0;
      m_next_arm_attempt = 0;
      m_pip             = 0.01;
      m_atr             = 0.0;
      m_atr_pips        = 0.0;
      m_atr_handle      = INVALID_HANDLE;
      m_ema_fast_handle = INVALID_HANDLE;
      m_ema_slow_handle = INVALID_HANDLE;
      m_csv             = INVALID_HANDLE;

      m_legs[0].active = false;
      m_legs[1].active = false;
      m_trade.active   = false;
   }

   //------------------------------------------------------------------
   // lifecycle
   //------------------------------------------------------------------
   bool Init(StrategyConfig &cfg, bool start_enabled)
   {
      m_cfg     = cfg;
      m_symbol  = _Symbol;
      m_pip     = m_cfg.Pip();
      m_enabled = start_enabled;

      string err = "";
      if(!m_cfg.Validate(err))
      {
         m_last_error = "config: " + err;
         return false;
      }

      m_atr_handle      = iATR(_Symbol, PERIOD_M1, (m_cfg.atr_period > 0 ? m_cfg.atr_period : 14));
      m_ema_fast_handle = iMA(_Symbol, PERIOD_M1, m_cfg.ema_fast, 0, MODE_EMA, PRICE_CLOSE);
      m_ema_slow_handle = iMA(_Symbol, PERIOD_M1, m_cfg.ema_slow, 0, MODE_EMA, PRICE_CLOSE);

      if(m_atr_handle == INVALID_HANDLE ||
         m_ema_fast_handle == INVALID_HANDLE ||
         m_ema_slow_handle == INVALID_HANDLE)
      {
         m_last_error = "indicator handle creation failed";
         return false;
      }

      OpenCsv();
      m_state = m_enabled ? OCO_WAITING : OCO_DISARMED;
      Rehydrate();
      return true;
   }

   void Deinit()
   {
      if(m_csv != INVALID_HANDLE) { FileClose(m_csv); m_csv = INVALID_HANDLE; }
      if(m_atr_handle      != INVALID_HANDLE) IndicatorRelease(m_atr_handle);
      if(m_ema_fast_handle != INVALID_HANDLE) IndicatorRelease(m_ema_fast_handle);
      if(m_ema_slow_handle != INVALID_HANDLE) IndicatorRelease(m_ema_slow_handle);
   }

   void Enable(bool on)
   {
      if(on && m_fault) { Print("OCO: enable refused while fault is latched; POST /strategy/reset first"); return; }
      m_enabled = on;
      if(!on && m_state == OCO_WAITING) m_state = OCO_DISARMED;

      // Disabling must actually take the pair off the book. Previously the legs
      // stayed live until pending_expiry_bars elapsed, so "disable" left live
      // orders that could still fill and open a position.
      if(!on && m_state == OCO_PENDING)
      {
         m_cancel_required = true;
         if(CancelAllPending() && !m_trade.active && !m_fault)
         {
            m_cancel_required = false;
            m_state = OCO_DISARMED;
            Print("OCO: disabled; pending pair cancelled");
         }
         else
         {
            Print("OCO: disabled; pending pair cancellation still pending");
         }
         return;
      }

      if(on  && m_state == OCO_DISARMED) m_state = OCO_WAITING;
   }

   // Explicit escape hatch: clear a latched fault. Refused only while the
   // broker still shows our exposure - checked live, not from cached flags.
   bool ResetFault(string &err)
   {
      err = "";
      ReconcilePositions();

      // Broker is authoritative: a stale m_trade.active must not block a reset.
      int our_positions = 0;
      for(int i = PositionsTotal() - 1; i >= 0; i--)
      {
         ulong t = PositionGetTicket(i);
         if(t == 0 || !PositionSelectByTicket(t)) continue;
         if(PositionGetString(POSITION_SYMBOL) == _Symbol &&
            (long)PositionGetInteger(POSITION_MAGIC) == m_cfg.magic) our_positions++;
      }
      int pending = CountPending();

      if(our_positions > 0 || pending > 0)
      {
         err = "cannot reset: broker still has " + IntegerToString(our_positions) +
               " position(s) and " + IntegerToString(pending) + " pending order(s)";
         return false;
      }

      m_fault           = false;
      m_enabled         = false;
      m_cancel_required = false;
      m_first_fill_order = 0;
      m_last_error      = "";
      m_pending_exit    = "";
      m_pending_since   = 0;
      m_trade.active    = false;
      m_group           = "";
      m_legs[0].active  = false;
      m_legs[1].active  = false;
      m_state           = OCO_DISARMED;
      Print("OCO: fault cleared via reset; strategy disarmed");
      return true;
   }

   //------------------------------------------------------------------
   // event handlers
   //------------------------------------------------------------------
   void OnTick()
   {
      // Broker state is authoritative; retry unresolved cancellation even in ERROR.
      ReconcilePositions();
      if(m_cancel_required) CancelAllPending();
      if(m_trade.active) ManageTrade();
      if(m_state == OCO_PENDING) CheckPending();

      datetime bar_time = iTime(_Symbol, PERIOD_M1, 0);
      if(bar_time > 0 && bar_time != m_last_bar_time)
      {
         m_last_bar_time = bar_time;
         OnNewBar();
      }

      // Tick-driven cycle engine: arming, expiry and re-entry do not wait for
      // a bar boundary when arm_on_close is enabled.
      ServiceCycle();
   }

   void OnTradeTransaction(const MqlTradeTransaction &trans,
                           const MqlTradeRequest &request,
                           const MqlTradeResult &result)
   {
      if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
      if(!HistoryDealSelect(trans.deal)) return;
      if(HistoryDealGetString(trans.deal, DEAL_SYMBOL) != _Symbol ||
         HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != m_cfg.magic) return;

      long entry = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
      ulong pos_id = (ulong)HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
      ulong order = (ulong)HistoryDealGetInteger(trans.deal, DEAL_ORDER);
      if(entry == DEAL_ENTRY_IN || entry == DEAL_ENTRY_INOUT)
      {
         if(entry == DEAL_ENTRY_INOUT ||
            (m_first_fill_order != 0 && order != m_first_fill_order))
            Fault("unexpected second entry or netting reversal; inspect broker positions and orders");
         if(m_first_fill_order == 0) m_first_fill_order = order;
         m_cancel_required = true;
         CancelAllPending();
         ulong ticket = FindPositionById(pos_id);
         if(ticket != 0 && !m_trade.active) AdoptPosition(ticket);
         ReconcilePositions();
      }
      else if(entry == DEAL_ENTRY_OUT || entry == DEAL_ENTRY_OUT_BY)
      {
         // On netting accounts the opposite stop may close the first position
         // rather than appear as a second entry.
         if(m_first_fill_order != 0 && order != m_first_fill_order &&
            (order == m_legs[0].ticket || order == m_legs[1].ticket))
         {
            m_cancel_required = true;
            CancelAllPending();
            Fault("opposite pending order also executed; inspect netting position/deals");
         }
         if(m_trade.active && pos_id == m_trade.position_id)
         {
            ulong ticket = FindPositionById(pos_id);
            if(ticket != 0 && PositionSelectByTicket(ticket) && PositionGetDouble(POSITION_VOLUME) > 0.0)
            {
               m_trade.position_ticket = ticket;
               m_trade.lots = PositionGetDouble(POSITION_VOLUME);
               return;
            }
            RecordClose(trans.deal);
         }
      }
   }


   //------------------------------------------------------------------
   // read-only surface (HTTP / reporting)
   //------------------------------------------------------------------
   string StateText()
   {
      switch(m_state)
      {
         case OCO_DISARMED: return "DISARMED";
         case OCO_WAITING:  return "WAITING";
         case OCO_PENDING:  return "PENDING";
         case OCO_ACTIVE:   return "ACTIVE";
         case OCO_CLOSED:   return "CLOSED";
         case OCO_ERROR:    return "ERROR";
      }
      return "UNKNOWN";
   }

   long   Magic()      { return m_cfg.magic; }
   bool   IsEnabled()  { return m_enabled; }
   string LastError()  { return m_last_error; }
   int    ClosedCount() const { return ArraySize(m_closed); }
   int    SessionFilter()     { return (int)m_cfg.session_filter; }

   // Driven from the EA's millisecond timer as well as from OnTick(), so an
   // enable request or an expiry is serviced within ~100 ms even if no tick
   // arrives in that window.
   void Service() { ServiceCycle(); }

   // Expose the same windows SessionAllowed() uses, so the dashboard cannot
   // drift from the strategy's own definition.
   void SessionState(int &hour_utc, bool &london, bool &ny)
   {
      MqlDateTime dt;
      TimeToStruct(TimeGMT(), dt);
      hour_utc = dt.hour;
      london   = (hour_utc >= 7  && hour_utc < 16);
      ny       = (hour_utc >= 12 && hour_utc < 21);
   }

   //------------------------------------------------------------------
   // optimization support (MT5 genetic/complete sweep)
   //------------------------------------------------------------------
   double ScoreProfitFactor() const
   {
      int n = ArraySize(m_closed);
      if(n < 1) return 0.0;

      double gw = 0.0, gl = 0.0;
      for(int i = 0; i < n; i++)
      {
         if(m_closed[i].profit > 0.0)      gw += m_closed[i].profit;
         else if(m_closed[i].profit < 0.0) gl += -m_closed[i].profit;
      }
      if(gl <= 0.0) return (gw > 0.0 ? 1000.0 : 0.0);
      return gw / gl;
   }

   double ScoreNetPnl() const
   {
      double sum = 0.0;
      for(int i = 0; i < ArraySize(m_closed); i++)
         sum += m_closed[i].profit;
      return sum;
   }

   void AppendOptimizationCsv()
   {
      int h = FileOpen("oco_opt.csv",
                       FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON, ',');
      if(h == INVALID_HANDLE)
         h = FileOpen("oco_opt.csv", FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON, ',');
      if(h == INVALID_HANDLE) return;

      FileSeek(h, 0, SEEK_END);
      if(FileTell(h) == 0)
         FileWrite(h, "distance_pips", "trail_activation_pips", "trail_distance_pips",
                   "initial_sl_pips", "trail_step_pips", "session_filter",
                   "trades", "profit_factor", "net_pnl", "max_drawdown");

      double equity = 0.0, peak = 0.0, max_dd = 0.0;
      int n = ArraySize(m_closed);
      for(int i = 0; i < n; i++)
      {
         equity += m_closed[i].profit;
         if(equity > peak) peak = equity;
         if(peak - equity > max_dd) max_dd = peak - equity;
      }

      FileWrite(h,
                DoubleToString(m_cfg.distance_pips, 2),
                DoubleToString(m_cfg.trail_activation_pips, 2),
                DoubleToString(m_cfg.trail_distance_pips, 2),
                DoubleToString(m_cfg.initial_sl_pips, 2),
                DoubleToString(m_cfg.trail_step_pips, 2),
                IntegerToString((int)m_cfg.session_filter),
                IntegerToString(n),
                DoubleToString(ScoreProfitFactor(), 4),
                DoubleToString(ScoreNetPnl(), 2),
                DoubleToString(max_dd, 2));
      FileFlush(h);
      FileClose(h);
   }


   string StateJson()
   {
      string s = "{";
      s += JBool("enabled",  m_enabled)       + ",";
      s += JStr("state",     StateText())     + ",";
      s += JStr("symbol",    _Symbol)         + ",";
      s += JStr("group",     m_group)         + ",";
      s += JInt("magic",     m_cfg.magic)     + ",";
      s += JInt("tester",    (long)MQLInfoInteger(MQL_TESTER)) + ",";

      s += "\"legs\":[";
      bool first = true;
      for(int i = 0; i < 2; i++)
      {
         if(!m_legs[i].active) continue;
         if(!first) s += ",";
         first = false;
         s += "{" +
              JInt("ticket", (long)m_legs[i].ticket)  + "," +
              JStr("type",   OrderTypeText(m_legs[i].type)) + "," +
              JNum("price",  m_legs[i].price, _Digits) + "," +
              JNum("sl",     m_legs[i].sl,    _Digits) + "," +
              JNum("tp",     m_legs[i].tp,    _Digits) + "," +
              JNum("lots",   m_legs[i].lots,  2) +
              "}";
      }
      s += "],";

      s += "\"trade\":" + TradeJson() + ",";
      s += JStr("cooldown_until", TimeToString(m_cooldown_until, TIME_DATE|TIME_SECONDS)) + ",";
      s += JNum("atr_pips", m_atr_pips, 2) + ",";
      s += JStr("last_error", m_last_error);
      s += "}";
      return s;
   }

   string ConfigJson()
   {
      string s = "{";
      s += JInt("magic", (long)m_cfg.magic) + ",";
      s += JNum("lots", m_cfg.lots, 2) + ",";
      s += JInt("pip_points", m_cfg.pip_points) + ",";
      s += JInt("reference_method", (long)m_cfg.reference_method) + ",";
      s += JInt("midpoint_bars", m_cfg.midpoint_bars) + ",";
      s += JNum("distance_pips", m_cfg.distance_pips, 2) + ",";
      s += JNum("initial_sl_pips", m_cfg.initial_sl_pips, 2) + ",";
      s += JNum("trail_activation_pips", m_cfg.trail_activation_pips, 2) + ",";
      s += JNum("trail_distance_pips", m_cfg.trail_distance_pips, 2) + ",";
      s += JNum("trail_step_pips", m_cfg.trail_step_pips, 2) + ",";
      s += JBool("use_atr_trail", m_cfg.use_atr_trail) + ",";
      s += JNum("trail_atr_multiplier", m_cfg.trail_atr_multiplier, 3) + ",";
      s += JInt("atr_period", m_cfg.atr_period) + ",";
      s += JInt("trail_tighten_after_bars", m_cfg.trail_tighten_after_bars) + ",";
      s += JNum("trail_tighten_step_pips", m_cfg.trail_tighten_step_pips, 2) + ",";
      s += JNum("trail_min_distance_pips", m_cfg.trail_min_distance_pips, 2) + ",";
      s += JBool("trail_lock_breakeven", m_cfg.trail_lock_breakeven) + ",";
      s += JNum("hard_tp_pips", m_cfg.hard_tp_pips, 2) + ",";
      s += JNum("partial_tp_pips", m_cfg.partial_tp_pips, 2) + ",";
      s += JNum("partial_close_pct", m_cfg.partial_close_pct, 2) + ",";
      s += JInt("max_holding_bars", m_cfg.max_holding_bars) + ",";
      s += JInt("pending_expiry_bars", m_cfg.pending_expiry_bars) + ",";
      s += JInt("cooldown_bars", m_cfg.cooldown_bars) + ",";
      s += JBool("arm_on_close", m_cfg.arm_on_close) + ",";
      s += JInt("max_cycles_per_bar", m_cfg.max_cycles_per_bar) + ",";
      s += JInt("session_filter", (long)m_cfg.session_filter) + ",";
      s += JBool("trend_filter", m_cfg.trend_filter) + ",";
      s += JInt("ema_fast", m_cfg.ema_fast) + ",";
      s += JInt("ema_slow", m_cfg.ema_slow) + ",";
      s += JNum("min_atr_pips", m_cfg.min_atr_pips, 2) + ",";
      s += JInt("max_spread_points", m_cfg.max_spread_points);
      s += "}";
      return s;
   }

   //------------------------------------------------------------------
   // runtime config update (POST /config)
   //------------------------------------------------------------------
   bool ApplyConfigJson(string body, bool force, string &err)
   {
      err = "";
      StrategyConfig c = m_cfg;

      string v;

      v = JsonField(body, "magic");                  if(v != "") c.magic = (long)StringToInteger(v);
      v = JsonField(body, "lots");                   if(v != "") c.lots = StringToDouble(v);
      v = JsonField(body, "pip_points");             if(v != "") c.pip_points = (int)StringToInteger(v);
      v = JsonField(body, "reference_method");       if(v != "") c.reference_method = (ENUM_OCO_REF)StringToInteger(v);
      v = JsonField(body, "midpoint_bars");          if(v != "") c.midpoint_bars = (int)StringToInteger(v);
      v = JsonField(body, "distance_pips");          if(v != "") c.distance_pips = StringToDouble(v);
      v = JsonField(body, "initial_sl_pips");        if(v != "") c.initial_sl_pips = StringToDouble(v);
      v = JsonField(body, "trail_activation_pips");  if(v != "") c.trail_activation_pips = StringToDouble(v);
      v = JsonField(body, "trail_distance_pips");    if(v != "") c.trail_distance_pips = StringToDouble(v);
      v = JsonField(body, "trail_step_pips");        if(v != "") c.trail_step_pips = StringToDouble(v);
      v = JsonField(body, "use_atr_trail");          if(v != "") c.use_atr_trail = JsonBoolValue(v);
      v = JsonField(body, "trail_atr_multiplier");   if(v != "") c.trail_atr_multiplier = StringToDouble(v);
      v = JsonField(body, "atr_period");             if(v != "") c.atr_period = (int)StringToInteger(v);
      v = JsonField(body, "trail_tighten_after_bars"); if(v != "") c.trail_tighten_after_bars = (int)StringToInteger(v);
      v = JsonField(body, "trail_tighten_step_pips");  if(v != "") c.trail_tighten_step_pips = StringToDouble(v);
      v = JsonField(body, "trail_min_distance_pips");  if(v != "") c.trail_min_distance_pips = StringToDouble(v);
      v = JsonField(body, "trail_lock_breakeven");     if(v != "") c.trail_lock_breakeven = (v == "true" || v == "1");
      v = JsonField(body, "hard_tp_pips");           if(v != "") c.hard_tp_pips = StringToDouble(v);
      v = JsonField(body, "partial_tp_pips");        if(v != "") c.partial_tp_pips = StringToDouble(v);
      v = JsonField(body, "partial_close_pct");      if(v != "") c.partial_close_pct = StringToDouble(v);
      v = JsonField(body, "max_holding_bars");       if(v != "") c.max_holding_bars = (int)StringToInteger(v);
      v = JsonField(body, "pending_expiry_bars");    if(v != "") c.pending_expiry_bars = (int)StringToInteger(v);
      v = JsonField(body, "cooldown_bars");          if(v != "") c.cooldown_bars = (int)StringToInteger(v);
      v = JsonField(body, "arm_on_close");           if(v != "") c.arm_on_close = JsonBoolValue(v);
      v = JsonField(body, "max_cycles_per_bar");     if(v != "") c.max_cycles_per_bar = (int)StringToInteger(v);
      v = JsonField(body, "session_filter");         if(v != "") c.session_filter = (ENUM_OCO_SESSION)StringToInteger(v);
      v = JsonField(body, "trend_filter");           if(v != "") c.trend_filter = JsonBoolValue(v);
      v = JsonField(body, "ema_fast");               if(v != "") c.ema_fast = (int)StringToInteger(v);
      v = JsonField(body, "ema_slow");               if(v != "") c.ema_slow = (int)StringToInteger(v);
      v = JsonField(body, "min_atr_pips");           if(v != "") c.min_atr_pips = StringToDouble(v);
      v = JsonField(body, "max_spread_points");      if(v != "") c.max_spread_points = (int)StringToInteger(v);

      if(!c.Validate(err))
         return false;

      bool busy = (m_state == OCO_PENDING || m_trade.active || m_cancel_required || m_fault);
      if(busy && !force)
      {
         err = "cycle active; pass force=true to change config";
         return false;
      }
      if(busy && c.magic != m_cfg.magic)
      {
         err = "cannot change magic while a cycle is active";
         return false;
      }

      bool periods_changed = (c.atr_period != m_cfg.atr_period ||
                              c.ema_fast  != m_cfg.ema_fast  ||
                              c.ema_slow  != m_cfg.ema_slow);

      m_cfg = c;
      m_pip = m_cfg.Pip();

      if(periods_changed)
         RecreateIndicators();

      if(!MQLInfoInteger(MQL_TESTER))
         m_cfg.Save();

      return true;
   }

   string OrdersJson()
   {
      string s = "[";
      bool first = true;
      for(int i = OrdersTotal() - 1; i >= 0; i--)
      {
         ulong t = OrderGetTicket(i);
         if(t == 0 || !OrderSelect(t)) continue;
         if(OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
         if((long)OrderGetInteger(ORDER_MAGIC) != m_cfg.magic) continue;

         if(!first) s += ",";
         first = false;
         s += "{" +
              JInt("ticket", (long)t) + "," +
              JStr("type", OrderTypeText((ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE))) + "," +
              JNum("price", OrderGetDouble(ORDER_PRICE_OPEN), _Digits) + "," +
              JNum("sl", OrderGetDouble(ORDER_SL), _Digits) + "," +
              JNum("tp", OrderGetDouble(ORDER_TP), _Digits) + "," +
              JNum("lots", OrderGetDouble(ORDER_VOLUME_CURRENT), 2) + "," +
              JStr("comment", OrderGetString(ORDER_COMMENT)) +
              "}";
      }
      s += "]";
      return s;
   }

   string HistoryJson()
   {
      string s = "[";
      int n = ArraySize(m_closed);
      for(int i = 0; i < n; i++)
      {
         if(i > 0) s += ",";
         s += "{" +
              JInt("ticket", (long)m_closed[i].ticket) + "," +
              JStr("direction", m_closed[i].direction) + "," +
              JNum("entry", m_closed[i].entry, _Digits) + "," +
              JNum("initial_sl", m_closed[i].initial_sl, _Digits) + "," +
              JNum("final_sl", m_closed[i].final_sl, _Digits) + "," +
              JNum("peak", m_closed[i].peak, _Digits) + "," +
              JNum("exit_price", m_closed[i].exit_price, _Digits) + "," +
              JStr("reason", m_closed[i].reason) + "," +
              JNum("lots", m_closed[i].lots, 2) + "," +
              JNum("profit", m_closed[i].profit, 2) + "," +
              JStr("opened_at", TimeToString(m_closed[i].opened_at, TIME_DATE|TIME_SECONDS)) + "," +
              JStr("closed_at", TimeToString(m_closed[i].closed_at, TIME_DATE|TIME_SECONDS)) + "," +
              JInt("bars_held", m_closed[i].bars_held) +
              "}";
      }
      s += "]";
      return s;
   }

private:
   //------------------------------------------------------------------
   // cycle logic
   //------------------------------------------------------------------
   void OnNewBar()
   {
      UpdateIndicators();

      m_cycles_this_bar = 0;

      if(m_state == OCO_ACTIVE)
         m_trade.bars_since_peak++;

      // Continuous mode: every cycle decision is made in ServiceCycle(), so the
      // bar boundary must not arm anything - otherwise a pair that expires
      // unfilled would be replaced twice (once on close, once on the bar).
      if(m_cfg.arm_on_close)
         return;

      if(m_state == OCO_CLOSED)
         m_state = OCO_WAITING;

      if(m_state == OCO_PENDING && m_cfg.pending_expiry_bars > 0 &&
         (long)iTime(_Symbol, PERIOD_M1, 0) >= (long)m_pending_since + (long)m_cfg.pending_expiry_bars * 60)
      {
         m_cancel_required = true;
         if(CancelAllPending() && !m_trade.active && !m_fault) m_state = OCO_WAITING;
      }
      if(m_fault || m_cancel_required) return;


      if(m_state != OCO_WAITING || !m_enabled)
         return;

      if(TimeCurrent() < m_cooldown_until)
         return;

      if(!FiltersPass())
         return;

      Arm();
   }

   // Single place that decides "put a pair up now". Called on every tick when
   // arm_on_close is on, so starts and re-entries never wait for a bar.
   void ServiceCycle()
   {
      if(!m_cfg.arm_on_close) return;
      if(m_arming) return;
      if(m_fault || m_cancel_required) return;
      if(!m_enabled) return;
      if(!MQLInfoInteger(MQL_TESTER) && !TerminalInfoInteger(TERMINAL_CONNECTED)) return;
      if(m_trade.active) return;

      // Expiry is a wall-clock deadline, not a bar boundary.
      if(m_state == OCO_PENDING && m_cfg.pending_expiry_bars > 0 &&
         (long)TimeCurrent() >= (long)m_pending_since + (long)m_cfg.pending_expiry_bars * 60)
      {
         m_cancel_required = true;
         if(!CancelAllPending()) return;
         if(m_trade.active || m_fault) return;
         m_state = OCO_WAITING;
         m_next_arm_attempt = 0;
      }

      if(m_state == OCO_CLOSED) m_state = OCO_WAITING;
      if(m_state != OCO_WAITING) return;
      if(CountPending() > 0) return;
      if(TimeCurrent() < m_cooldown_until) return;

      if(m_cfg.max_cycles_per_bar > 0 && m_cycles_this_bar >= m_cfg.max_cycles_per_bar)
         return;

      // A skipped or rejected arm must not hammer the broker on every tick.
      if(TimeCurrent() < m_next_arm_attempt) return;

      if(!FiltersPass()) return;

      m_arming = true;
      m_cycles_this_bar++;
      Arm();
      m_arming = false;

      // Arm() left us waiting or skipped: hold off briefly before retrying.
      if(m_state != OCO_PENDING)
         m_next_arm_attempt = (datetime)((long)TimeCurrent() + 2);
   }

   bool FiltersPass()
   {
      if(!SessionAllowed()) return false;

      if(m_cfg.min_atr_pips > 0.0 && m_atr_pips < m_cfg.min_atr_pips)
         return false;

      if(m_cfg.max_spread_points > 0)
      {
         long spread = SymbolInfoInteger(_Symbol, SYMBOL_SPREAD);
         if(spread > m_cfg.max_spread_points)
            return false;
      }

      if(m_cfg.trend_filter && TrendBias() == 0)
         return false;

      return true;
   }

   bool SessionAllowed()
   {
      if(m_cfg.session_filter == OCO_SESS_ALL) return true;
      if(m_cfg.session_filter == OCO_SESS_OFF) return false;

      MqlDateTime dt;
      TimeToStruct(TimeGMT(), dt);
      int h = dt.hour;

      bool london  = (h >= 7  && h < 16);
      bool ny      = (h >= 12 && h < 21);

      if(m_cfg.session_filter == OCO_SESS_LONDON_NY) return (london || ny);
      if(m_cfg.session_filter == OCO_SESS_NY_ONLY)   return ny;
      if(m_cfg.session_filter == OCO_SESS_LONDON_ONLY) return london;
      return false;
   }

   int TrendBias()
   {
      double fast = BufferValue(m_ema_fast_handle, 1);
      double slow = BufferValue(m_ema_slow_handle, 1);
      if(fast == 0.0 || slow == 0.0) return 0;
      if(fast > slow) return 1;
      if(fast < slow) return -1;
      return 0;
   }

   bool GetReference(double &ref)
   {
      // Live midpoint is not a candle value: it is where price is right now,
      // which is what "arm the instant the previous trade closes" needs.
      if(m_cfg.reference_method == OCO_REF_LIVE_MID)
      {
         double b = Bid(), a = Ask();
         if(b <= 0.0 || a <= 0.0) return false;
         ref = (b + a) / 2.0;
         return true;
      }

      MqlRates r[];
      ArraySetAsSeries(r, true);
      int n = CopyRates(_Symbol, PERIOD_M1, 0, MathMax(5, m_cfg.midpoint_bars + 2), r);
      if(n < 1) return false;
      if(m_cfg.reference_method == OCO_REF_CURRENT_OPEN)
      {
         ref = r[0].open;
         return ref > 0.0;
      }
      if(n < 5) return false;

      if(m_cfg.reference_method == OCO_REF_LAST_CLOSE)
      {
         ref = r[1].close;
         return true;
      }
      if(m_cfg.reference_method == OCO_REF_PREV_MID)
      {
         ref = (r[1].high + r[1].low) / 2.0;
         return true;
      }
      if(m_cfg.reference_method == OCO_REF_MIDPOINT)
      {
         double hi = r[1].high, lo = r[1].low;
         for(int i = 1; i <= m_cfg.midpoint_bars && i < n; i++)
         {
            hi = MathMax(hi, r[i].high);
            lo = MathMin(lo, r[i].low);
         }
         ref = (hi + lo) / 2.0;
         return true;
      }
      if(m_cfg.reference_method == OCO_REF_VWAP)
      {
         double pv = 0.0, vol = 0.0;
         for(int i = 1; i <= m_cfg.midpoint_bars && i < n; i++)
         {
            double typical = (r[i].high + r[i].low + r[i].close) / 3.0;
            double v = (double)r[i].tick_volume;
            pv += typical * v;
            vol += v;
         }
         if(vol <= 0.0) return false;
         ref = pv / vol;
         return true;
      }
      return false;
   }

   void Arm()
   {
      ReconcilePositions();
      if(m_trade.active || m_fault || m_cancel_required || CountPending() > 0) return;
      if(!MQLInfoInteger(MQL_TESTER) && !TerminalInfoInteger(TERMINAL_CONNECTED))
      {
         m_last_error = "entry blocked: terminal disconnected";
         return;
      }
      // On netting accounts another strategy's position would merge with ours.
      if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING &&
         PositionSelect(_Symbol))
      {
         Fault("symbol already has a netting position; refusing to merge exposure");
         return;
      }
      double ref = 0.0;
      if(!GetReference(ref))
      {
         m_last_error = "reference unavailable";
         return;
      }

      long trade_mode = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_MODE);
      if(trade_mode == SYMBOL_TRADE_MODE_DISABLED || trade_mode == SYMBOL_TRADE_MODE_CLOSEONLY)
      {
         m_last_error = "entry skipped: symbol not tradeable";
         return;
      }

      double pip     = m_pip;
      double dist    = m_cfg.distance_pips * pip;
      double minstop = MinStopDistance();
      double ask     = Ask();
      double bid     = Bid();

      double buy_stop  = NormalizeDouble(ref + dist, _Digits);
      double sell_stop = NormalizeDouble(ref - dist, _Digits);
      double buy_sl    = buy_stop  - m_cfg.initial_sl_pips * pip;
      double sell_sl   = sell_stop + m_cfg.initial_sl_pips * pip;
      double buy_tp    = (m_cfg.hard_tp_pips > 0) ? buy_stop  + m_cfg.hard_tp_pips * pip : 0.0;
      double sell_tp   = (m_cfg.hard_tp_pips > 0) ? sell_stop - m_cfg.hard_tp_pips * pip : 0.0;

      if(ask <= 0 || bid <= 0 || buy_stop <= ask || sell_stop >= bid ||
         buy_stop - ask < minstop || bid - sell_stop < minstop)
      {
         m_last_error = "entry skipped: candle levels invalid against bid/ask or broker stop distance";
         Print("OCO: ", m_last_error, " ref=", ref, " buy=", buy_stop, " sell=", sell_stop, " bid=", bid, " ask=", ask);
         return;
      }
      long modes = SymbolInfoInteger(_Symbol, SYMBOL_EXPIRATION_MODE);
      if((modes & SYMBOL_EXPIRATION_GTC) == 0)
      {
         m_last_error = "entry skipped: broker does not support GTC pending orders";
         return;
      }
      // Anchor the expiry window to the moment of arming. A bar-open anchor
      // would leave a pair placed mid-bar alive for only the rest of that bar,
      // and in continuous mode arming happens at any second of the minute.
      m_pending_since = TimeCurrent();
      if(m_pending_since <= 0)
         m_pending_since = iTime(_Symbol, PERIOD_M1, 0);
      if(m_pending_since <= 0 || TimeCurrent() >= m_pending_since + m_cfg.pending_expiry_bars * 60)
      {
         m_last_error = "entry skipped: candle expiry already reached";
         return;
      }
      buy_sl    = MathMin(buy_sl,    buy_stop  - minstop);
      sell_sl   = MathMax(sell_sl,   sell_stop + minstop);

      int bias = m_cfg.trend_filter ? TrendBias() : 0;
      bool do_buy  = (!m_cfg.trend_filter || bias == 1);
      bool do_sell = (!m_cfg.trend_filter || bias == -1);
      if(!do_buy && !do_sell) return;

      string group   = "g" + IntegerToString((long)(++m_group_seq));
      string comment = "oco:" + group;
      if(StringLen(comment) > 31) comment = StringSubstr(comment, 0, 31);

      m_first_fill_order = 0;
      m_legs[0].ticket = 0; m_legs[1].ticket = 0;
      m_legs[0].active = false; m_legs[1].active = false;
      ulong tb = 0, ts = 0;
      if(do_buy)  tb = PlacePending(ORDER_TYPE_BUY_STOP,  buy_stop,  buy_sl,  buy_tp,  comment);
      // A fill can occur during the first request, before the sibling is sent.
      ReconcilePositions();
      if(m_trade.active || m_fault)
      {
         m_cancel_required = true;
         CancelAllPending();
         if(!m_fault) m_state = OCO_ACTIVE;
         return;
      }
      if(do_sell && (!do_buy || tb != 0) && TimeCurrent() < m_pending_since + m_cfg.pending_expiry_bars * 60)
         ts = PlacePending(ORDER_TYPE_SELL_STOP, sell_stop, sell_sl, sell_tp, comment);

      if((do_buy && tb == 0) || (do_sell && ts == 0))
      {
         // Broker rejected for a transient reason (market closed at the
         // session boundary, requote, brief disconnect). Nothing is live,
         // so skip this bar and retry on the next one instead of latching
         // a fault that would disarm the EA permanently.
         if(tb == 0 && ts == 0 && m_last_retryable)
         {
            m_cancel_required = false;
            m_state = OCO_WAITING;
            Print("OCO: entry deferred (retryable): ", m_last_error);
            return;
         }

         // One leg failed after the other was placed. If the surviving leg is
         // removed cleanly the account is flat, so this is recoverable too -
         // a fault here would need a manual restart for no exposure at all.
         m_cancel_required = true;
         bool cleared = CancelAllPending();
         if(cleared && !m_trade.active && CountPending() == 0)
         {
            m_cancel_required = false;
            m_state = OCO_WAITING;
            Print("OCO: partial placement cleaned up, account flat; retrying next bar: ", m_last_error);
            return;
         }

         Fault("incomplete OCO placement; entries halted, inspect broker state");
         return;
      }

      m_legs[0].active = false;
      m_legs[1].active = false;
      int idx = 0;
      if(tb != 0)
      {
         m_legs[idx].ticket = tb; m_legs[idx].type = ORDER_TYPE_BUY_STOP;
         m_legs[idx].price = buy_stop; m_legs[idx].sl = buy_sl; m_legs[idx].tp = buy_tp;
         m_legs[idx].lots = NormalizeVolume(m_cfg.lots); m_legs[idx].active = true; idx++;
      }
      if(ts != 0)
      {
         m_legs[idx].ticket = ts; m_legs[idx].type = ORDER_TYPE_SELL_STOP;
         m_legs[idx].price = sell_stop; m_legs[idx].sl = sell_sl; m_legs[idx].tp = sell_tp;
         m_legs[idx].lots = NormalizeVolume(m_cfg.lots); m_legs[idx].active = true;
      }

      m_group         = group;
      Print("OCO: setup candle=", TimeToString(m_pending_since, TIME_DATE|TIME_SECONDS),
            " reference=", DoubleToString(ref, _Digits), " buy=", DoubleToString(buy_stop, _Digits),
            " sell=", DoubleToString(sell_stop, _Digits), " expiry=",
            TimeToString(m_pending_since + m_cfg.pending_expiry_bars * 60, TIME_DATE|TIME_SECONDS));
      m_state         = OCO_PENDING;
      m_last_error    = "";
   }

   void CheckPending()
   {
      ReconcilePositions();
      if(m_trade.active || m_fault) return;
      int count = CountPending();
      if(count == 0 && !m_cancel_required) m_state = OCO_WAITING;
      else if(count != (m_cfg.trend_filter ? 1 : 2) && !m_cancel_required)
      {
         m_cancel_required = true;
         CancelAllPending();
         Fault("incomplete pending pair; inspect broker state");
      }
   }

   void AdoptPosition(ulong ticket)
   {
      if(!PositionSelectByTicket(ticket)) return;
      m_trade.position_ticket = ticket;
      m_trade.position_id     = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      m_trade.order_ticket    = 0;
      m_trade.type            = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
      m_trade.entry           = PositionGetDouble(POSITION_PRICE_OPEN);
      m_trade.initial_sl      = PositionGetDouble(POSITION_SL);
      m_trade.current_sl      = PositionGetDouble(POSITION_SL);
      m_trade.peak            = m_trade.entry;
      m_trade.lowest          = m_trade.entry;
      m_trade.lots            = PositionGetDouble(POSITION_VOLUME);
      m_trade.opened_at       = (datetime)PositionGetInteger(POSITION_TIME);
      m_trade.partial_done    = false;
      m_trade.bars_since_peak = 0;
      m_trade.be_locked       = false;
      m_trade.active          = true;
      m_state                 = m_fault ? OCO_ERROR : OCO_ACTIVE;

      ReanchorInitialStop();
   }

   // The pending order carries an SL computed from the *order* price. A stop
   // order fills at whatever the book offers, so entry slippage silently
   // changes real risk: a SELL_STOP placed at 3761.20 with SL 3762.20 that
   // fills 50 points better at 3760.70 carries 15 pips of risk, not 10.
   //
   // Re-anchor the stop to the actual fill so every trade risks exactly
   // initial_sl_pips. Runs once per adopted position - AdoptPosition is only
   // reached while !m_trade.active, so the trail is never undone.
   void ReanchorInitialStop()
   {
      if(m_cfg.initial_sl_pips <= 0.0) return;
      if(!PositionSelectByTicket(m_trade.position_ticket)) return;

      double pip     = m_pip;
      double minstop = MinStopDistance();
      double wanted  = m_cfg.initial_sl_pips * pip;
      if(wanted < minstop) wanted = minstop;

      double target = (m_trade.type == POSITION_TYPE_BUY)
                      ? m_trade.entry - wanted
                      : m_trade.entry + wanted;
      target = NormalizeDouble(target, _Digits);

      double current = PositionGetDouble(POSITION_SL);

      // Only correct genuine slippage. A drift under one point is noise, and
      // an SL that is somehow already tighter than the configured risk must
      // never be loosened.
      if(current > 0.0 && MathAbs(current - target) < _Point * 0.5) return;
      bool tighter_than_target = (m_trade.type == POSITION_TYPE_BUY)
                                 ? (current > 0.0 && current > target)
                                 : (current > 0.0 && current < target);
      if(tighter_than_target)
      {
         Print("OCO: initial SL already tighter than target; leaving it. ticket=",
               m_trade.position_ticket, " current=", DoubleToString(current, _Digits),
               " target=", DoubleToString(target, _Digits));
         return;
      }

      // Broker-side minimum distance from the current price still applies.
      double bid = Bid(), ask = Ask();
      if(m_trade.type == POSITION_TYPE_BUY && bid - target < minstop)
         target = NormalizeDouble(bid - minstop, _Digits);
      if(m_trade.type == POSITION_TYPE_SELL && target - ask < minstop)
         target = NormalizeDouble(ask + minstop, _Digits);

      double before = current;
      if(ModifySL(target))
      {
         m_trade.initial_sl = target;
         m_trade.current_sl = target;
         Print("OCO: initial SL re-anchored to fill. ticket=", m_trade.position_ticket,
               " entry=", DoubleToString(m_trade.entry, _Digits),
               " sl ", DoubleToString(before, _Digits), " -> ", DoubleToString(target, _Digits),
               " risk=", DoubleToString(wanted, _Digits));
      }
      else
      {
         Print("OCO: initial SL re-anchor failed; keeping broker SL. ticket=",
               m_trade.position_ticket, " target=", DoubleToString(target, _Digits),
               " ", m_last_error);
      }
   }

   void Fault(string message)
   {
      if(!m_fault || m_last_error != message) Print("OCO ERROR: ", message);
      m_fault = true;
      m_enabled = false;
      m_state = OCO_ERROR;
      m_last_error = message;
   }

   ulong FindPositionById(ulong id)
   {
      for(int i = PositionsTotal() - 1; i >= 0; i--)
      {
         ulong ticket = PositionGetTicket(i);
         if(ticket == 0 || !PositionSelectByTicket(ticket)) continue;
         if(PositionGetString(POSITION_SYMBOL) == _Symbol &&
            (long)PositionGetInteger(POSITION_MAGIC) == m_cfg.magic &&
            (ulong)PositionGetInteger(POSITION_IDENTIFIER) == id) return ticket;
      }
      return 0;
   }

   void ReconcilePositions()
   {
      int count = 0;
      ulong first = 0;
      for(int i = PositionsTotal() - 1; i >= 0; i--)
      {
         ulong t = PositionGetTicket(i);
         if(t == 0 || !PositionSelectByTicket(t)) continue;
         if(PositionGetString(POSITION_SYMBOL) != _Symbol ||
            (long)PositionGetInteger(POSITION_MAGIC) != m_cfg.magic) continue;
         count++;
         if(first == 0) first = t;
      }
      if(count > 1)
      {
         m_cancel_required = true;
         Fault("multiple strategy positions detected; manual intervention required");
      }
      if(count == 1 && !m_trade.active)
      {
         AdoptPosition(first);
         m_cancel_required = true;
      }
      if(m_trade.active && FindPositionById(m_trade.position_id) == 0)
      {
         if(count > 0)
         {
            // Another position exists that is not the one we track: ambiguous,
            // only a human can decide which exposure is intended.
            Fault("tracked position changed unexpectedly; manual intervention required");
         }
         else
         {
            // Nothing of ours is open at the broker. Either the closing deal
            // was never observed (manual close, disconnect, missed callback)
            // or history has not landed yet. Freeing the cycle is always safe
            // because there is no exposure left to manage.
            RecoverVanishedPosition();
         }
      }
   }

   // Called when the tracked position no longer exists at the broker.
   // Recovers the closing deal from history so the trade still shows on the
   // dashboard, then releases the single-cycle slot.
   void RecoverVanishedPosition()
   {
      ulong close_deal = 0;
      if(HistorySelectByPosition((long)m_trade.position_id))
      {
         for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
         {
            ulong d = HistoryDealGetTicket(i);
            if(d == 0) continue;
            long entry = HistoryDealGetInteger(d, DEAL_ENTRY);
            if(entry == DEAL_ENTRY_OUT || entry == DEAL_ENTRY_OUT_BY)
            {
               close_deal = d;
               break;
            }
         }
      }

      Print("OCO: tracked position ", m_trade.position_id,
            " is gone at the broker; recovering cycle",
            close_deal != 0 ? " from deal history" : " (no closing deal found)");

      if(close_deal != 0 && HistoryDealSelect(close_deal))
      {
         m_trade.active = true;      // RecordClose expects an active trade
         RecordClose(close_deal);    // sets CLOSED + cooldown, writes CSV
         return;
      }

      // No closing deal: clear the slot but do not invent a P&L record.
      m_trade.active    = false;
      m_state           = m_fault ? OCO_ERROR : OCO_CLOSED;
      m_cooldown_until  = (datetime)((long)TimeCurrent() + (long)m_cfg.cooldown_bars * 60);
      m_pending_exit    = "";

      m_group           = "";
   }

   int CountPending()
   {
      int count = 0;
      for(int i = OrdersTotal() - 1; i >= 0; i--)
      {
         ulong t = OrderGetTicket(i);
         if(t == 0 || !OrderSelect(t)) continue;
         if(OrderGetString(ORDER_SYMBOL) != _Symbol || (long)OrderGetInteger(ORDER_MAGIC) != m_cfg.magic) continue;
         ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
         if(type == ORDER_TYPE_BUY_STOP || type == ORDER_TYPE_SELL_STOP) count++;
      }
      return count;
   }

   bool CancelAllPending()
   {
      for(int i = OrdersTotal() - 1; i >= 0; i--)
      {
         ulong t = OrderGetTicket(i);
         if(t == 0 || !OrderSelect(t)) continue;
         if(OrderGetString(ORDER_SYMBOL) != _Symbol || (long)OrderGetInteger(ORDER_MAGIC) != m_cfg.magic) continue;
         ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
         if(type == ORDER_TYPE_BUY_STOP || type == ORDER_TYPE_SELL_STOP) CancelOrder(t);
      }
      bool cleared = CountPending() == 0;
      if(!MQLInfoInteger(MQL_TESTER) && !TerminalInfoInteger(TERMINAL_CONNECTED))
         cleared = false;  // local order cache alone cannot confirm broker state
      m_cancel_required = !cleared;
      for(int i = 0; i < 2; i++)
         if(m_legs[i].active && !OrderSelect(m_legs[i].ticket)) m_legs[i].active = false;
      if(!cleared)
      {
         m_last_error = "pending cancellation unconfirmed; retrying and blocking entries";
         Print("OCO: ", m_last_error);
      }
      return cleared;
   }


   //------------------------------------------------------------------
   // trade management
   //------------------------------------------------------------------
   void ManageTrade()
   {
      if(!m_trade.active) return;
      if(!PositionSelectByTicket(m_trade.position_ticket)) return;

      double pip = m_pip;
      double bid = Bid();
      double ask = Ask();
      double cur_sl = PositionGetDouble(POSITION_SL);
      m_trade.current_sl = cur_sl;
      m_trade.lots       = PositionGetDouble(POSITION_VOLUME);

      if(m_trade.type == POSITION_TYPE_BUY)
      {
         if(bid > m_trade.peak)
         {
            m_trade.peak = bid;
            m_trade.bars_since_peak = 0;
         }
      }
      else
      {
         if(m_trade.lowest == 0.0 || ask < m_trade.lowest)
         {
            m_trade.lowest = ask;
            m_trade.bars_since_peak = 0;
         }
      }

      double profit = (m_trade.type == POSITION_TYPE_BUY)
                      ? (bid - m_trade.entry) / pip
                      : (m_trade.entry - ask) / pip;

      // partial close (once)
      if(!m_trade.partial_done && m_cfg.partial_tp_pips > 0.0 && profit >= m_cfg.partial_tp_pips)
      {
         double vol = NormalizeVolume(m_trade.lots * m_cfg.partial_close_pct / 100.0);
         double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
         if(vol >= vmin && vol < m_trade.lots)
         {
            if(CloseVolume(vol, "oco-partial"))
               m_trade.partial_done = true;
         }
      }

      // timeout
      if(m_cfg.max_holding_bars > 0 &&
         (long)TimeCurrent() - (long)m_trade.opened_at >= (long)m_cfg.max_holding_bars * 60)
      {
         m_pending_exit = "TIMEOUT";
         CloseVolume(m_trade.lots, "oco-timeout");
         return;
      }

      // trailing
      if(profit < m_cfg.trail_activation_pips)
         return;

      double dist = m_cfg.trail_distance_pips;
      if(m_cfg.use_atr_trail && m_atr_pips > 0.0)
         dist = m_atr_pips * m_cfg.trail_atr_multiplier;

      if(m_cfg.trail_tighten_after_bars > 0 && m_cfg.trail_tighten_step_pips > 0.0 &&
         m_trade.bars_since_peak >= m_cfg.trail_tighten_after_bars)
      {
         int over = m_trade.bars_since_peak - m_cfg.trail_tighten_after_bars + 1;
         dist -= (double)over * m_cfg.trail_tighten_step_pips;
      }
      if(m_cfg.trail_min_distance_pips > 0.0)
         dist = MathMax(dist, m_cfg.trail_min_distance_pips);
      if(dist <= 0.0)
         return;

      double minstop = MinStopDistance();

      // --- breakeven lock ------------------------------------------------
      // Once the trade has travelled trail_activation_pips, the first thing the
      // trailing mechanism does is pull the stop to the entry price. Until then
      // the stop sits initial_sl_pips away so ordinary noise cannot take us out.
      // After that the stop ratchets in the profitable direction only.
      if(m_cfg.trail_lock_breakeven && !m_trade.be_locked)
      {
         double be = NormalizeDouble(m_trade.entry, _Digits);
         bool ok   = true;

         if(m_trade.type == POSITION_TYPE_BUY)
         {
            // entry must still be a legal stop distance below the current bid
            if(be > bid - minstop) be = NormalizeDouble(bid - minstop, _Digits);
            if(cur_sl <= 0.0 || be > cur_sl + _Point * 0.5) ok = ModifySL(be);
            else ok = false;             // already at or past entry
         }
         else
         {
            if(be < ask + minstop) be = NormalizeDouble(ask + minstop, _Digits);
            if(cur_sl <= 0.0 || be < cur_sl - _Point * 0.5) ok = ModifySL(be);
            else ok = false;
         }

         if(ok)
         {
            m_trade.current_sl = be;
            m_trade.be_locked  = true;
            Print("OCO: breakeven lock. ticket=", m_trade.position_ticket,
                  " entry=", DoubleToString(m_trade.entry, _Digits),
                  " sl -> ", DoubleToString(be, _Digits));
         }
         else if(m_trade.current_sl > 0.0)
         {
            // already at breakeven or better - nothing to send
            m_trade.be_locked = true;
         }
      }

      double cand = 0.0;
      if(m_trade.type == POSITION_TYPE_BUY)
      {
         cand = m_trade.peak - dist * pip;
         cand = MathMin(cand, bid - minstop);
         if(cur_sl == 0.0 || cand > cur_sl + m_cfg.trail_step_pips * pip)
         {
            if(ModifySL(cand)) m_trade.current_sl = cand;
         }
      }
      else
      {
         cand = m_trade.lowest + dist * pip;
         cand = MathMax(cand, ask + minstop);
         if(cur_sl == 0.0 || cand < cur_sl - m_cfg.trail_step_pips * pip)
         {
            if(ModifySL(cand)) m_trade.current_sl = cand;
         }
      }
   }

   void RecordClose(ulong deal)
   {
      double exit_price = HistoryDealGetDouble(deal, DEAL_PRICE);
      double profit     = HistoryDealGetDouble(deal, DEAL_PROFIT);
      double commission = HistoryDealGetDouble(deal, DEAL_COMMISSION);
      double swap_v     = HistoryDealGetDouble(deal, DEAL_SWAP);
      double volume     = HistoryDealGetDouble(deal, DEAL_VOLUME);
      datetime dtime    = (datetime)HistoryDealGetInteger(deal, DEAL_TIME);

      OcoClosedRecord rec;
      rec.ticket     = m_trade.position_ticket;
      rec.direction  = (m_trade.type == POSITION_TYPE_BUY) ? "BUY" : "SELL";
      rec.entry      = m_trade.entry;
      rec.initial_sl = m_trade.initial_sl;
      rec.final_sl   = m_trade.current_sl;
      rec.peak       = (m_trade.type == POSITION_TYPE_BUY) ? m_trade.peak : m_trade.lowest;
      rec.exit_price = exit_price;
      rec.reason     = ExitReasonText(deal);
      rec.lots       = (volume > 0.0) ? volume : m_trade.lots;
      rec.profit     = profit + commission + swap_v;
      rec.opened_at  = m_trade.opened_at;
      rec.closed_at  = dtime;
      rec.bars_held  = (int)(((long)dtime - (long)m_trade.opened_at) / 60);

      AppendClosed(rec);
      WriteCsv(rec);

      m_trade.active    = false;
      m_state           = m_fault ? OCO_ERROR : OCO_CLOSED;
      m_cooldown_until  = (datetime)((long)TimeCurrent() + (long)m_cfg.cooldown_bars * 60);
      m_pending_exit    = "";

      m_group           = "";
   }

   string ExitReasonText(ulong deal)
   {
      long reason = HistoryDealGetInteger(deal, DEAL_REASON);
      if(reason == DEAL_REASON_SL) return "SL";
      if(reason == DEAL_REASON_TP) return "TP";
      if(m_pending_exit != "") return m_pending_exit;
      return "MANUAL";
   }

   //------------------------------------------------------------------
   // order operations
   //------------------------------------------------------------------
   // Transient broker rejections (market closed at a session boundary,
   // requote, price moved, brief disconnect) must NOT latch a fault.
   bool IsRetryableRetcode(uint rc)
   {
      switch(rc)
      {
         case TRADE_RETCODE_REQUOTE:           // 10004
         case TRADE_RETCODE_REJECT:            // 10006
         case TRADE_RETCODE_TIMEOUT:           // 10012
         case TRADE_RETCODE_INVALID_PRICE:     // 10015  price moved during placement
         case TRADE_RETCODE_INVALID_STOPS:     // 10016  stops too close to market
         case TRADE_RETCODE_TRADE_DISABLED:    // 10017
         case TRADE_RETCODE_MARKET_CLOSED:     // 10018
         case TRADE_RETCODE_PRICE_CHANGED:     // 10020
         case TRADE_RETCODE_PRICE_OFF:         // 10021
         case TRADE_RETCODE_CONNECTION:        // 10031
         case TRADE_RETCODE_TOO_MANY_REQUESTS: // 10033
            return true;
      }
      return false;
   }

   ulong PlacePending(ENUM_ORDER_TYPE type, double price, double sl, double tp, string comment)
   {
      m_last_retryable = false;
      // Skyriss XAUUSD.c advertises FILLING_MODE = 1 (FOK) only. Placing RETURN
      // first wastes a round trip and returns 10030 INVALID_FILL. MQL5 has no
      // SYMBOL_FILLING_RETURN constant - RETURN is the fallback used when the
      // broker advertises neither FOK nor IOC.
      long fmode = SymbolInfoInteger(_Symbol, SYMBOL_FILLING_MODE);
      ENUM_ORDER_TYPE_FILLING fills[3];
      int nfills = 0;
      if((int)(fmode & SYMBOL_FILLING_FOK) != 0) fills[nfills++] = ORDER_FILLING_FOK;
      if((int)(fmode & SYMBOL_FILLING_IOC) != 0) fills[nfills++] = ORDER_FILLING_IOC;
      if(nfills == 0)                            fills[nfills++] = ORDER_FILLING_RETURN;

      for(int i = 0; i < nfills; i++)
      {
         MqlTradeRequest req;
         MqlTradeResult  res;
         ZeroMemory(req);
         ZeroMemory(res);

         req.action       = TRADE_ACTION_PENDING;
         req.symbol       = _Symbol;
         req.volume       = NormalizeVolume(m_cfg.lots);
         req.type         = type;
         req.price        = NormalizeDouble(price, _Digits);
         req.sl           = (sl > 0.0) ? NormalizeDouble(sl, _Digits) : 0.0;
         req.tp           = (tp > 0.0) ? NormalizeDouble(tp, _Digits) : 0.0;
         req.deviation    = 20;
         req.magic        = (ulong)m_cfg.magic;
         req.comment      = comment;
         req.type_time    = ORDER_TIME_GTC;
         req.expiration   = 0;
         req.type_filling = fills[i];

         bool ok = OrderSend(req, res);
         if(ok && (res.retcode == TRADE_RETCODE_DONE || res.retcode == TRADE_RETCODE_PLACED))
            return res.order;

         if(res.retcode == TRADE_RETCODE_INVALID_FILL)
            continue;

         m_last_error = "pending " + IntegerToString((long)res.retcode) + ": " + res.comment;
         m_last_retryable = IsRetryableRetcode(res.retcode);
         return 0;
      }
      return 0;
   }

   bool CancelOrder(ulong ticket)
   {
      if(ticket == 0) return false;
      MqlTradeRequest req;
      MqlTradeResult  res;
      ZeroMemory(req);
      ZeroMemory(res);
      req.action = TRADE_ACTION_REMOVE;
      req.order  = ticket;
      bool ok = OrderSend(req, res);
      // 10013 means the order is already gone (filled or cancelled elsewhere).
      // That is the normal outcome when the sibling fills first, not an error.
      if(res.retcode == TRADE_RETCODE_INVALID)
         return !OrderSelect(ticket);
      if(!ok || (res.retcode != TRADE_RETCODE_DONE && res.retcode != TRADE_RETCODE_PLACED))
         Print("OCO: cancel failed ticket=", ticket, " retcode=", res.retcode, " error=", GetLastError(), " ", res.comment);
      return !OrderSelect(ticket);
   }

   bool ModifySL(double sl)
   {
      if(!PositionSelectByTicket(m_trade.position_ticket)) return false;
      MqlTradeRequest req;
      MqlTradeResult  res;
      ZeroMemory(req);
      ZeroMemory(res);
      req.action   = TRADE_ACTION_SLTP;
      req.symbol   = _Symbol;
      req.position = m_trade.position_ticket;
      req.sl       = NormalizeDouble(sl, _Digits);
      req.tp       = PositionGetDouble(POSITION_TP);
      req.magic    = (ulong)m_cfg.magic;

      bool ok = OrderSend(req, res);
      if(!ok || res.retcode != TRADE_RETCODE_DONE)
      {
         m_last_error = "SL modification failed: retcode=" + IntegerToString((long)res.retcode) + " " + res.comment;
         Print("OCO: ", m_last_error, " ticket=", m_trade.position_ticket, " requested=", req.sl, " error=", GetLastError());
         return false;
      }
      if(!PositionSelectByTicket(m_trade.position_ticket) ||
         MathAbs(PositionGetDouble(POSITION_SL) - req.sl) > _Point * 0.5)
      {
         m_last_error = "SL modification not yet confirmed in position state";
         Print("OCO: ", m_last_error, " ticket=", m_trade.position_ticket);
         return false;
      }
      return true;
   }

   bool CloseVolume(double volume, string comment)
   {
      if(!PositionSelectByTicket(m_trade.position_ticket)) return false;

      ENUM_POSITION_TYPE ptype = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
      double pos_lots = PositionGetDouble(POSITION_VOLUME);
      volume = NormalizeVolume(MathMin(volume, pos_lots));
      if(volume <= 0.0) return false;

      MqlTick tick;
      if(!SymbolInfoTick(_Symbol, tick)) return false;

      // Same rule as PlacePending: only try fill modes the symbol advertises.
      // XAUUSD.c on Skyriss is FOK-only, so IOC would always be rejected.
      long cfmode = SymbolInfoInteger(_Symbol, SYMBOL_FILLING_MODE);
      ENUM_ORDER_TYPE_FILLING fills[3];
      int cn = 0;
      if((int)(cfmode & SYMBOL_FILLING_FOK) != 0) fills[cn++] = ORDER_FILLING_FOK;
      if((int)(cfmode & SYMBOL_FILLING_IOC) != 0) fills[cn++] = ORDER_FILLING_IOC;
      if(cn == 0)                                 fills[cn++] = ORDER_FILLING_RETURN;
      for(int i = 0; i < cn; i++)
      {
         MqlTradeRequest req;
         MqlTradeResult  res;
         ZeroMemory(req);
         ZeroMemory(res);

         req.action       = TRADE_ACTION_DEAL;
         req.symbol       = _Symbol;
         req.position     = m_trade.position_ticket;
         req.volume       = volume;
         req.type         = (ptype == POSITION_TYPE_BUY) ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
         req.price        = (ptype == POSITION_TYPE_BUY) ? tick.bid : tick.ask;
         req.deviation    = 20;
         req.magic        = (ulong)m_cfg.magic;
         req.comment      = comment;
         req.type_time    = ORDER_TIME_GTC;
         req.type_filling = fills[i];

         bool ok = OrderSend(req, res);
         if(ok && (res.retcode == TRADE_RETCODE_DONE || res.retcode == TRADE_RETCODE_PLACED))
            return true;

         if(res.retcode == TRADE_RETCODE_INVALID_FILL)
            continue;

         m_last_error = "close " + IntegerToString((long)res.retcode) + ": " + res.comment;
         return false;
      }
      return false;
   }

   //------------------------------------------------------------------
   // indicators / market helpers
   //------------------------------------------------------------------
   double BufferValue(int handle, int shift)
   {
      double b[];
      ArraySetAsSeries(b, true);
      if(handle == INVALID_HANDLE) return 0.0;
      if(CopyBuffer(handle, 0, shift, 1, b) != 1) return 0.0;
      return b[0];
   }

   void UpdateIndicators()
   {
      m_atr = BufferValue(m_atr_handle, 1);
      m_atr_pips = (m_pip > 0.0) ? (m_atr / m_pip) : 0.0;
   }

   void RecreateIndicators()
   {
      if(m_atr_handle      != INVALID_HANDLE) IndicatorRelease(m_atr_handle);
      if(m_ema_fast_handle != INVALID_HANDLE) IndicatorRelease(m_ema_fast_handle);
      if(m_ema_slow_handle != INVALID_HANDLE) IndicatorRelease(m_ema_slow_handle);

      m_atr_handle      = iATR(_Symbol, PERIOD_M1, (m_cfg.atr_period > 0 ? m_cfg.atr_period : 14));
      m_ema_fast_handle = iMA(_Symbol, PERIOD_M1, m_cfg.ema_fast, 0, MODE_EMA, PRICE_CLOSE);
      m_ema_slow_handle = iMA(_Symbol, PERIOD_M1, m_cfg.ema_slow, 0, MODE_EMA, PRICE_CLOSE);
   }

   double Bid() { return SymbolInfoDouble(_Symbol, SYMBOL_BID); }
   double Ask() { return SymbolInfoDouble(_Symbol, SYMBOL_ASK); }

   double MinStopDistance()
   {
      long pts = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
      return (double)pts * _Point;
   }

   double NormalizeVolume(double v)
   {
      double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
      double vmax = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
      double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
      if(step <= 0.0) step = 0.01;
      v = MathMax(vmin, MathMin(vmax, v));
      v = MathFloor(v / step + 0.0000001) * step;
      return NormalizeDouble(v, 3);
   }

   //------------------------------------------------------------------
   // restart
   //------------------------------------------------------------------
   void Rehydrate()
   {
      // Never extend a pre-restart order's life or assume its sibling is gone.
      int pending = CountPending();
      ReconcilePositions();
      if(pending > 0)
      {
         m_cancel_required = true;
         CancelAllPending();
         Print("OCO: restart recovery requested removal of ", pending, " existing pending orders");
      }
      if(m_trade.active && !m_fault) m_state = OCO_ACTIVE;
      else if(!m_fault) m_state = m_enabled ? OCO_WAITING : OCO_DISARMED;
   }


   //------------------------------------------------------------------
   // CSV
   //------------------------------------------------------------------
   void OpenCsv()
   {
      // Tester files belong to the isolated tester agent, never the shared live folder.
      int flags = FILE_CSV|FILE_ANSI;
      if(!MQLInfoInteger(MQL_TESTER)) flags |= FILE_COMMON;
      m_csv = FileOpen("oco_trades.csv", FILE_READ|FILE_WRITE|flags, ',');
      if(m_csv == INVALID_HANDLE)
         m_csv = FileOpen("oco_trades.csv", FILE_WRITE|flags, ',');

      if(m_csv == INVALID_HANDLE) return;

      FileSeek(m_csv, 0, SEEK_END);
      if(FileTell(m_csv) == 0)
         FileWrite(m_csv, "ticket", "direction", "entry", "initial_sl", "final_sl",
                   "peak", "exit_price", "reason", "lots", "profit",
                   "opened_at", "closed_at", "bars_held");
      FileFlush(m_csv);
   }

   void WriteCsv(const OcoClosedRecord &r)
   {
      if(m_csv == INVALID_HANDLE) return;
      FileWrite(m_csv,
                (long)r.ticket, r.direction, r.entry, r.initial_sl, r.final_sl,
                r.peak, r.exit_price, r.reason, r.lots, r.profit,
                TimeToString(r.opened_at,  TIME_DATE|TIME_SECONDS),
                TimeToString(r.closed_at,  TIME_DATE|TIME_SECONDS),
                r.bars_held);
      FileFlush(m_csv);
   }

   void AppendClosed(const OcoClosedRecord &rec)
   {
      int n = ArraySize(m_closed);
      if(n >= 200)
      {
         for(int i = 1; i < n; i++)
            m_closed[i - 1] = m_closed[i];
         m_closed[n - 1] = rec;
         return;
      }
      ArrayResize(m_closed, n + 1);
      m_closed[n] = rec;
   }

   //------------------------------------------------------------------
   // JSON helpers
   //------------------------------------------------------------------
   string TradeJson()
   {
      if(!m_trade.active) return "null";

      double cur = 0.0;
      if(PositionSelectByTicket(m_trade.position_ticket))
         cur = PositionGetDouble(POSITION_PRICE_CURRENT);

      string s = "{";
      s += JInt("ticket", (long)m_trade.position_ticket) + ",";
      s += JStr("direction", (m_trade.type == POSITION_TYPE_BUY) ? "BUY" : "SELL") + ",";
      s += JNum("entry", m_trade.entry, _Digits) + ",";
      s += JNum("initial_sl", m_trade.initial_sl, _Digits) + ",";
      s += JNum("current_sl", m_trade.current_sl, _Digits) + ",";
      s += JNum("peak", m_trade.peak, _Digits) + ",";
      s += JNum("lowest", m_trade.lowest, _Digits) + ",";
      s += JNum("lots", m_trade.lots, 2) + ",";
      s += JNum("current_price", cur, _Digits) + ",";
      s += JBool("partial_done", m_trade.partial_done) + ",";
      s += JInt("bars_since_peak", m_trade.bars_since_peak) + ",";
      s += JStr("opened_at", TimeToString(m_trade.opened_at, TIME_DATE|TIME_SECONDS));
      s += "}";
      return s;
   }

   string OrderTypeText(ENUM_ORDER_TYPE t)
   {
      if(t == ORDER_TYPE_BUY_STOP)  return "BUY_STOP";
      if(t == ORDER_TYPE_SELL_STOP) return "SELL_STOP";
      if(t == ORDER_TYPE_BUY_LIMIT) return "BUY_LIMIT";
      if(t == ORDER_TYPE_SELL_LIMIT)return "SELL_LIMIT";
      if(t == ORDER_TYPE_BUY)       return "BUY";
      if(t == ORDER_TYPE_SELL)      return "SELL";
      return "UNKNOWN";
   }

   string JsonField(string json, string key)
   {
      string search = "\"" + key + "\"";
      int pos = StringFind(json, search);
      if(pos < 0) return "";

      int colon = StringFind(json, ":", pos + StringLen(search));
      if(colon < 0) return "";

      int val_start = colon + 1;
      while(val_start < StringLen(json) &&
            (StringGetCharacter(json, val_start) == ' ' ||
             StringGetCharacter(json, val_start) == '\t'))
         val_start++;

      if(StringGetCharacter(json, val_start) == '"')
      {
         val_start++;
         int end = val_start;
         while(end < StringLen(json))
         {
            ushort c = StringGetCharacter(json, end);
            if(c == '"' && (end == 0 || StringGetCharacter(json, end - 1) != '\\'))
               break;
            end++;
         }
         return StringSubstr(json, val_start, end - val_start);
      }

      int end = val_start;
      while(end < StringLen(json))
      {
         ushort c = StringGetCharacter(json, end);
         if(c == ',' || c == '}' || c == ' ' || c == '\r' || c == '\n')
            break;
         end++;
      }
      return StringSubstr(json, val_start, end - val_start);
   }

   bool JsonBoolValue(string v)
   {
      StringToLower(v);
      return (v == "true" || v == "1");
   }

   string JStr(string k, string v)
   {
      StringReplace(v, "\\", "\\\\");
      StringReplace(v, "\"", "\\\"");
      return "\"" + k + "\":\"" + v + "\"";
   }

   string JNum(string k, double v, int d)
   {
      return "\"" + k + "\":" + DoubleToString(v, d);
   }

   string JInt(string k, long v)
   {
      return "\"" + k + "\":" + IntegerToString(v);
   }

   string JBool(string k, bool v)
   {
      return "\"" + k + "\":" + (v ? "true" : "false");
   }
};

#endif // __OCO_STRATEGY_MQH__
