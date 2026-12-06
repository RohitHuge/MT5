//+------------------------------------------------------------------+
//| BridgeServer.mqh — lightweight HTTP server inside the terminal   |
//| Refactored from experts/MT5Bridge.mq5 into a reusable class.     |
//| Disabled in the Strategy Tester (no sockets needed there).       |
//+------------------------------------------------------------------+
#ifndef __OCO_BRIDGE_SERVER_MQH__
#define __OCO_BRIDGE_SERVER_MQH__

#include "OcoStrategy.mqh"

#import "ws2_32.dll"
   int    socket(int af, int type, int protocol);
   int    closesocket(int s);
   int    bind(int s, uchar &addr[], int namelen);
   int    listen(int s, int backlog);
   int    accept(int s, uchar &addr[], int &addrlen);
   int    recv(int s, uchar &buf[], int len, int flags);
   int    send(int s, uchar &buf[], int len, int flags);
   int    WSAStartup(ushort ver, uchar &data[]);
   int    WSACleanup();
   int    ioctlsocket(int s, uint cmd, uint &argp);
   int    setsockopt(int s, int level, int optname, uchar &optval[], int optlen);
   int    WSAGetLastError();
#import

#define OCO_AF_INET        2
#define OCO_SOCK_STREAM    1
#define OCO_IPPROTO_TCP    6
#define OCO_SOL_SOCKET     0xFFFF
#define OCO_SO_RCVTIMEO    0x1005
#define OCO_FIONBIO        0x8004667E
#define OCO_INVALID_SOCK   (-1)
#define OCO_WSAEWOULDBLOCK 10035

class CBridgeServer
{
private:
   int             m_server;
   int             m_port;
   COcoStrategy   *m_strategy;

public:
   CBridgeServer()
   {
      m_server   = OCO_INVALID_SOCK;
      m_port     = 8002;
      m_strategy = NULL;
   }

   void SetStrategy(COcoStrategy *s) { m_strategy = s; }

   bool Start(int port)
   {
      if(m_server != OCO_INVALID_SOCK) return true;
      m_port = port;

      uchar wsa[408];
      if(WSAStartup(0x0202, wsa) != 0)
         return false;

      m_server = socket(OCO_AF_INET, OCO_SOCK_STREAM, OCO_IPPROTO_TCP);
      if(m_server == OCO_INVALID_SOCK) return false;

      uint nonblock = 1;
      ioctlsocket(m_server, OCO_FIONBIO, nonblock);

      uchar addr[16];
      ArrayInitialize(addr, 0);
      addr[0] = 2;
      addr[1] = 0;
      addr[2] = (uchar)(m_port >> 8);
      addr[3] = (uchar)(m_port & 0xFF);

      if(bind(m_server, addr, 16) != 0) { Stop(); return false; }
      if(listen(m_server, 10) != 0)     { Stop(); return false; }

      Print("OCO Bridge: listening on port ", m_port);
      return true;
   }

   void Stop()
   {
      if(m_server != OCO_INVALID_SOCK)
      {
         closesocket(m_server);
         m_server = OCO_INVALID_SOCK;
      }
      WSACleanup();
   }

   void Poll()
   {
      if(m_server == OCO_INVALID_SOCK) return;

      uchar addr_buf[16];
      int   addr_len = 16;
      int   client   = accept(m_server, addr_buf, addr_len);
      if(client == OCO_INVALID_SOCK) return;

      uchar tv[4] = {0xD0, 0x07, 0x00, 0x00};
      setsockopt(client, OCO_SOL_SOCKET, OCO_SO_RCVTIMEO, tv, 4);

      string raw = ReadRequest(client);
      if(raw != "")
      {
         string method, path, body;
         ParseRequest(raw, method, path, body);
         string response = RouteRequest(method, path, body);
         uchar  out[];
         StringToCharArray(response, out, 0, StringLen(response));
         send(client, out, ArraySize(out), 0);
      }
      closesocket(client);
   }

private:
   //------------------------------------------------------------------
   // HTTP plumbing
   //------------------------------------------------------------------
   string ReadRequest(int client)
   {
      string result = "";
      uchar  buf[4096];

      while(true)
      {
         ArrayInitialize(buf, 0);
         int n = recv(client, buf, ArraySize(buf) - 1, 0);
         if(n <= 0) break;
         result += CharArrayToString(buf, 0, n);
         if(IsRequestComplete(result)) break;
      }
      return result;
   }

