//+------------------------------------------------------------------+
//|  SMC_OrderBlock_EA.mq5                                          |
//|  Smart Money Concept – Order Block Strategy for XAUUSD          |
//|  Mirrors the Python BacktestTradingEngine logic                  |
//|  Compatible with MetaTrader 5                                    |
//+------------------------------------------------------------------+
#property copyright "AlgoTrade"
#property link      ""
#property version   "1.00"
#property description "SMC Order Block EA for XAUUSD – bullish/bearish OB entry with averaging and risk controls"
#property strict

#include <Trade\Trade.mqh>
#include <Trade\PositionInfo.mqh>

//--- Input Parameters ──────────────────────────────────────────────
input group "=== Strategy ==="
input double   InpTarget            = 2.0;       // Target (USD points)
input double   InpStopLoss          = 4.0;       // Stop Loss (USD points)
input double   InpAvgTrigger        = 2.0;       // Averaging Trigger (USD points)
input double   InpAvgSL             = 2.0;       // Averaging SL Distance (USD points)
input bool     InpEnableAveraging   = true;      // Enable Averaging
input int      InpOBLookback        = 50;        // Order Block Lookback (bars)
input double   InpBodyRatio         = 1.2;       // OB Body/Range Ratio Multiplier

input group "=== Session ==="
input string   InpStartTime         = "09:00";   // Session Start (Server time HH:MM)
input string   InpEndTime           = "21:00";   // Session End   (Server time HH:MM)
input bool     InpHaltWhenOpen      = true;      // Halt new signals while trade is open

input group "=== Money Management ==="
input double   InpLotSize           = 0.10;      // Base Lot Size
input double   InpAvgLotSize        = 0.10;      // Averaging Lot Size
input int      InpMagicNumber       = 202601;    // Magic Number

input group "=== Risk Controls ==="
input double   InpMaxDailyLoss      = 200.0;     // Max Daily Loss (USD) to halt trading
input int      InpMaxTradesPerDay   = 4;         // Max Trades Per Day

//--- Global Variables ──────────────────────────────────────────────
CTrade  trade;
CPositionInfo posInfo;

// Trade state
bool   g_inTrade           = false;
bool   g_hasAveraged       = false;
double g_entryPrice        = 0.0;
double g_avgPrice          = 0.0;
double g_currentSL         = 0.0;
double g_currentTarget     = 0.0;
string g_tradeType         = "";   // "bullish" or "bearish"
ulong  g_ticket1           = 0;
ulong  g_ticket2           = 0;
datetime g_entryTime       = 0;

// Daily tracking
double   g_dailyPnl        = 0.0;
int      g_tradesToday     = 0;
bool     g_dailyHalted     = false;
datetime g_lastDayCheck    = 0;
MqlDateTime g_lastDay;

// Order blocks buffer (store last N OBs)
struct OrderBlock
{
    datetime time;
    double   high;
    double   low;
    string   obType; // "bullish" or "bearish"
    bool     active;
};

#define MAX_OBS 200
OrderBlock g_obs[MAX_OBS];
int        g_obCount = 0;

//+------------------------------------------------------------------+
//| Expert initialization                                             |
//+------------------------------------------------------------------+
int OnInit()
{
    trade.SetExpertMagicNumber(InpMagicNumber);
    trade.SetDeviationInPoints(30);
    trade.SetTypeFilling(ORDER_FILLING_IOC);

    Print("✅ SMC_OrderBlock_EA initialized. Symbol=", Symbol(),
          " Point=", DoubleToString(_Point, 5));

    if(Symbol() != "XAUUSD" && StringFind(Symbol(), "XAU") < 0)
        Print("⚠️ Warning: EA designed for XAUUSD but running on ", Symbol());

    ArrayInitialize(g_obs, (OrderBlock){0, 0, 0, "", false});
    return(INIT_SUCCEEDED);
}

//+------------------------------------------------------------------+
//| Expert deinitialization                                           |
//+------------------------------------------------------------------+
void OnDeinit(const DEINITIALIZATION_REASON reason)
{
    Print("🛑 SMC_OrderBlock_EA stopped. Daily PnL: $", DoubleToString(g_dailyPnl, 2),
          "  Trades Today: ", g_tradesToday);
}

