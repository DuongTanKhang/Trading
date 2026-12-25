#property strict
#property script_show_inputs
#property description "Forex Studio: export closed-bar demo historical data only. No trades."
input int BarsToExport=5000;
input ENUM_TIMEFRAMES Timeframe=PERIOD_H1;
void OnStart()
{
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO)
   {
      Print("Research exporter requires a DEMO account.");
      return;
   }
   int requested=MathMax(60,MathMin(BarsToExport,50000));
   MqlRates rates[];
   ArraySetAsSeries(rates,false);
   ResetLastError();
   int copied=CopyRates(_Symbol,Timeframe,1,requested,rates); // exclude open/current bar
   if(copied<60)
   {
      Print("Not enough closed bars. Load history and try again. Error=",GetLastError());
      return;
   }
   int file=FileOpen("forex_studio_history.csv",FILE_WRITE|FILE_CSV|FILE_ANSI,',');
   if(file==INVALID_HANDLE){Print("Cannot open CSV file: ",GetLastError());return;}
   FileWrite(file,"date","time","open","high","low","close","tickvol","spread_bps");
   double point=SymbolInfoDouble(_Symbol,SYMBOL_POINT);
   int digits=(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS);
   for(int i=0;i<copied;i++)
   {
      string spread="";
      if(rates[i].spread>0 && rates[i].close>0 && point>0)
         spread=DoubleToString(rates[i].spread*point/rates[i].close*10000.0,6);
      FileWrite(file,TimeToString(rates[i].time,TIME_DATE),
                     TimeToString(rates[i].time,TIME_SECONDS),
                     DoubleToString(rates[i].open,digits),DoubleToString(rates[i].high,digits),
                     DoubleToString(rates[i].low,digits),DoubleToString(rates[i].close,digits),
                     IntegerToString(rates[i].tick_volume),spread);
   }
   FileClose(file);
   Print("Exported ",copied," closed bars to MQL5/Files/forex_studio_history.csv. Interpret timestamps using broker server timezone.");
}