   bool IsRequestComplete(string raw)
   {
      int header_end = StringFind(raw, "\r\n\r\n");
      if(header_end < 0) return false;

      string lower = raw;
      StringToLower(lower);
      int cl_pos = StringFind(lower, "content-length:");
      if(cl_pos < 0) return true;

      int val_start = cl_pos + 15;
      int line_end  = StringFind(raw, "\r\n", val_start);
      int cl        = (int)StringToInteger(StringSubstr(raw, val_start, line_end - val_start));
      int body_start = header_end + 4;
      return (StringLen(raw) - body_start >= cl);
   }

   void ParseRequest(string raw, string &method, string &path, string &body)
   {
      method = "";
      path   = "";
      body   = "";

      int sp1 = StringFind(raw, " ");
      if(sp1 < 0) return;
      method = StringSubstr(raw, 0, sp1);

      int sp2 = StringFind(raw, " ", sp1 + 1);
      if(sp2 < 0) return;
      path = StringSubstr(raw, sp1 + 1, sp2 - sp1 - 1);

      int header_end = StringFind(raw, "\r\n\r\n");
      if(header_end >= 0)
         body = StringSubstr(raw, header_end + 4);
   }

   string RouteRequest(string method, string path, string body)
   {
      string path_only = path;
      string query     = "";
      int qmark = StringFind(path, "?");
      if(qmark >= 0)
      {
         path_only = StringSubstr(path, 0, qmark);
         query     = StringSubstr(path, qmark + 1);
      }

      string json = "";

      if(path_only == "/health" && method == "GET")
         json = HandleHealth();
      else if(path_only == "/account" && method == "GET")
         json = HandleAccount();
      else if(path_only == "/candles" && method == "GET")
         json = HandleCandles(query);
      else if(path_only == "/positions" && method == "GET")
         json = HandlePositions();
      else if(path_only == "/orders" && method == "GET")
         json = HandleOrders();
      else if(path_only == "/strategy/state" && method == "GET")
         json = HandleState();
      else if(path_only == "/config" && method == "GET")
         json = HandleConfig();
      else if(path_only == "/config" && method == "POST")
         json = HandleConfigPost(body);
      else if(path_only == "/strategy/enable" && method == "POST")
         json = HandleEnable(true);
      else if(path_only == "/strategy/disable" && method == "POST")
         json = HandleEnable(false);
      else if(path_only == "/strategy/reset" && method == "POST")
         json = HandleReset();
      else if(path_only == "/strategy/sessions" && method == "GET")
         json = HandleSessions();
      else if(path_only == "/history" && method == "GET")
         json = HandleHistory();
      else if(StringFind(path_only, "/symbol/") == 0 && method == "GET")
         json = HandleSymbol(UrlDecode(StringSubstr(path_only, 8)));
      else if(path_only == "/tick" && method == "GET")
         json = HandleTick(query);
      else
         return HttpResponse(404, "{\"error\":\"not found\"}");

      return HttpResponse(200, json);
   }

   //------------------------------------------------------------------
   // handlers
   //------------------------------------------------------------------
   string HandleHealth()
   {
      bool connected = (bool)TerminalInfoInteger(TERMINAL_CONNECTED);
      int  build     = (int)TerminalInfoInteger(TERMINAL_BUILD);
      string now     = TimeToString(TimeGMT(), TIME_DATE | TIME_SECONDS);
      string state   = (m_strategy != NULL) ? m_strategy.StateText() : "NO_STRATEGY";

      return "{" +
         JStr("status", connected ? "ok" : "error") + "," +
         JBool("terminal_connected", connected) + "," +
         JInt("terminal_build", build) + "," +
         JStr("server_time_utc", now) + "," +
         JStr("strategy_state", state) + "," +
         JBool("tester", (bool)MQLInfoInteger(MQL_TESTER)) +
      "}";
   }

   string HandleState()
   {
      if(m_strategy == NULL) return "{\"error\":\"no strategy\"}";
      return m_strategy.StateJson();
   }

   string HandleConfig()
   {
      if(m_strategy == NULL) return "{\"error\":\"no strategy\"}";
      return m_strategy.ConfigJson();
   }

   string HandleConfigPost(string body)
   {
      if(m_strategy == NULL) return "{\"ok\":false,\"error\":\"no strategy\"}";

      bool force = JsonBool(body, "force", false);
      string err = "";
      if(!m_strategy.ApplyConfigJson(body, force, err))
         return "{\"ok\":false," + JStr("error", err) + "}";

      return "{\"ok\":true,\"config\":" + m_strategy.ConfigJson() + "}";
   }

