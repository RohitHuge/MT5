//+------------------------------------------------------------------+
//| XM_XAUUSD_EMA_RSI_Trailing_EA.mq5                                |
//| Starter Expert Advisor for MetaTrader 5.                         |
//| Strategy: EMA crossover + RSI confirmation; automatic trailing.  |
//| TEST ON DEMO FIRST. No strategy guarantees profits.               |
//+------------------------------------------------------------------+
#property strict
#property version   "1.00"
#property description "EMA crossover + RSI filter with SL/TP and trailing stop."

#include <Trade/Trade.mqh>
CTrade trade;

//---- Trading and signal settings
input string          InpTradeSymbol       = "";          // Blank = chart symbol
input ENUM_TIMEFRAMES InpSignalTimeframe   = PERIOD_M1;   // Signal timeframe
input int             InpFastEMA           = 9;
input int             InpSlowEMA           = 21;
input int             InpRSIPeriod         = 14;
input double          InpBuyRSIMin         = 50.0;        // Buy only if RSI >= this
input double          InpSellRSIMax        = 50.0;        // Sell only if RSI <= this

//---- Order and protection settings
input double          InpLots               = 0.01;
input int             InpStopLossPoints     = 500;        // Points, not pips
input int             InpTakeProfitPoints   = 1000;       // 0 = disabled
input int             InpTrailingStartPts   = 300;        // Start trailing after this profit
input int             InpTrailingDistance   = 200;        // SL distance from market
input int             InpTrailingStep       = 50;         // Minimum SL improvement
input int             InpMaxSpreadPoints    = 80;         // 0 = no spread filter
input int             InpMaxPositions       = 1;          // For this symbol + magic
input ulong           InpMagicNumber         = 21112026;
input int             InpDeviationPoints    = 30;

//---- Indicator handles and state
int fastHandle = INVALID_HANDLE;
int slowHandle = INVALID_HANDLE;
int rsiHandle  = INVALID_HANDLE;
datetime lastBarTime = 0;
string tradeSymbol;

//+------------------------------------------------------------------+
int OnInit()
{
   tradeSymbol = (InpTradeSymbol == "" ? _Symbol : InpTradeSymbol);

   if(InpFastEMA <= 0 || InpSlowEMA <= 0 || InpFastEMA >= InpSlowEMA ||
      InpRSIPeriod <= 0 || InpLots <= 0 || InpStopLossPoints <= 0 ||
      InpMaxPositions < 1)
   {
      Print("Invalid inputs. Check EMA periods, lot size, SL and max positions.");
      return INIT_PARAMETERS_INCORRECT;
   }

   if(!SymbolSelect(tradeSymbol, true))
   {
      Print("Could not select symbol: ", tradeSymbol);
      return INIT_FAILED;
   }

   fastHandle = iMA(tradeSymbol, InpSignalTimeframe, InpFastEMA, 0, MODE_EMA, PRICE_CLOSE);
   slowHandle = iMA(tradeSymbol, InpSignalTimeframe, InpSlowEMA, 0, MODE_EMA, PRICE_CLOSE);
   rsiHandle  = iRSI(tradeSymbol, InpSignalTimeframe, InpRSIPeriod, PRICE_CLOSE);

   if(fastHandle == INVALID_HANDLE || slowHandle == INVALID_HANDLE || rsiHandle == INVALID_HANDLE)
   {
      Print("Could not create indicator handles.");
      return INIT_FAILED;
   }

   trade.SetExpertMagicNumber(InpMagicNumber);
   trade.SetDeviationInPoints(InpDeviationPoints);
   trade.SetTypeFillingBySymbol(tradeSymbol);

   Print("EA ready on ", tradeSymbol, ". Attach to a DEMO chart first.");
   return INIT_SUCCEEDED;
}

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   if(fastHandle != INVALID_HANDLE) IndicatorRelease(fastHandle);
   if(slowHandle != INVALID_HANDLE) IndicatorRelease(slowHandle);
   if(rsiHandle  != INVALID_HANDLE) IndicatorRelease(rsiHandle);
}

//+------------------------------------------------------------------+
void OnTick()
{
   ManageTrailingStops();

   if(!IsNewBar()) return;
   if(!SpreadIsAcceptable()) return;
   if(CountOurPositions() >= InpMaxPositions) return;

   double fast[3], slow[3], rsi[3];
   ArraySetAsSeries(fast, true);
   ArraySetAsSeries(slow, true);
   ArraySetAsSeries(rsi, true);

   if(CopyBuffer(fastHandle, 0, 0, 3, fast) < 3) return;
   if(CopyBuffer(slowHandle, 0, 0, 3, slow) < 3) return;
   if(CopyBuffer(rsiHandle,  0, 0, 3, rsi)  < 3) return;

   // Use closed candles: index 1 is the latest closed bar; index 2 is prior.
   bool buySignal  = (fast[2] <= slow[2] && fast[1] > slow[1] && rsi[1] >= InpBuyRSIMin);
   bool sellSignal = (fast[2] >= slow[2] && fast[1] < slow[1] && rsi[1] <= InpSellRSIMax);

   if(buySignal)  OpenTrade(ORDER_TYPE_BUY);
   if(sellSignal) OpenTrade(ORDER_TYPE_SELL);
}

//+------------------------------------------------------------------+
bool IsNewBar()
{
   datetime currentBar = iTime(tradeSymbol, InpSignalTimeframe, 0);
   if(currentBar == 0) return false;
   if(currentBar == lastBarTime) return false;
   lastBarTime = currentBar;
   return true;
}

