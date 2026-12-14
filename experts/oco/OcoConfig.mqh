//+------------------------------------------------------------------+
//| OcoConfig.mqh — runtime strategy configuration                    |
//| Persisted as key=value in FILE_COMMON\oco_config.ini              |
//+------------------------------------------------------------------+
#ifndef __OCO_CONFIG_MQH__
#define __OCO_CONFIG_MQH__

#include "OcoTypes.mqh"

struct StrategyConfig
{
   long               magic;                  // order magic number
   double             lots;
   int                pip_points;             // one strategy unit = N broker points

   // entry
   ENUM_OCO_REF       reference_method;
   int                midpoint_bars;
   double             distance_pips;
   double             initial_sl_pips;      // provisional stop, at order placement
   double             sl_from_fill_pips;    // final stop distance from the ACTUAL fill

   // trailing
   double             trail_activation_pips;
   double             trail_distance_pips;
   double             trail_step_pips;
   bool               use_atr_trail;
   double             trail_atr_multiplier;
   int                atr_period;
   int                trail_tighten_after_bars;
   double             trail_tighten_step_pips;
   double             trail_min_distance_pips;

   // exits
   double             hard_tp_pips;
   double             partial_tp_pips;
   double             partial_close_pct;
   int                max_holding_bars;
   int                pending_expiry_bars;

   // cycle control
   int                cooldown_bars;
   bool               arm_on_close;        // re-arm immediately when a trade closes
   int                max_cycles_per_bar;  // safety cap for arm_on_close (0 = unlimited)
   ENUM_OCO_SESSION   session_filter;
   bool               trend_filter;
   int                ema_fast;
   int                ema_slow;
   double             min_atr_pips;
   int                max_spread_points;

   void SetDefaults()
   {
      magic                  = 234100;
      lots                   = 0.01;
      pip_points             = 1;

      reference_method       = OCO_REF_CURRENT_OPEN;
      midpoint_bars          = 20;
      distance_pips          = 10.0;
      initial_sl_pips        = 80.0;
      sl_from_fill_pips      = 7.0;

      trail_activation_pips  = 20.0;
      trail_distance_pips    = 30.0;
      trail_step_pips        = 5.0;
      use_atr_trail          = false;
      trail_atr_multiplier   = 1.5;
      atr_period             = 14;
      trail_tighten_after_bars = 0;
      trail_tighten_step_pips  = 0.0;
      trail_min_distance_pips  = 0.0;

      hard_tp_pips           = 0.0;
      partial_tp_pips        = 0.0;
      partial_close_pct      = 50.0;
      max_holding_bars       = 0;
      pending_expiry_bars    = 1;

      cooldown_bars          = 0;
      arm_on_close           = false;
      max_cycles_per_bar     = 10;
      session_filter         = OCO_SESS_ALL;
      trend_filter           = false;
      ema_fast               = 8;
      ema_slow               = 21;
      min_atr_pips           = 0.0;
      max_spread_points      = 0;
   }

   double Pip() const { return (double)pip_points * _Point; }

