//+------------------------------------------------------------------+
//| OCO_Strategy.mq5                                                 |
//| OCO Dual-Stop Breakout + Trailing SL                             |
//|                                                                  |
//| SKYRISS SECURITIES BUILD                                         |
//|   Broker:  SkyrissSecurities-Trade                               |
//|   Symbol:  XAUUSD.c   (cent account, '.c' = cent suffix)          |
//|   Account: currency CNT - 1 oz contract, so money values are     |
//|            100x smaller than a standard 100 oz account           |
//|   Point:   0.01   Contract: 1 oz   Tick value: 1.0 CNT           |
//|   Fill:    FOK only (filling_mode 1)                             |
//|   Stops:   stops_level = 5 points (non-zero - the EA clamps)      |
//|   Lots:    0.01 - 20.0, step 0.01                                |
//|   Raw spread: $0.17-0.23, median $0.20                           |
//|                                                                  |
//| Deltas vs experts/xm:                                            |
//|   * fill-mode list is built from SYMBOL_FILLING_MODE instead of  |
//|     a hardcoded RETURN/FOK/IOC order - FOK-only brokers rejected |
//|     RETURN with 10030 INVALID_FILL                               |
//|                                                                  |
//| Compile: MetaEditor64.exe /compile:"...\skyriss\OCO_Strategy.mq5" |
//+------------------------------------------------------------------+
#property copyright "MT5 Platform"
#property version   "1.00"
#property strict
#property description "OCO dual-stop breakout + trailing SL (M1) - Skyriss cent build"

#include "oco/OcoTypes.mqh"
#include "oco/OcoConfig.mqh"
#include "oco/OcoStrategy.mqh"
#include "oco/BridgeServer.mqh"

//--- control --------------------------------------------------------
input bool             InpEnabled            = false;     // Explicit enable required
input int              InpPort               = 8002;      // HTTP control port (live only)
input bool             InpLoadSavedConfig    = true;      // Startup: prefer oco_config.ini over inputs

//--- core -----------------------------------------------------------
input long             InpMagic              = 234100;    // Magic number
input double           InpLots               = 0.01;      // Lot size
input int              InpPipPoints          = 1;        // One strategy unit = one broker point

//--- entry ----------------------------------------------------------
input ENUM_OCO_REF     InpReferenceMethod    = OCO_REF_CURRENT_OPEN;
input int              InpMidpointBars       = 20;
input double           InpDistancePips       = 10.0;      // Stop distance from reference
input double           InpInitialSlPips      = 80.0;      // Initial SL

//--- trailing -------------------------------------------------------
input double           InpTrailActivationPips = 20.0;     // Profit before trail starts
input double           InpTrailDistancePips   = 30.0;     // Gap behind peak
input double           InpTrailStepPips       = 5.0;      // Minimum SL improvement
input bool             InpUseAtrTrail         = false;
input double           InpTrailAtrMultiplier  = 1.5;
input int              InpAtrPeriod           = 14;
input int              InpTrailTightenAfterBars = 0;
input double           InpTrailTightenStepPips  = 0.0;
input double           InpTrailMinDistancePips  = 0.0;
input bool             InpTrailLockBreakeven   = true;    // First trail step moves SL to entry

//--- exits ----------------------------------------------------------
input double           InpHardTpPips         = 0.0;
input double           InpPartialTpPips      = 0.0;
input double           InpPartialClosePct    = 50.0;
input int              InpMaxHoldingBars     = 0;
input int              InpPendingExpiryBars  = 1;

//--- cycle / filters ------------------------------------------------
input int              InpCooldownBars       = 0;
input bool             InpArmOnClose        = false;   // Re-arm immediately when a trade closes
input int              InpMaxCyclesPerBar   = 3;       // Arm-on-close cap per bar (0 = off)
input ENUM_OCO_SESSION InpSessionFilter      = OCO_SESS_ALL;
input bool             InpTrendFilter        = false;
input int              InpEmaFast            = 8;
input int              InpEmaSlow            = 21;
input double           InpMinAtrPips         = 0.0;
input int              InpMaxSpreadPoints    = 0;

//--- optimization (tester only) -------------------------------------
input int              MinTradesPerPass      = 20;      // Reject passes with fewer trades

COcoStrategy  g_strategy;
CBridgeServer g_server;
StrategyConfig g_config;