//+------------------------------------------------------------------+
//| Expert tick function                                              |
//+------------------------------------------------------------------+
void OnTick()
{
    // --- Reset daily counters on new day ---
    MqlDateTime nowDt;
    TimeCurrent(nowDt);
    if(g_lastDay.day != nowDt.day || g_lastDay.mon != nowDt.mon || g_lastDay.year != nowDt.year)
    {
        g_dailyPnl     = 0.0;
        g_tradesToday  = 0;
        g_dailyHalted  = false;
        Print("📅 New trading day detected. Counters reset.");
        g_lastDay = nowDt;
        // Rebuild order blocks on new day
        RebuildOrderBlocks();
    }

    // --- Session time check ---
    if(!IsInSession())
        return;

    // --- Daily halt check ---
    if(g_dailyHalted)
        return;

    // --- Only run logic on new bar (close of previous bar) ---
    static datetime lastBar = 0;
    datetime currentBar = iTime(Symbol(), PERIOD_CURRENT, 0);
    if(currentBar == lastBar)
        return;
    lastBar = currentBar;

    // Rebuild OBs periodically (every bar)
    RebuildOrderBlocks();

    // --- Manage existing trade ---
    if(g_inTrade)
    {
        ManageOpenTrade();
        if(InpHaltWhenOpen)
            return; // Don't scan for new OBs while in a trade
    }

    // --- Scan for new entry ---
    if(!g_inTrade && g_tradesToday < InpMaxTradesPerDay && !g_dailyHalted)
    {
        ScanForEntry();
    }
}

//+------------------------------------------------------------------+
//| Detect if current time is within the trading session             |
//+------------------------------------------------------------------+
bool IsInSession()
{
    MqlDateTime dt;
    TimeCurrent(dt);
    int nowMin  = dt.hour * 60 + dt.min;
    int startMin = TimeStrToMinutes(InpStartTime);
    int endMin   = TimeStrToMinutes(InpEndTime);
    return (nowMin >= startMin && nowMin <= endMin);
}

//+------------------------------------------------------------------+
//| Convert "HH:MM" string to minutes since midnight                  |
//+------------------------------------------------------------------+
int TimeStrToMinutes(const string t)
{
    string parts[];
    if(StringSplit(t, ':', parts) < 2) return 0;
    return (int)StringToInteger(parts[0]) * 60 + (int)StringToInteger(parts[1]);
}

//+------------------------------------------------------------------+
//| Rebuild Order Blocks from recent bars                             |
//+------------------------------------------------------------------+
void RebuildOrderBlocks()
{
    g_obCount = 0;
    ArrayInitialize(g_obs, (OrderBlock){0, 0, 0, "", false});

    int totalBars = Bars(Symbol(), PERIOD_CURRENT);
    int scanBars  = MathMin(totalBars - 5, InpOBLookback + 20);

    // We look from bar 1 (most recent closed is bar 1) back
    for(int i = 1; i < scanBars && g_obCount < MAX_OBS; i++)
    {
        // Check bars i+1, i+2, i+3 for a strong follow-through candle
        bool   isStrong = false;
        string obType   = "";

        for(int j = 1; j <= 3 && (i - j) >= 0; j++)
        {
            int ni = i - j; // index of the follow-through candle (smaller index = newer)
            if(ni < 0) break;

            double nextClose = iClose(Symbol(), PERIOD_CURRENT, ni);
            double nextOpen  = iOpen(Symbol(), PERIOD_CURRENT, ni);
            double body      = MathAbs(nextClose - nextOpen);

            // Previous bar's range for comparison
            int prevIdx = ni + 1;
            double prevHigh  = iHigh(Symbol(), PERIOD_CURRENT, prevIdx);
            double prevLow   = iLow(Symbol(), PERIOD_CURRENT, prevIdx);
            double prevRange = prevHigh - prevLow;

            if(prevRange <= 0) continue;

            if(nextClose > nextOpen && body > prevRange * InpBodyRatio)
            {
                isStrong = true; obType = "bullish"; break;
            }
            if(nextClose < nextOpen && body > prevRange * InpBodyRatio)
            {
                isStrong = true; obType = "bearish"; break;
            }
        }

        if(isStrong && g_obCount < MAX_OBS)
        {
            g_obs[g_obCount].time   = iTime(Symbol(), PERIOD_CURRENT, i);
            g_obs[g_obCount].high   = iHigh(Symbol(), PERIOD_CURRENT, i);
            g_obs[g_obCount].low    = iLow(Symbol(), PERIOD_CURRENT, i);
            g_obs[g_obCount].obType = obType;
            g_obs[g_obCount].active = true;
            g_obCount++;
        }
    }
}