   bool Validate(string &err)
   {
      err = "";
      if(magic <= 0)                 { err = "magic must be > 0"; return false; }
      if(lots <= 0)                  { err = "lots must be > 0"; return false; }
      if(pip_points <= 0)            { err = "pip_points must be > 0"; return false; }
      if(reference_method < OCO_REF_LAST_CLOSE || reference_method > OCO_REF_LIVE_MID)
                                     { err = "invalid reference_method"; return false; }
      if(distance_pips <= 0)         { err = "distance_pips must be > 0"; return false; }
      if(initial_sl_pips <= 0)       { err = "initial_sl_pips must be > 0"; return false; }
      // 0 disables the re-anchor and keeps the provisional stop.
      if(sl_from_fill_pips < 0)      { err = "sl_from_fill_pips must be >= 0"; return false; }
      if(trail_activation_pips < 0)  { err = "trail_activation_pips must be >= 0"; return false; }
      if(trail_distance_pips <= 0)   { err = "trail_distance_pips must be > 0"; return false; }
      if(trail_step_pips < 0)        { err = "trail_step_pips must be >= 0"; return false; }
      if(atr_period <= 0)            { err = "atr_period must be > 0"; return false; }
      if(trail_atr_multiplier <= 0)  { err = "trail_atr_multiplier must be > 0"; return false; }
      if(trail_min_distance_pips < 0){ err = "trail_min_distance_pips must be >= 0"; return false; }
      if(hard_tp_pips < 0)           { err = "hard_tp_pips must be >= 0"; return false; }
      if(partial_tp_pips < 0)        { err = "partial_tp_pips must be >= 0"; return false; }
      if(partial_close_pct <= 0 || partial_close_pct > 100)
                                     { err = "partial_close_pct must be in (0,100]"; return false; }
      if(max_holding_bars < 0)       { err = "max_holding_bars must be >= 0"; return false; }
      // 0 = the pending pair never expires; it stays until filled or cancelled.
      if(pending_expiry_bars < 0)    { err = "pending_expiry_bars must be >= 0"; return false; }
      if(cooldown_bars < 0)          { err = "cooldown_bars must be >= 0"; return false; }
      if(max_cycles_per_bar < 0)     { err = "max_cycles_per_bar must be >= 0"; return false; }
      if(ema_fast <= 0 || ema_slow <= 0 || ema_fast >= ema_slow)
                                     { err = "ema_fast must be > 0 and < ema_slow"; return false; }
      if(min_atr_pips < 0)           { err = "min_atr_pips must be >= 0"; return false; }
      if(max_spread_points < 0)      { err = "max_spread_points must be >= 0"; return false; }
      if(midpoint_bars <= 1)         { err = "midpoint_bars must be > 1"; return false; }
      return true;
   }

   //--- persistence -------------------------------------------------

   bool Load()
   {
      int h = FileOpen("oco_config.ini", FILE_READ|FILE_TXT|FILE_ANSI|FILE_COMMON);
      if(h == INVALID_HANDLE)
         return false;

      while(!FileIsEnding(h))
      {
         string line = OcoTrim(FileReadString(h));
         if(line == "" || StringGetCharacter(line, 0) == '#')
            continue;
         string k, v;
         if(!OcoSplitKV(line, k, v))
            continue;
         ApplyKV(k, v);
      }
      FileClose(h);
      return true;
   }

   bool Save()
   {
      int h = FileOpen("oco_config.ini", FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_COMMON);
      if(h == INVALID_HANDLE)
         return false;

      WriteKV(h, "magic",                     IntegerToString(magic));
      WriteKV(h, "lots",                      DoubleToString(lots, 2));
      WriteKV(h, "pip_points",                IntegerToString(pip_points));
      WriteKV(h, "reference_method",          IntegerToString((int)reference_method));
      WriteKV(h, "midpoint_bars",             IntegerToString(midpoint_bars));
      WriteKV(h, "distance_pips",             DoubleToString(distance_pips, 2));
      WriteKV(h, "initial_sl_pips",           DoubleToString(initial_sl_pips, 2));
      WriteKV(h, "sl_from_fill_pips",         DoubleToString(sl_from_fill_pips, 2));
      WriteKV(h, "trail_activation_pips",     DoubleToString(trail_activation_pips, 2));
      WriteKV(h, "trail_distance_pips",       DoubleToString(trail_distance_pips, 2));
      WriteKV(h, "trail_step_pips",           DoubleToString(trail_step_pips, 2));
      WriteKV(h, "use_atr_trail",             use_atr_trail ? "1" : "0");
      WriteKV(h, "trail_atr_multiplier",      DoubleToString(trail_atr_multiplier, 3));
      WriteKV(h, "atr_period",                IntegerToString(atr_period));
      WriteKV(h, "trail_tighten_after_bars",  IntegerToString(trail_tighten_after_bars));
      WriteKV(h, "trail_tighten_step_pips",   DoubleToString(trail_tighten_step_pips, 2));
      WriteKV(h, "trail_min_distance_pips",   DoubleToString(trail_min_distance_pips, 2));
      WriteKV(h, "hard_tp_pips",              DoubleToString(hard_tp_pips, 2));
      WriteKV(h, "partial_tp_pips",           DoubleToString(partial_tp_pips, 2));
      WriteKV(h, "partial_close_pct",         DoubleToString(partial_close_pct, 2));
      WriteKV(h, "max_holding_bars",          IntegerToString(max_holding_bars));
      WriteKV(h, "pending_expiry_bars",       IntegerToString(pending_expiry_bars));
      WriteKV(h, "cooldown_bars",             IntegerToString(cooldown_bars));
      WriteKV(h, "arm_on_close",              IntegerToString(arm_on_close ? 1 : 0));
      WriteKV(h, "max_cycles_per_bar",        IntegerToString(max_cycles_per_bar));
      WriteKV(h, "session_filter",            IntegerToString((int)session_filter));
      WriteKV(h, "trend_filter",              trend_filter ? "1" : "0");
      WriteKV(h, "ema_fast",                  IntegerToString(ema_fast));
      WriteKV(h, "ema_slow",                  IntegerToString(ema_slow));
      WriteKV(h, "min_atr_pips",              DoubleToString(min_atr_pips, 2));
      WriteKV(h, "max_spread_points",         IntegerToString(max_spread_points));
      FileClose(h);
      return true;
   }

