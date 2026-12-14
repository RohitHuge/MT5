//+------------------------------------------------------------------+
//| OcoTypes.mqh — shared enums and structs for the OCO strategy     |
//+------------------------------------------------------------------+
#ifndef __OCO_TYPES_MQH__
#define __OCO_TYPES_MQH__

enum ENUM_OCO_STATE
{
   OCO_DISARMED = 0,   // disabled by control plane
   OCO_WAITING,        // enabled, waiting for a valid cycle
   OCO_PENDING,        // both/one stop orders placed
   OCO_ACTIVE,         // one leg filled, position open
   OCO_CLOSED,         // cycle finished, cooldown
   OCO_ERROR           // needs operator attention
};

enum ENUM_OCO_EXIT
{
   OCO_EXIT_NONE = 0,
   OCO_EXIT_SL,
   OCO_EXIT_TP,
   OCO_EXIT_TIMEOUT,
   OCO_EXIT_MANUAL,
   OCO_EXIT_FORCE
};

enum ENUM_OCO_SESSION
{
   OCO_SESS_ALL = 0,
   OCO_SESS_LONDON_NY,
   OCO_SESS_NY_ONLY,
   OCO_SESS_LONDON_ONLY,
   OCO_SESS_OFF
};

enum ENUM_OCO_REF
{
   OCO_REF_LAST_CLOSE = 0,
   OCO_REF_MIDPOINT,
   OCO_REF_VWAP,
   OCO_REF_PREV_MID,
   OCO_REF_CURRENT_OPEN,
   OCO_REF_LIVE_MID      // live bid/ask midpoint at arm time (no bar dependency)
};

struct OcoLeg
{
   ulong            ticket;
   ENUM_ORDER_TYPE  type;
   double           price;
   double           sl;
   double           tp;
   double           lots;
   bool             active;
};

struct OcoTrade
{
   ulong            position_ticket;
   ulong            position_id;
   ulong            order_ticket;
   ENUM_POSITION_TYPE type;
   double           entry;
   double           initial_sl;
   double           current_sl;
   double           peak;
   double           lowest;
   double           lots;
   bool             partial_done;
   datetime         opened_at;
   int              bars_since_peak;
   bool             active;
   // Excursion telemetry. Without these there is no way to price an
   // early-exit or tighter-stop rule from the trade log.
   double           mae;              // worst price seen against us
   int              t_to_mfe;         // seconds entry -> best price
   int              t_to_mae;         // seconds entry -> worst price
   // Set when a position filled away from its pending-order price. The stop is
   // then re-anchored to exactly sl_from_fill_pips from the ACTUAL fill, so the
   // realised risk is deterministic regardless of entry slippage.
   bool             reanchor_pending;
};

struct OcoClosedRecord
{
   ulong            ticket;
   string           direction;
   double           entry;
   double           initial_sl;
   double           final_sl;
   double           peak;
   double           exit_price;
   string           reason;
   double           lots;
   double           profit;
   datetime         opened_at;
   datetime         closed_at;
   int              bars_held;
   // Excursion telemetry, in pips, signed so positive = in our favour.
   double           mfe_pips;
   double           mae_pips;
   int              t_to_mfe;
   int              t_to_mae;
};

#endif // __OCO_TYPES_MQH__