//+------------------------------------------------------------------+
bool SpreadIsAcceptable()
{
   if(InpMaxSpreadPoints <= 0) return true;
   double ask = SymbolInfoDouble(tradeSymbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(tradeSymbol, SYMBOL_BID);
   double point = SymbolInfoDouble(tradeSymbol, SYMBOL_POINT);
   if(point <= 0 || ask <= 0 || bid <= 0) return false;
   double spreadPoints = (ask - bid) / point;
   if(spreadPoints > InpMaxSpreadPoints)
   {
      Print("Spread filter blocked entry. Spread points: ", spreadPoints);
      return false;
   }
   return true;
}

//+------------------------------------------------------------------+
int CountOurPositions()
{
   int count = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) == tradeSymbol &&
         (ulong)PositionGetInteger(POSITION_MAGIC) == InpMagicNumber)
         count++;
   }
   return count;
}

//+------------------------------------------------------------------+
double NormalizeVolume(double volume)
{
   double minVol = SymbolInfoDouble(tradeSymbol, SYMBOL_VOLUME_MIN);
   double maxVol = SymbolInfoDouble(tradeSymbol, SYMBOL_VOLUME_MAX);
   double step   = SymbolInfoDouble(tradeSymbol, SYMBOL_VOLUME_STEP);
   if(step <= 0) return 0.0;
   volume = MathMax(minVol, MathMin(maxVol, volume));
   volume = MathFloor(volume / step) * step;
   int digits = 2;
   if(step == 1.0) digits = 0;
   else if(step == 0.1) digits = 1;
   else if(step == 0.001) digits = 3;
   return NormalizeDouble(volume, digits);
}

//+------------------------------------------------------------------+
void OpenTrade(ENUM_ORDER_TYPE orderType)
{
   double point = SymbolInfoDouble(tradeSymbol, SYMBOL_POINT);
   int digits = (int)SymbolInfoInteger(tradeSymbol, SYMBOL_DIGITS);
   double ask = SymbolInfoDouble(tradeSymbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(tradeSymbol, SYMBOL_BID);
   double volume = NormalizeVolume(InpLots);

   if(point <= 0 || volume <= 0 || ask <= 0 || bid <= 0) return;

   double sl = 0.0, tp = 0.0;
   bool isBuy = (orderType == ORDER_TYPE_BUY);
   double entry = (isBuy ? ask : bid);

   if(isBuy)
   {
      sl = NormalizeDouble(entry - InpStopLossPoints * point, digits);
      if(InpTakeProfitPoints > 0)
         tp = NormalizeDouble(entry + InpTakeProfitPoints * point, digits);
   }
   else
   {
      sl = NormalizeDouble(entry + InpStopLossPoints * point, digits);
      if(InpTakeProfitPoints > 0)
         tp = NormalizeDouble(entry - InpTakeProfitPoints * point, digits);
   }

   bool sent = false;
   if(isBuy)
      sent = trade.Buy(volume, tradeSymbol, 0.0, sl, tp, "EMA-RSI BUY");
   else
      sent = trade.Sell(volume, tradeSymbol, 0.0, sl, tp, "EMA-RSI SELL");

   if(!sent)
      Print("Order failed. Retcode: ", trade.ResultRetcode(), " - ", trade.ResultRetcodeDescription());
   else
      Print("Order request sent. Deal: ", trade.ResultDeal(), " | ", (isBuy ? "BUY" : "SELL"));
}

//+------------------------------------------------------------------+
void ManageTrailingStops()
{
   double point = SymbolInfoDouble(tradeSymbol, SYMBOL_POINT);
   int digits = (int)SymbolInfoInteger(tradeSymbol, SYMBOL_DIGITS);
   if(point <= 0 || InpTrailingStartPts <= 0 || InpTrailingDistance <= 0) return;

   double bid = SymbolInfoDouble(tradeSymbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(tradeSymbol, SYMBOL_ASK);

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != tradeSymbol) continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagicNumber) continue;

      long type = PositionGetInteger(POSITION_TYPE);
      double openPrice = PositionGetDouble(POSITION_PRICE_OPEN);
      double currentSL = PositionGetDouble(POSITION_SL);
      double currentTP = PositionGetDouble(POSITION_TP);

      if(type == POSITION_TYPE_BUY)
      {
         double profitPts = (bid - openPrice) / point;
         if(profitPts < InpTrailingStartPts) continue;
         double newSL = NormalizeDouble(bid - InpTrailingDistance * point, digits);
         if(currentSL == 0.0 || newSL > currentSL + InpTrailingStep * point)
         {
            if(!trade.PositionModify(ticket, newSL, currentTP))
               Print("Trailing modify failed for BUY. ", trade.ResultRetcodeDescription());
         }
      }
      else if(type == POSITION_TYPE_SELL)
      {
         double profitPts = (openPrice - ask) / point;
         if(profitPts < InpTrailingStartPts) continue;
         double newSL = NormalizeDouble(ask + InpTrailingDistance * point, digits);
         if(currentSL == 0.0 || newSL < currentSL - InpTrailingStep * point)
         {
            if(!trade.PositionModify(ticket, newSL, currentTP))
               Print("Trailing modify failed for SELL. ", trade.ResultRetcodeDescription());
         }
      }
   }
}
//+------------------------------------------------------------------+
