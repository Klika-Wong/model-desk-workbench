import type {Worker} from './model'

// Visual character notes only. Never add these to a task, prompt or real message.
type Persona={
 name:string;trait:string;model:RegExp
 habit:'nod'|'stretch'|'look'|'tea';pace:number
 sleep?:number;nativeBook?:boolean
}
const cast:Record<string,Persona>={
 chatgpt:{name:'银翼龙娘',trait:'专注，想通时轻轻点头',model:/chatgpt|(?:^|[^a-z])gpt|codex|(?:^|[^a-z0-9])o[134](?!\d)/i,habit:'nod',pace:285,sleep:4},
 claude:{name:'花笺大小姐',trait:'爱翻藏书，也爱下午茶',model:/claude|sonnet|opus|haiku|anthropic/i,habit:'tea',pace:345,sleep:6,nativeBook:true},
 deepseek:{name:'蓝鲸管家',trait:'细致周到，习惯顺手照料花草',model:/deep[-_ ]?seek|深度求索/i,habit:'tea',pace:315,sleep:4},
 gemini:{name:'星夜猫耳',trait:'好奇心强，喜欢拉同伴一起看星星',model:/gemini|双子座/i,habit:'look',pace:240,sleep:6},
 grok:{name:'蝶翼信使',trait:'活泼爱玩，把蝴蝶当成传信伙伴',model:/grok/i,habit:'stretch',pace:235},
 qwen:{name:'千问',trait:'好学，喜爱扇面上的诗画',model:/qwen|qwq|千问/i,habit:'nod',pace:275},
 glm:{name:'智谱',trait:'沉着，喜欢用一局棋理清思路',model:/glm|智谱|zhipu/i,habit:'look',pace:325},
 kimi:{name:'月光旅人',trait:'安静，喜欢点灯赏月',model:/kimi|moonshot|月之暗面/i,habit:'look',pace:355},
 doubao:{name:'豆包',trait:'活泼，喜欢给同伴演小偶戏',model:/doubao|豆包/i,habit:'stretch',pace:245},
 ernie:{name:'文心',trait:'温文细致，喜欢挥毫题字',model:/ernie|文心/i,habit:'tea',pace:350},
 minimax:{name:'MiniMax',trait:'热心爽快，总会给同伴留一片披萨',model:/mini[-_ ]?max/i,habit:'stretch',pace:250},
 hunyuan:{name:'混元',trait:'沉稳，擅长看风向放纸鸢',model:/hunyuan|混元/i,habit:'nod',pace:335},
 metamuse:{name:'Muse',trait:'爱观察，习惯把灵感画成速写',model:/meta[-_ ]?muse|llama/i,habit:'look',pace:290},
 mimo:{name:'MiMo',trait:'机敏好动，擅长调试小机关',model:/mimo/i,habit:'nod',pace:260},
 mistral:{name:'风之旅人',trait:'随性，喜欢让风车转起来',model:/mistral|mixtral|codestral|devstral/i,habit:'stretch',pace:265}
}
export const faces=Object.keys(cast)
export function personaOf(face?:string):Persona{
 return face&&Object.hasOwn(cast,face)?cast[face]:cast.chatgpt
}
export function family(model:string):string|undefined{
 // Match the actual model before any gateway/host prefix, e.g. codex/deepseek-v3.
 for(const part of model.split(/[/:]/).reverse()){
  const id=faces.find(f=>cast[f].model.test(part))
  if(id)return id
 }
}
export function personLabel(w:Worker){
 return (w.model||w.host||'型号未记录')+(w.instance?' · '+w.instance:'')
}

// Rank identical concurrent models by opaque handle, not their last update time.
// A stable room mark distinguishes the same model at two projects without exposing a path.
export function identify(workers:Worker[],path:string,other:Map<string,Set<string>>):Worker[]{
 const groups=new Map<string,string[]>()
 for(const w of workers)if(w.phase==='busy'){
  const model=w.model.toLowerCase()
  const ids=groups.get(model)||[]
  ids.push(w.key);groups.set(model,ids)
 }
 for(const ids of groups.values())ids.sort()
 const rooms=new Map<string,string>()
 for(const model of groups.keys()){
  const paths=other.get(model)
  if(paths?.size)rooms.set(model,String.fromCharCode(65+[...paths,path].sort().indexOf(path)))
 }
 return workers.map(w=>{
  if(w.phase!=='busy')return w
  const model=w.model.toLowerCase(),ids=groups.get(model)!
  const order=ids.length>1?String(ids.indexOf(w.key)+1):''
  const mark=(rooms.get(model)||'')+order
  const instance=w.child?'子'+mark:mark
  return instance?{...w,instance}:w
 })
}