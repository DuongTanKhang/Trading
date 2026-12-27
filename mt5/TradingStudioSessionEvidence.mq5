// Read-only weekly session proposal for Trading Studio. Attach to a chart in each terminal.
// This does not verify dated holidays or authorize trading.
#property strict
#property indicator_chart_window
#property indicator_plots 0

string JsonEscape(string value)
{
   StringReplace(value,"\\","\\\\");
   StringReplace(value,"\"","\\\"");
   return value;
}

void OnTimer()
{
   static datetime last_export=0;
   datetime utc=TimeGMT();
   if(utc-last_export<30) return;
   int request=FileOpen("trading-studio-time-v2.request",FILE_READ|FILE_TXT|FILE_ANSI|FILE_SHARE_READ|FILE_SHARE_WRITE,0,CP_UTF8);
   if(request==INVALID_HANDLE) return;
   string symbol=FileReadString(request); FileClose(request);
   if(symbol=="" || !SymbolSelect(symbol,true)) return;
   string server=JsonEscape(AccountInfoString(ACCOUNT_SERVER));
   string path=JsonEscape(TerminalInfoString(TERMINAL_DATA_PATH));
   string json=StringFormat("{\"login\":%I64d,\"server\":\"%s\",\"data_path\":\"%s\",\"build\":%d,\"symbol\":\"%s\",\"sample_utc_ms\":%I64d,\"kind\":\"WEEKLY_TEMPLATE_ONLY\",\"trade\":[",
      AccountInfoInteger(ACCOUNT_LOGIN),server,path,(int)TerminalInfoInteger(TERMINAL_BUILD),JsonEscape(symbol),(long)utc*1000);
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
            json+=StringFormat("{\"weekday\":%d,\"from_raw\":%I64d,\"to_raw\":%I64d}",day,(long)from,(long)to);
         }
      }
   }
   json+="]}";
   int file=FileOpen("trading-studio-session-template.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_SHARE_READ,0,CP_UTF8);
   if(file==INVALID_HANDLE) return;
   FileWriteString(file,json); FileFlush(file); FileClose(file);
   if(FileMove("trading-studio-session-template.tmp",0,"trading-studio-session-template.json",FILE_REWRITE)) last_export=utc;
}

int OnInit() { EventSetTimer(2); OnTimer(); return INIT_SUCCEEDED; }
void OnDeinit(const int reason) { EventKillTimer(); }
int OnCalculate(const int rates_total,const int prev_calculated,const datetime &time[],
                const double &open[],const double &high[],const double &low[],const double &close[],
                const long &tick_volume[],const long &volume[],const int &spread[]) { return rates_total; }
