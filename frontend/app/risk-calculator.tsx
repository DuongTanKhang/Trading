import type {BotConfig,BotEnvelope,BotSnapshot} from "./bot-types";
import {numberText} from "./bot-client";
export function RiskCalculator({config,setConfig,envelope,bot}:{config:BotConfig;setConfig:(c:BotConfig)=>void;
 envelope?:BotEnvelope;bot?:BotSnapshot}){
 const costs=config.cost_model;
 const costKeys=["commission_per_lot","fee_per_lot","swap_reserve_per_lot","slippage_ticks"] as const;
 const costLabels={commission_per_lot:"Commission / lot",fee_per_lot:"Phí / lot",
  swap_reserve_per_lot:"Dự phòng swap / lot",slippage_ticks:"Trượt giá mỗi chiều (tick)"};
 const riskLabels:Record<string,string>={volume:"Lot",estimated_loss:"Lỗ dự kiến",estimated_margin:"Margin dự kiến",
  effective_budget:"Ngân sách hiệu dụng"};
 return <div className="qt-bot-section">
  <p>Balance {numberText(envelope?.balance)} · Equity {numberText(envelope?.equity)} {envelope?.currency||""}</p>
  <label>Đơn vị ngân sách <select value={config.risk_mode} onChange={e=>setConfig({...config,risk_mode:e.target.value as BotConfig["risk_mode"],risk_value:null})}>
   <option value="MONEY">{envelope?.currency||"Đơn vị tài khoản"}</option><option value="EQUITY_PERCENT">% Equity</option></select></label>
  <label>Ngân sách mỗi giao dịch <input inputMode="decimal" value={config.risk_value??""} placeholder="Nhập ngân sách"
   onChange={e=>setConfig({...config,risk_value:e.target.value||null})}/></label>
  <p className="qt-muted">Giới hạn tài khoản vẫn áp dụng. Lỗ dự kiến tại SL có thể thay đổi vì trượt giá hoặc gap.</p>
  {bot?.real_read_only&&<p className="qt-muted">Mô phỏng REAL chỉ dùng trần nghiên cứu 0,5% equity và 1 lot.</p>}
  <button disabled={!bot?.instrument_binding} onClick={()=>{if(bot?.instrument_binding&&window.confirm("Xác nhận đã kiểm tra profile và thông số broker cho tài khoản, mã hiện tại?"))
   setConfig({...config,profile_binding:bot.instrument_binding});}}>Xác minh profile cho mã hiện tại</button>
  <small>Profile {config.profile_binding&&config.profile_binding===bot?.instrument_binding?"Đã gắn với broker":"Chưa xác minh hoặc đã thay đổi"}</small>
  <details><summary>Mô hình chi phí theo đơn vị tài khoản</summary>
   <small>Commission, phí và swap tính theo đơn vị tài khoản cho một vòng giao dịch mỗi lot.</small>
   {costKeys.map(k=><label key={k}>{costLabels[k]} <input inputMode="decimal" value={costs?.[k]??""}
    onChange={e=>setConfig({...config,cost_model:{commission_per_lot:"",fee_per_lot:"",
     swap_reserve_per_lot:"",slippage_ticks:"",...costs,[k]:e.target.value,verified:false}})}/></label>)}
   <label><input type="checkbox" checked={!!costs?.verified} onChange={e=>setConfig({...config,
    cost_model:{commission_per_lot:"",fee_per_lot:"",swap_reserve_per_lot:"",slippage_ticks:"",...costs,verified:e.target.checked}})}/>
    Tôi đã xác minh các chi phí bảo thủ với broker</label>
  </details>
  <div className="qt-bot-box"><strong>Ước tính từ worker · {bot?.risk?.reason||"Chưa có kế hoạch"}</strong>
   {bot?.plan&&<span>Entry {numberText(bot.plan.expected_entry)} · SL {numberText(bot.plan.stop_loss)} · TP {numberText(bot.plan.take_profit)}</span>}
   {bot?.risk&&Object.entries(bot.risk).filter(([k])=>k!=="reason").map(([k,v])=><span key={k}>{riskLabels[k]||k} · {numberText(v)}</span>)}
  </div>
 </div>;
}
