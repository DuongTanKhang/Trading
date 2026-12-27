// Read-only session evidence. Attach to one chart in each assigned terminal.
#property strict
#property indicator_chart_window
#property indicator_plots 0

string Escape(string s)
{
   StringReplace(s,"\\","\\\\");
   StringReplace(s,"\"","\\\"");
   return s;
}

void OnTimer()
{
   static datetime last_export=0;
   static string last_request="";
   int request=FileOpen("trading-studio-session-v3.request",
      FILE_READ|FILE_TXT|FILE_ANSI|FILE_SHARE_READ|FILE_SHARE_WRITE,0,CP_UTF8);
   if(request==INVALID_HANDLE) return;
   string symbol=FileReadString(request);
   string rid=FileReadString(request);
   FileClose(request);
   if(symbol=="" || StringLen(rid)!=64 || !SymbolSelect(symbol,true)) return;
   datetime utc=TimeGMT();
   if(rid==last_request && utc-last_export<30) return;
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)) return;
   datetime server_time=TimeTradeServer();
   if(utc<=0 || server_time<=0) return;
   string json=StringFormat("{\"schema\":3,\"request_id\":\"%s\",\"login\":%I64d,\"server\":\"%s\",\"data_path\":\"%s\",\"build\":%d,\"symbol\":\"%s\",\"sample_utc_ms\":%I64d,\"trade_server_ms\":%I64d,\"trade\":[",
      Escape(rid),AccountInfoInteger(ACCOUNT_LOGIN),Escape(AccountInfoString(ACCOUNT_SERVER)),
      Escape(TerminalInfoString(TERMINAL_DATA_PATH)),(int)TerminalInfoInteger(TERMINAL_BUILD),
      Escape(symbol),(long)utc*1000,(long)server_time*1000);
   for(int kind=0;kind<2;kind++)
   {
      if(kind==1) json+="],\"quote\":[";
      bool first=true;
      for(int day=0;day<7;day++)
      {
         for(uint index=0;index<32;index++)
         {
            datetime from,to;
            bool ok=kind==0 ? SymbolInfoSessionTrade(symbol,(ENUM_DAY_OF_WEEK)day,index,from,to)
                            : SymbolInfoSessionQuote(symbol,(ENUM_DAY_OF_WEEK)day,index,from,to);
            if(!ok) break;
            if(!first) json+=",";
            first=false;
            json+=StringFormat("{\"weekday\":%d,\"from_raw\":%I64d,\"to_raw\":%I64d}",
                               day,(long)from,(long)to);
         }
      }
   }
   json+="]}";
   string tmp=StringFormat("trading-studio-session-v3-%I64d.tmp",ChartID());
   int file=FileOpen(tmp,FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_SHARE_READ,0,CP_UTF8);
   if(file==INVALID_HANDLE) return;
   FileWriteString(file,json); FileFlush(file); FileClose(file);
   if(FileMove(tmp,0,"trading-studio-session-v3.json",FILE_REWRITE))
   {
      last_export=utc;
      last_request=rid;
   }
}

int OnInit() { EventSetTimer(2); OnTimer(); return INIT_SUCCEEDED; }
void OnDeinit(const int reason) { EventKillTimer(); }
int OnCalculate(const int rates_total,const int prev_calculated,const datetime &time[],
                const double &open[],const double &high[],const double &low[],const double &close[],
                const long &tick_volume[],const long &volume[],const int &spread[]) { return rates_total; }