//+------------------------------------------------------------------+
void ApplyInputs(StrategyConfig &cfg)
{
   cfg.magic                   = InpMagic;
   cfg.lots                    = InpLots;
   cfg.pip_points              = InpPipPoints;
   cfg.reference_method        = InpReferenceMethod;
   cfg.midpoint_bars           = InpMidpointBars;
   cfg.distance_pips           = InpDistancePips;
   cfg.initial_sl_pips         = InpInitialSlPips;
   cfg.trail_activation_pips   = InpTrailActivationPips;
   cfg.trail_distance_pips     = InpTrailDistancePips;
   cfg.trail_step_pips         = InpTrailStepPips;
   cfg.use_atr_trail           = InpUseAtrTrail;
   cfg.trail_atr_multiplier    = InpTrailAtrMultiplier;
   cfg.atr_period              = InpAtrPeriod;
   cfg.trail_tighten_after_bars= InpTrailTightenAfterBars;
   cfg.trail_tighten_step_pips = InpTrailTightenStepPips;
   cfg.trail_min_distance_pips = InpTrailMinDistancePips;
   cfg.trail_lock_breakeven    = InpTrailLockBreakeven;
   cfg.hard_tp_pips            = InpHardTpPips;
   cfg.partial_tp_pips         = InpPartialTpPips;
   cfg.partial_close_pct       = InpPartialClosePct;
   cfg.max_holding_bars        = InpMaxHoldingBars;
   cfg.pending_expiry_bars     = InpPendingExpiryBars;
   cfg.cooldown_bars           = InpCooldownBars;
   cfg.arm_on_close            = InpArmOnClose;
   cfg.max_cycles_per_bar      = InpMaxCyclesPerBar;
   cfg.session_filter          = InpSessionFilter;
   cfg.trend_filter            = InpTrendFilter;
   cfg.ema_fast                = InpEmaFast;
   cfg.ema_slow                = InpEmaSlow;
   cfg.min_atr_pips            = InpMinAtrPips;
   cfg.max_spread_points       = InpMaxSpreadPoints;
}

//+------------------------------------------------------------------+
int OnInit()
{
   g_config.SetDefaults();
   ApplyInputs(g_config);

   // The dashboard persists every change to FILE_COMMON\oco_config.ini, so that
   // file is the source of truth for live parameters. Inputs only seed a fresh
   // install (or a deliberate reset). Set InpLoadSavedConfig=false to force the
   // inputs to win. The tester never loads it: inputs there are the optimizer.
   if(InpLoadSavedConfig && !MQLInfoInteger(MQL_TESTER))
   {
      StrategyConfig saved;
      saved.SetDefaults();
      if(saved.Load())
      {
         string load_err = "";
         if(!saved.Validate(load_err))
         {
            Print("OCO: oco_config.ini rejected (", load_err, "); using EA inputs");
         }
         else if(saved.pip_points != g_config.pip_points)
         {
            // pip_points is a unit definition, not a strategy setting, and is not
            // exposed on the dashboard. A mismatch means the file was written
            // under different units, so every distance in it would be wrong.
            Print("OCO: oco_config.ini has pip_points=", saved.pip_points,
                  " but inputs say ", g_config.pip_points, "; using EA inputs");
         }
         else
         {
            saved.magic = InpMagic;   // ownership must match the running EA
            g_config = saved;
            Print("OCO: loaded persisted config from oco_config.ini");
         }
      }
      else
      {
         Print("OCO: no oco_config.ini yet; seeding from EA inputs");
      }
   }
   else
   {
      Print("OCO: startup uses EA inputs (persisted config not loaded)");
   }

   string err = "";
   if(!g_config.Validate(err))
   {
      Print("OCO: invalid config: ", err);
      return INIT_PARAMETERS_INCORRECT;
   }

   if(!g_strategy.Init(g_config, InpEnabled))
   {
      Print("OCO: strategy init failed: ", g_strategy.LastError());
      return INIT_FAILED;
   }

   g_server.SetStrategy(GetPointer(g_strategy));

   if(!MQLInfoInteger(MQL_TESTER))
   {
      if(!g_server.Start(InpPort))
      {
         Print("OCO: HTTP server failed to start on port ", InpPort);
         return INIT_FAILED;
      }
      EventSetMillisecondTimer(100);
   }

   Print("OCO ready. tester=", (bool)MQLInfoInteger(MQL_TESTER),
         " symbol=", _Symbol,
         " magic=", g_config.magic,
         " pip_points=", g_config.pip_points,
         " point=", DoubleToString(_Point, _Digits),
         " entry_price_distance=", DoubleToString(g_config.distance_pips * g_config.Pip(), _Digits),
         " enabled=", InpEnabled);
   return INIT_SUCCEEDED;
}

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   if(MQLInfoInteger(MQL_TESTER) && MQLInfoInteger(MQL_OPTIMIZATION))
      g_strategy.AppendOptimizationCsv();

   g_strategy.Deinit();
   if(!MQLInfoInteger(MQL_TESTER)) g_server.Stop();
   EventKillTimer();
}

//+------------------------------------------------------------------+
void OnTick()
{
   g_strategy.OnTick();
}

//+------------------------------------------------------------------+
void OnTimer()
{
   if(!MQLInfoInteger(MQL_TESTER))
   {
      g_server.Poll();
      g_strategy.Service();
   }
}

//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   g_strategy.OnTradeTransaction(trans, request, result);
}

//+------------------------------------------------------------------+
// Optimization hooks — used only by the Strategy Tester.
//   * OnTester()      : pass score (profit factor, 0 when too few trades)
//   * OnDeinit() also writes one row per pass to oco_opt.csv so a sweep
//     can read params + metrics without parsing the tester report.
//+------------------------------------------------------------------+
double OnTester()
{
   if(!MQLInfoInteger(MQL_TESTER))
      return 0.0;

   int trades = g_strategy.ClosedCount();
   if(trades < MinTradesPerPass)
      return 0.0;

   return g_strategy.ScoreProfitFactor();
}
//+------------------------------------------------------------------+