//+------------------------------------------------------------------+
//| Scan all OBs for a valid entry signal on the last closed bar     |
//+------------------------------------------------------------------+
void ScanForEntry()
{
    // Use the last CLOSED bar (bar index 1)
    double barHigh  = iHigh(Symbol(), PERIOD_CURRENT, 1);
    double barLow   = iLow(Symbol(), PERIOD_CURRENT, 1);
    double barClose = iClose(Symbol(), PERIOD_CURRENT, 1);
    datetime barTime= iTime(Symbol(), PERIOD_CURRENT, 1);

    datetime now = TimeCurrent();
    int barSecs  = PeriodSeconds(PERIOD_CURRENT);
    int maxAge   = InpOBLookback * barSecs;

    for(int k = 0; k < g_obCount; k++)
    {
        if(!g_obs[k].active) continue;
        if(g_obs[k].time >= barTime) continue;           // OB must be before entry bar
        if((int)(barTime - g_obs[k].time) > maxAge) continue; // OB too old

        bool triggered = false;
        string sigType = "";

        // Bullish OB: price dips into OB zone
        if(g_obs[k].obType == "bullish"
           && barLow  <= g_obs[k].high
           && barHigh >= g_obs[k].low)
        {
            triggered = true;
            sigType   = "bullish";
        }
        // Bearish OB: price spikes into OB zone
        else if(g_obs[k].obType == "bearish"
                && barHigh >= g_obs[k].low
                && barLow  <= g_obs[k].high)
        {
            triggered = true;
            sigType   = "bearish";
        }

        if(triggered)
        {
            double entryPrice = SymbolInfoDouble(Symbol(), SYMBOL_ASK);
            if(sigType == "bearish") entryPrice = SymbolInfoDouble(Symbol(), SYMBOL_BID);

            double sl     = (sigType == "bullish") ? entryPrice - InpStopLoss
                                                   : entryPrice + InpStopLoss;
            double tp     = (sigType == "bullish") ? entryPrice + InpTarget
                                                   : entryPrice - InpTarget;

            Print("🔔 OB Signal: ", sigType, " | OB zone: [", g_obs[k].low, " - ", g_obs[k].high,
                  "] | Entry: ", entryPrice, " | SL: ", sl, " | TP: ", tp);

            // Place order
            bool ok = false;
            if(sigType == "bullish")
                ok = trade.Buy(InpLotSize, Symbol(), entryPrice, sl, tp, "SMC_OB_BUY");
            else
                ok = trade.Sell(InpLotSize, Symbol(), entryPrice, sl, tp, "SMC_OB_SELL");

            if(ok)
            {
                g_ticket1       = trade.ResultOrder();
                g_inTrade       = true;
                g_hasAveraged   = false;
                g_entryPrice    = entryPrice;
                g_avgPrice      = 0.0;
                g_tradeType     = sigType;
                g_currentSL     = sl;
                g_currentTarget = tp;
                g_entryTime     = TimeCurrent();
                g_tradesToday++;

                Print("✅ Trade opened #", g_ticket1,
                      " | ", sigType, " | Lots: ", InpLotSize,
                      " | Entry: ", entryPrice,
                      " | SL: ", sl, " | TP: ", tp);

                // Set OB as used (don't re-trigger same OB unless price exits and re-enters)
                g_obs[k].active = false;
            }
            else
            {
                Print("❌ Order failed: ", trade.ResultRetcodeDescription());
            }

            // Only take one trade per bar (one OB at a time)
            break;
        }
    }
}

//+------------------------------------------------------------------+
//| Manage the currently open trade (averaging + exit check)         |
//+------------------------------------------------------------------+
void ManageOpenTrade()
{
    // Get current price
    double bid = SymbolInfoDouble(Symbol(), SYMBOL_BID);
    double ask = SymbolInfoDouble(Symbol(), SYMBOL_ASK);

    // Check if the position still exists (might have been closed by SL/TP)
    if(!PositionSelectByTicket(g_ticket1))
    {
        // Position closed by SL or TP
        double closedPnl = GetClosedTradePnl();
        RecordTradeClose(closedPnl, "AUTO (TP/SL)");
        return;
    }

    double currentPrice = (g_tradeType == "bullish") ? bid : ask;

    // ── Averaging Logic ──────────────────────────────────────────────
    if(InpEnableAveraging && !g_hasAveraged)
    {
        bool avgTriggered = false;
        double avgEntryPrice = 0.0;

        if(g_tradeType == "bullish" && bid <= (g_entryPrice - InpAvgTrigger))
        {
            avgTriggered  = true;
            avgEntryPrice = ask; // buy at ask
        }
        else if(g_tradeType == "bearish" && ask >= (g_entryPrice + InpAvgTrigger))
        {
            avgTriggered  = true;
            avgEntryPrice = bid; // sell at bid
        }

        if(avgTriggered)
        {
            // New SL and target after averaging
            double newSL, newTP;
            if(g_tradeType == "bullish")
            {
                newSL = avgEntryPrice - InpAvgSL;
                newTP = g_entryPrice; // Target reverts to original entry (breakeven)
            }
            else
            {
                newSL = avgEntryPrice + InpAvgSL;
                newTP = g_entryPrice;
            }

            Print("🔁 Averaging triggered at ", avgEntryPrice,
                  " | New SL: ", newSL, " | New TP: ", newTP);

            bool ok = false;
            if(g_tradeType == "bullish")
                ok = trade.Buy(InpAvgLotSize, Symbol(), avgEntryPrice, newSL, newTP, "SMC_OB_AVG");
            else
                ok = trade.Sell(InpAvgLotSize, Symbol(), avgEntryPrice, newSL, newTP, "SMC_OB_AVG");

            if(ok)
            {
                g_ticket2     = trade.ResultOrder();
                g_hasAveraged = true;
                g_avgPrice    = avgEntryPrice;
                g_currentSL   = newSL;
                g_currentTarget = newTP;

                // Modify original position SL/TP to align
                if(PositionSelectByTicket(g_ticket1))
                {
                    trade.PositionModify(g_ticket1, newSL, newTP);
                }
                Print("✅ Averaging order placed #", g_ticket2);
            }
            else
            {
                Print("❌ Averaging order failed: ", trade.ResultRetcodeDescription());
            }
        }
    }

    // ── Check if all positions closed (TP/SL hit) ────────────────────
    bool pos1Open = PositionSelectByTicket(g_ticket1);
    bool pos2Open = g_hasAveraged && (g_ticket2 > 0) && PositionSelectByTicket(g_ticket2);

    if(!pos1Open && !pos2Open)
    {
        double closedPnl = GetClosedTradePnl();
        RecordTradeClose(closedPnl, "AUTO (TP/SL)");
    }
}

