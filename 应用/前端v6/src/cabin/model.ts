export type Project={path:string; name:string; parent_path?:string|null; available?:boolean}

export type RoomLook={decor?:number;actor?:string;name?:string;plant?:boolean}
export type Pref={mode:'light'|'pro';sky:'harbor'|'dawn'|'forest'|'night';layout:'tower'|'gallery'|'single';motion:'normal'|'quiet'|'still';external:boolean;guided:boolean;labels:boolean;reactions:boolean;order:string[];custom:Record<string,RoomLook>}
export const defaults:Pref={mode:'pro',sky:'harbor',layout:'tower',motion:'normal',external:false,guided:false,labels:true,reactions:true,order:[],custom:{}}
export {faces,family} from './persona'
export const portraits=['龙角 · GPT','花饰 · Claude','鲸尾 · DeepSeek','猫耳 · Gemini','蝶翼 · Grok','千问','智谱','Kimi','豆包','文心','MiniMax','混元','MetaMuse','MiMo','Mistral']
export const sprite=(name:string,standard=true)=>'./cabin/'+(standard?'standard/':'compact/')+name+'.webp'
export const skyNames={harbor:'海港暮色',dawn:'清晨山谷',forest:'雾林小屋',night:'雨夜列车'}
export const layoutNames={tower:'两层四间',gallery:'双间横排',single:'单间专注'}
export const motionNames={normal:'自然走动',quiet:'节能',still:'静止'}
export const decorNames=['温室书房','编辑部','观星室','夜读室','湖心书斋','临海画室','雨夜唱片室','星穹藏书楼']
export const gestures=['招招手','跳一下','点点头','小憩','看窗外','回书桌','读书','喝茶','打招呼','伸懒腰']
export type Log={kind:string;at:number;target:string;failed?:boolean;text:string}
export type Worker={key:string;model:string;host:string;effort?:string;levels?:string[];modalities?:string[];window?:number|null;action:string;phase:'busy'|'idle'|'unknown';label:string;task?:string;stamp:number;items?:Log[];trail?:Log[];child?:boolean;parent?:string;instance?:string}
export type Review={state:string;reason?:string;title:string;at:number;reviewer?:string;model:string;host:string;source:string}
export type RawRoom={path:string;agents:Worker[];reviews:Review[];sources:Record<string,string>;issue?:string;activities?:{reviewer?:string;at:number;title:string;action:string;model:string;host:string}[]}
export type Snapshot={at:number;rooms:RawRoom[]}
export type Person=Worker & {face:string;seat:string}
export type Message={time:number;who:string;body:string;reason?:string;actor?:string;returned?:boolean}
export type Cabin={cue?:import("./exchange").WorkCue;project:Project;title:string;look:RoomLook;skin:number;people:Person[];messages:Message[];busy:number;returned:number;issue:string;status:string;sessions:Worker[]}
export const normalize=(s:string)=>{
 const p=s.replaceAll('\\','/').replace(/\/+$/,'')
 return /^[a-z]:|^\/\//i.test(p)?p.toLowerCase():p||'/'
}
export const labels:Record<string,string>={image:'读图',code:'写代码',edit:'改文件',read:'看资料',review:'复核',search:'查资料',work:'处理中',idle:'休息',unknown:'待确认',waiting:'等你确认',end:'已完成',stop:'已中止',error:'遇到问题',blocked:'有阻塞',submitted:'待验收',returned:'已退回'}
export const actionName=(a:Worker)=>a.phase==='idle'?'休息':a.phase==='unknown'?'待确认':labels[a.action]||'处理中'