   string HandleEnable(bool on)
   {
      if(m_strategy == NULL) return "{\"ok\":false,\"error\":\"no strategy\"}";
      m_strategy.Enable(on);
      if(on && !m_strategy.IsEnabled())
         return "{\"ok\":false,\"error\":\"enable refused; strategy requires attention\"}";
      return "{\"ok\":true,\"enabled\":" + (m_strategy.IsEnabled() ? "true" : "false") +
             ",\"state\":\"" + m_strategy.StateText() + "\"}";
   }

   string HandleHistory()
   {
      if(m_strategy == NULL) return "[]";
      return m_strategy.HistoryJson();
   }

   string HandleReset()
   {
      if(m_strategy == NULL) return "{\"ok\":false,\"error\":\"no strategy\"}";

      string err = "";
      if(!m_strategy.ResetFault(err))
         return "{\"ok\":false," + JStr("error", err) + "}";

      return "{\"ok\":true,\"state\":\"" + m_strategy.StateText() +
             "\",\"enabled\":" + (m_strategy.IsEnabled() ? "true" : "false") + "}";
   }

   // Session windows are defined in OcoStrategy::SessionAllowed(). Exposing the
   // same numbers here keeps the UI from drifting if they are ever changed.
   string HandleSessions()
   {
      int    now_h  = 0;
      bool   london = false, ny = false;
      if(m_strategy != NULL)
      {
         m_strategy.SessionState(now_h, london, ny);
      }
      else
      {
         MqlDateTime dt;
         TimeToStruct(TimeGMT(), dt);
         now_h  = dt.hour;
         london = (now_h >= 7  && now_h < 16);
         ny     = (now_h >= 12 && now_h < 21);
      }

      return "{" +
         JInt("now_hour_utc", now_h) + "," +
         JStr("now_utc", TimeToString(TimeGMT(), TIME_DATE | TIME_SECONDS)) + "," +
         JStr("now_ist", TimeToString((datetime)(TimeGMT() + 19800), TIME_DATE | TIME_SECONDS)) + "," +
         JStr("filter", m_strategy != NULL ? IntegerToString((long)m_strategy.SessionFilter()) : "0") + "," +
         "\"sessions\":[" +
            "{" + JStr("name", "London") + "," + JInt("open_hour_utc", 7) + "," +
               JInt("close_hour_utc", 16) + "," + JStr("open_ist", "12:30") + "," +
               JStr("close_ist", "21:30") + "," + JBool("open", london) + "}," +
            "{" + JStr("name", "NewYork") + "," + JInt("open_hour_utc", 12) + "," +
               JInt("close_hour_utc", 21) + "," + JStr("open_ist", "17:30") + "," +
               JStr("close_ist", "02:30") + "," + JBool("open", ny) + "}" +
         "]" +
      "}";
   }

   string HandleOrders()
   {
      if(m_strategy == NULL) return "[]";
      return m_strategy.OrdersJson();
   }

   string HandleAccount()
   {
      long   login  = AccountInfoInteger(ACCOUNT_LOGIN);
      double bal    = AccountInfoDouble(ACCOUNT_BALANCE);
      double equity = AccountInfoDouble(ACCOUNT_EQUITY);
      double margin = AccountInfoDouble(ACCOUNT_MARGIN);
      double free_m = AccountInfoDouble(ACCOUNT_MARGIN_FREE);
      double level  = AccountInfoDouble(ACCOUNT_MARGIN_LEVEL);
      string cur    = AccountInfoString(ACCOUNT_CURRENCY);

      return "{" +
         JInt("login", login) + "," +
         JNum("balance", bal, 2) + "," +
         JNum("equity", equity, 2) + "," +
         JNum("margin", margin, 2) + "," +
         JNum("free_margin", free_m, 2) + "," +
         JNum("margin_level_pct", level, 2) + "," +
         JStr("currency", cur) +
      "}";
   }

   string HandleTick(string query)
   {
      string symbol = QueryParam(query, "symbol");
      if(symbol == "") symbol = _Symbol;
      if(!SymbolSelect(symbol, true)) return "{\"error\":\"symbol not found\"}";

      MqlTick tick;
      if(!SymbolInfoTick(symbol, tick)) return "{\"error\":\"no tick\"}";

      int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
      return "{" +
         JStr("symbol", symbol) + "," +
         JNum("bid", tick.bid, digits) + "," +
         JNum("ask", tick.ask, digits) + "," +
         JStr("time", FormatTime((long)tick.time)) +
      "}";
   }

