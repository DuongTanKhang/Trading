export async function botApi<T>(path:string,body?:unknown):Promise<T>{
 const r=await fetch("/backend"+path,{cache:"no-store",...(body===undefined?{}:{method:"POST",
  headers:{"Content-Type":"application/json","X-Studio-Control":"local-demo"},body:JSON.stringify(body)})});
 const data=await r.json();if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:"Yêu cầu thất bại");return data as T;
}
export const botPath=(slot:string,path:string)=>"/api/demo/"+slot+path;
export const numberText=(n:unknown)=>n!=null&&Number.isFinite(Number(n))?Number(n).toLocaleString("en-US",{maximumFractionDigits:6}):"—";