//+------------------------------------------------------------------+
//| Sum up realised P&L from the trade(s) just closed               |
//+------------------------------------------------------------------+
double GetClosedTradePnl()
{
    double pnl = 0.0;
    HistorySelect(g_entryTime - 10, TimeCurrent() + 10);

    for(int i = 0; i < HistoryDealsTotal(); i++)
    {
        ulong ticket = HistoryDealGetTicket(i);
        if(ticket <= 0) continue;
        long magic = HistoryDealGetInteger(ticket, DEAL_MAGIC);
        if(magic != InpMagicNumber) continue;
        if(HistoryDealGetInteger(ticket, DEAL_ENTRY) != DEAL_ENTRY_OUT) continue;
        pnl += HistoryDealGetDouble(ticket, DEAL_PROFIT);
    }
    return pnl;
}

//+------------------------------------------------------------------+
//| Record a closed trade, update daily PnL, manage halts           |
//+------------------------------------------------------------------+
void RecordTradeClose(double pnl, const string reason)
{
    g_dailyPnl   += pnl;
    g_inTrade     = false;
    g_hasAveraged = false;
    g_ticket1     = 0;
    g_ticket2     = 0;

    string result = (pnl >= 0) ? "WIN ✅" : "LOSS ❌";
    Print("📊 Trade closed [", reason, "] | PnL: $", DoubleToString(pnl, 2),
          " | Result: ", result,
          " | Daily Total PnL: $", DoubleToString(g_dailyPnl, 2),
          " | Trades today: ", g_tradesToday);

    // Daily max loss halt
    if(g_dailyPnl < 0 && MathAbs(g_dailyPnl) >= InpMaxDailyLoss)
    {
        g_dailyHalted = true;
        Print("🛑 Daily max loss reached ($", DoubleToString(InpMaxDailyLoss, 2),
              "). Trading halted for today.");
        Alert("SMC_EA: Daily max loss hit on ", Symbol(), ". Trading HALTED.");
    }
}

//+------------------------------------------------------------------+
//| OnTradeTransaction: catches TP/SL triggered by the server       |
//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction& trans,
                        const MqlTradeRequest&     request,
                        const MqlTradeResult&      result)
{
    // When our position is closed by price hitting TP or SL
    if(trans.type == TRADE_TRANSACTION_DEAL_ADD)
    {
        ulong dealTicket = trans.deal;
        if(HistoryDealSelect(dealTicket))
        {
            long magic  = HistoryDealGetInteger(dealTicket, DEAL_MAGIC);
            long entry  = HistoryDealGetInteger(dealTicket, DEAL_ENTRY);
            ulong pos   = HistoryDealGetInteger(dealTicket, DEAL_POSITION_ID);

            if(magic == InpMagicNumber && entry == DEAL_ENTRY_OUT)
            {
                // A position with our magic number was closed
                if(g_inTrade && (pos == g_ticket1 || pos == g_ticket2))
                {
                    // Check if all our positions are now closed
                    bool p1 = PositionSelectByTicket(g_ticket1);
                    bool p2 = g_hasAveraged && (g_ticket2 > 0) && PositionSelectByTicket(g_ticket2);

                    if(!p1 && !p2)
                    {
                        double closedPnl = GetClosedTradePnl();
                        RecordTradeClose(closedPnl, "TP/SL server event");
                    }
                }
            }
        }
    }
}

//+------------------------------------------------------------------+
