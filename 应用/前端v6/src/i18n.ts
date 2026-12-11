import english from '../../文档/界面英文.json' with { type: 'json' };

const phrases:Record<string,string>=english;
export function uiLocale() {
  return typeof document!=='undefined' && document.documentElement.lang==='en' ? 'en' : 'zh-CN';
}
export function uiText(value:string):string;
export function uiText<T>(value:T):T;
export function uiText(value:unknown) {
  if(typeof value!=='string' || uiLocale()!=='en' || !value)return value;
  const key=value.trim(), translated=phrases[key];
  if(typeof translated!=='string')return value;
  const left=value.length-value.trimStart().length, right=value.length-value.trimEnd().length;
  return value.slice(0,left)+translated+(right?value.slice(-right):'');
}