   string HandleSymbol(string symbol)
   {
      if(!SymbolSelect(symbol, true)) return "{\"error\":\"symbol not found\"}";

      double point    = SymbolInfoDouble(symbol, SYMBOL_POINT);
      int    spread   = (int)SymbolInfoInteger(symbol, SYMBOL_SPREAD);
      double vol_min  = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
      double vol_max  = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX);
      double vol_step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
      double tick_val = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE);
      double tick_sz  = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
      double contract = SymbolInfoDouble(symbol, SYMBOL_TRADE_CONTRACT_SIZE);
      int    digits   = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
      long   mode     = SymbolInfoInteger(symbol, SYMBOL_TRADE_MODE);

      return "{" +
         JStr("symbol", symbol) + "," +
         JNum("point", point, digits + 1) + "," +
         JInt("spread", spread) + "," +
         JNum("volume_min", vol_min, 2) + "," +
         JNum("volume_max", vol_max, 2) + "," +
         JNum("volume_step", vol_step, 2) + "," +
         JNum("tick_value", tick_val, 5) + "," +
         JNum("tick_size", tick_sz, digits + 1) + "," +
         JNum("contract_size", contract, 2) + "," +
         JInt("digits", digits) + "," +
         JBool("trade_allowed", mode != 0) +
      "}";
   }

   string HandleCandles(string query)
   {
      string symbol  = QueryParam(query, "symbol");
      string tf_str  = QueryParam(query, "timeframe");
      int    count   = (int)StringToInteger(QueryParam(query, "count"));

      if(symbol == "") symbol = _Symbol;
      if(tf_str == "") tf_str = "M5";
      if(count <= 0)   count = 500;
      if(count > 5000) count = 5000;

      ENUM_TIMEFRAMES tf = StrToTF(tf_str);
      if(tf == WRONG_VALUE) return "{\"error\":\"unknown timeframe\"}";

      MqlRates rates[];
      int copied = CopyRates(symbol, tf, 1, count, rates);
      if(copied <= 0) return "[]";

      string items[];
      ArrayResize(items, copied);
      int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);

      for(int i = 0; i < copied; i++)
      {
         items[i] = "{" +
            JStr("symbol", symbol) + "," +
            JStr("timeframe", tf_str) + "," +
            JStr("timestamp", FormatTime((long)rates[i].time)) + "," +
            JNum("open", rates[i].open, digits) + "," +
            JNum("high", rates[i].high, digits) + "," +
            JNum("low", rates[i].low, digits) + "," +
            JNum("close", rates[i].close, digits) + "," +
            JInt("volume", rates[i].tick_volume) + "," +
            JInt("spread", rates[i].spread) +
         "}";
      }
      return JArray(items);
   }

   string HandlePositions()
   {
      int total = PositionsTotal();
      string items[];
      ArrayResize(items, total);
      int found = 0;

      for(int i = 0; i < total; i++)
      {
         ulong ticket = PositionGetTicket(i);
         if(ticket == 0) continue;

         string sym    = PositionGetString(POSITION_SYMBOL);
         int    ptype  = (int)PositionGetInteger(POSITION_TYPE);
         double lots   = PositionGetDouble(POSITION_VOLUME);
         double open   = PositionGetDouble(POSITION_PRICE_OPEN);
         double cur    = PositionGetDouble(POSITION_PRICE_CURRENT);
         double sl     = PositionGetDouble(POSITION_SL);
         double tp     = PositionGetDouble(POSITION_TP);
         double prof   = PositionGetDouble(POSITION_PROFIT);
         double swap_v = PositionGetDouble(POSITION_SWAP);
         long   open_t = PositionGetInteger(POSITION_TIME);
         string comm   = PositionGetString(POSITION_COMMENT);
         long   magic  = PositionGetInteger(POSITION_MAGIC);
         int    digits = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);

         items[found++] = "{" +
            JInt("ticket", (long)ticket) + "," +
            JStr("symbol", sym) + "," +
            JStr("direction", ptype == 0 ? "BUY" : "SELL") + "," +
            JNum("lots", lots, 2) + "," +
            JNum("open_price", open, digits) + "," +
            JNum("current_price", cur, digits) + "," +
            JNum("sl", sl, digits) + "," +
            JNum("tp", tp, digits) + "," +
            JNum("profit", prof, 2) + "," +
            JNum("swap", swap_v, 2) + "," +
            JNum("commission", 0.0, 2) + "," +
            JStr("opened_at", FormatTime(open_t)) + "," +
            JStr("comment", comm) + "," +
            JInt("magic", magic) +
         "}";
      }
      ArrayResize(items, found);
      return JArray(items);
   }

   //------------------------------------------------------------------
   // helpers
   //------------------------------------------------------------------
   string HttpResponse(int code, string body)
   {
      string status = (code == 200) ? "200 OK" :
                      (code == 404) ? "404 Not Found" : "400 Bad Request";
      return "HTTP/1.1 " + status + "\r\n" +
             "Content-Type: application/json\r\n" +
             "Content-Length: " + IntegerToString(StringLen(body)) + "\r\n" +
             "Connection: close\r\n\r\n" +
             body;
   }

   ENUM_TIMEFRAMES StrToTF(string s)
   {
      if(s == "M1")  return PERIOD_M1;
      if(s == "M5")  return PERIOD_M5;
      if(s == "M15") return PERIOD_M15;
      if(s == "M30") return PERIOD_M30;
      if(s == "H1")  return PERIOD_H1;
      if(s == "H4")  return PERIOD_H4;
      if(s == "D1")  return PERIOD_D1;
      return WRONG_VALUE;
   }

   string QueryParam(string query, string key)
   {
      string search = key + "=";
      int pos = StringFind(query, search);
      if(pos < 0) return "";
      int start = pos + StringLen(search);
      int amp   = StringFind(query, "&", start);
      if(amp < 0) return UrlDecode(StringSubstr(query, start));
      return UrlDecode(StringSubstr(query, start, amp - start));
   }

   // Percent-decode a URL component. Broker symbols such as XM's "GOLD.i#"
   // contain '#', which HTTP clients must send as %23 because a literal '#'
   // starts a fragment. Without this, /symbol/GOLD.i%23 never resolves.
   string UrlDecode(string s)
   {
      if(StringFind(s, "%") < 0 && StringFind(s, "+") < 0)
         return s;

      string out = "";
      int n = StringLen(s);
      for(int i = 0; i < n; i++)
      {
         ushort c = StringGetCharacter(s, i);
         if(c == '+' )
         {
            out += " ";
         }
         else if(c == '%' && i + 2 < n)
         {
            string hex = StringSubstr(s, i + 1, 2);
            int hi = HexVal(StringGetCharacter(hex, 0));
            int lo = HexVal(StringGetCharacter(hex, 1));
            if(hi >= 0 && lo >= 0)
            {
               out += ShortToString((ushort)(hi * 16 + lo));
               i += 2;
            }
            else
               out += ShortToString(c);
         }
         else
            out += ShortToString(c);
      }
      return out;
   }

   int HexVal(ushort c)
   {
      if(c >= '0' && c <= '9') return (int)(c - '0');
      if(c >= 'a' && c <= 'f') return (int)(c - 'a') + 10;
      if(c >= 'A' && c <= 'F') return (int)(c - 'A') + 10;
      return -1;
   }

   string FormatTime(long t)
   {
      MqlDateTime dt;
      TimeToStruct((datetime)t, dt);
      return StringFormat("%04d-%02d-%02dT%02d:%02d:%02dZ",
                          dt.year, dt.mon, dt.day, dt.hour, dt.min, dt.sec);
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

   bool JsonBool(string json, string key, bool def)
   {
      string v = JsonField(json, key);
      if(v == "") return def;
      StringToLower(v);
      return (v == "true" || v == "1");
   }

   string JStr(string key, string val)
   {
      StringReplace(val, "\\", "\\\\");
      StringReplace(val, "\"", "\\\"");
      return "\"" + key + "\":\"" + val + "\"";
   }

   string JNum(string key, double val, int prec)
   {
      return "\"" + key + "\":" + DoubleToString(val, prec);
   }

   string JInt(string key, long val)
   {
      return "\"" + key + "\":" + IntegerToString(val);
   }

   string JBool(string key, bool val)
   {
      return "\"" + key + "\":" + (val ? "true" : "false");
   }

   string JArray(string &items[])
   {
      int n = ArraySize(items);
      if(n == 0) return "[]";
      string out = "[";
      for(int i = 0; i < n; i++)
      {
         if(i > 0) out += ",";
         out += items[i];
      }
      return out + "]";
   }
};

#endif // __OCO_BRIDGE_SERVER_MQH__