   void ApplyKV(string key, string value)
   {
      string k = key;
      StringToLower(k);

      if(k == "magic")                     magic = (long)StringToInteger(value);
      else if(k == "lots")                 lots = StringToDouble(value);
      else if(k == "pip_points")           pip_points = (int)StringToInteger(value);
      else if(k == "reference_method")     reference_method = (ENUM_OCO_REF)StringToInteger(value);
      else if(k == "midpoint_bars")        midpoint_bars = (int)StringToInteger(value);
      else if(k == "distance_pips")        distance_pips = StringToDouble(value);
      else if(k == "initial_sl_pips")      initial_sl_pips = StringToDouble(value);
      else if(k == "sl_from_fill_pips")    sl_from_fill_pips = StringToDouble(value);
      else if(k == "trail_activation_pips")trail_activation_pips = StringToDouble(value);
      else if(k == "trail_distance_pips")  trail_distance_pips = StringToDouble(value);
      else if(k == "trail_step_pips")      trail_step_pips = StringToDouble(value);
      else if(k == "use_atr_trail")        use_atr_trail = (StringToInteger(value) != 0);
      else if(k == "trail_atr_multiplier") trail_atr_multiplier = StringToDouble(value);
      else if(k == "atr_period")           atr_period = (int)StringToInteger(value);
      else if(k == "trail_tighten_after_bars") trail_tighten_after_bars = (int)StringToInteger(value);
      else if(k == "trail_tighten_step_pips")  trail_tighten_step_pips = StringToDouble(value);
      else if(k == "trail_min_distance_pips")  trail_min_distance_pips = StringToDouble(value);
      else if(k == "hard_tp_pips")         hard_tp_pips = StringToDouble(value);
      else if(k == "partial_tp_pips")      partial_tp_pips = StringToDouble(value);
      else if(k == "partial_close_pct")    partial_close_pct = StringToDouble(value);
      else if(k == "max_holding_bars")     max_holding_bars = (int)StringToInteger(value);
      else if(k == "pending_expiry_bars")  pending_expiry_bars = (int)StringToInteger(value);
      else if(k == "cooldown_bars")        cooldown_bars = (int)StringToInteger(value);
      else if(k == "arm_on_close")         arm_on_close = (StringToInteger(value) != 0);
      else if(k == "max_cycles_per_bar")   max_cycles_per_bar = (int)StringToInteger(value);
      else if(k == "session_filter")       session_filter = (ENUM_OCO_SESSION)StringToInteger(value);
      else if(k == "trend_filter")         trend_filter = (StringToInteger(value) != 0);
      else if(k == "ema_fast")             ema_fast = (int)StringToInteger(value);
      else if(k == "ema_slow")             ema_slow = (int)StringToInteger(value);
      else if(k == "min_atr_pips")         min_atr_pips = StringToDouble(value);
      else if(k == "max_spread_points")    max_spread_points = (int)StringToInteger(value);
   }

private:
   static string OcoTrim(string s)
   {
      StringTrimLeft(s);
      StringTrimRight(s);
      return s;
   }

   static bool OcoSplitKV(string line, string &k, string &v)
   {
      int p = StringFind(line, "=");
      if(p < 0)
         return false;
      k = OcoTrim(StringSubstr(line, 0, p));
      v = OcoTrim(StringSubstr(line, p + 1));
      return (k != "");
   }

   static void WriteKV(int h, string k, string v)
   {
      FileWriteString(h, k + "=" + v + "\r\n");
   }
};

#endif // __OCO_CONFIG_MQH__
