// Read-only time evidence indicator. Attach to any chart in this portable terminal.
// No trading functions or credentials are used.
#property strict
#property indicator_chart_window
#property indicator_plots 0
// Weekly templates are proposals only. They cannot establish dated holidays or DST.
void ExportSessionTemplate(string symbol, string server, string path)
{
   static datetime last_export=0;
   datetime utc=TimeGMT();
   if(utc-last_export<60) return;
   string escaped=symbol; StringReplace(escaped,"\\","\\\\"); StringReplace(escaped,"\"","\\\"");
   string json=StringFormat("{\"login\":%I64d,\"server\":\"%s\",\"data_path\":\"%s\",\"build\":%d,\"symbol\":\"%s\",\"sample_utc_ms\":%I64d,\"kind\":\"WEEKLY_TEMPLATE_ONLY\",\"trade\":[",
      AccountInfoInteger(ACCOUNT_LOGIN),server,path,(int)TerminalInfoInteger(TERMINAL_BUILD),escaped,(long)utc*1000);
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
   int f=FileOpen("trading-studio-session-template.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_SHARE_READ,0,CP_UTF8);
   if(f==INVALID_HANDLE) return;
   FileWriteString(f,json); FileFlush(f); FileClose(f);
   if(FileMove("trading-studio-session-template.tmp",0,"trading-studio-session-template.json",FILE_REWRITE))
      last_export=utc;
}
void OnTimer()
{
   int request=FileOpen("trading-studio-time-v2.request",FILE_READ|FILE_TXT|FILE_ANSI|FILE_SHARE_READ|FILE_SHARE_WRITE,0,CP_UTF8);
   if(request==INVALID_HANDLE) return;
   string symbol=FileReadString(request); FileClose(request);
   if(symbol=="") return;
   MqlTick tick;
   if(!SymbolInfoTick(symbol,tick) || tick.time_msc<=0) return;
   ENUM_TIMEFRAMES frames[]={PERIOD_M1,PERIOD_M3,PERIOD_M5,PERIOD_M15,PERIOD_M30,PERIOD_H1,PERIOD_H4};
   string bars="{";
   for(int i=0;i<ArraySize(frames);i++)
   {
      string tf=StringSubstr(EnumToString(frames[i]),7);
      if(i>0) bars+=",";
      bars+=StringFormat("\"%s\":%I64d",tf,(long)iTime(symbol,frames[i],0)*1000);
   }
   bars+="}";
   string server=AccountInfoString(ACCOUNT_SERVER);
   string path=TerminalInfoString(TERMINAL_DATA_PATH);
   StringReplace(server,"\\","\\\\"); StringReplace(server,"\"","\\\"");
   StringReplace(path,"\\","\\\\"); StringReplace(path,"\"","\\\"");
   string sym=symbol; StringReplace(sym,"\\","\\\\"); StringReplace(sym,"\"","\\\"");
   ExportSessionTemplate(symbol,server,path);
   long utc=(long)TimeGMT()*1000;
   string json=StringFormat("{\"login\":%I64d,\"server\":\"%s\",\"data_path\":\"%s\",\"build\":%d,\"symbol\":\"%s\",\"bars\":%s,\"sample_utc_ms\":%I64d,\"gmt_ms\":%I64d,\"trade_server_ms\":%I64d,\"tick_ms\":%I64d}",
      AccountInfoInteger(ACCOUNT_LOGIN),server,path,(int)TerminalInfoInteger(TERMINAL_BUILD),sym,bars,
      utc,utc,(long)TimeTradeServer()*1000,tick.time_msc);
   int f=FileOpen("trading-studio-time-v2.tmp",FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_SHARE_READ,0,CP_UTF8);
   if(f==INVALID_HANDLE) return;
   FileWriteString(f,json); FileFlush(f); FileClose(f);
   FileMove("trading-studio-time-v2.tmp",0,"trading-studio-time-v2.json",FILE_REWRITE);
}
int OnInit() { EventSetTimer(2); OnTimer(); return INIT_SUCCEEDED; }
void OnDeinit(const int reason) { EventKillTimer(); }
int OnCalculate(const int rates_total,const int prev_calculated,const datetime &time[],
                const double &open[],const double &high[],const double &low[],const double &close[],
                const long &tick_volume[],const long &volume[],const int &spread[])
{
   return rates_total;
}
