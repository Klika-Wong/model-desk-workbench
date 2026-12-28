"""Literal vetoes for two named offers. Silence alone must never veto an offer."""
import re

# Canonicalize only common aliases; evaluate the text of each offer separately.
ALIASES=(("夜晚|晚上|夜里","夜间"),("留宿|住宿","过夜"),("仅可|只能|只可","仅"),
         ("周天|星期日","周日"),("星期六","周六"),("刷银行卡","刷卡"),
         ("竖放|竖直","直立"),("横放","水平放置"),("下雨天|下雨","雨天"),
         ("可折叠","折叠"),("不收取费用|免票","免费"))
NEG=re.compile(r"(?:拒绝接收|拒收|不允许|不具备|不配备|不可|不支持|不提供|不含|没有|不能|禁止|不设|不带|未配备|无法|不接受|不开放|不接待|不办理|不配|并非|不是|无)([\u4e00-\u9fffA-Za-z0-9]{2,12})")
CLOSED=re.compile(r"(?:停业|关闭|关门|休息|闭馆|闭园|停运|停开|停产|暂停|不营业|不开放|不可用)")
TIME=re.compile(r"周[一二三四五六日末]|工作日|夜间|清晨|早上|上午|下午|白天|雨天")
EXCLUSIVE=(("过夜","日间使用"),("热水","冷水"),("刷卡","现金"),("初学者","高级学员"),
           ("单间","多人间"),("直立","水平放置"),("离线","在线"),("双面","单面"),
           ("夜间","白天"),("夜间","上午"),("周末","工作日"),("免费","收费"))


def normalize(s):
    for pattern,v in ALIASES:
        s=re.sub(pattern,v,s)
    return s


def conflict(query,body):
    need=normalize(query)
    # A negative preference or an alternative does not express a positive requirement.
    if re.search(r"不需要|无需|不用|不带|不要求|不必|不限|不考虑|无须|或者|任选|不想|不要|不得",need):
        return ""
    for raw in re.split(r"[，。；,;！\n]",body):
        clause=normalize(raw)
        if re.search(r"暂停|停用|不受理|已取消|停止服务",clause) and len(clause)>3 and clause[:2] in need:
            return raw
        if re.search("除非|例外|除外|以外|但可|也可|或是|无须|无需|不再禁止",clause):
            continue
        for m in NEG.finditer(clause):
            obj=re.sub(r"^(?:使用|携带|提供|办理|接收|进入|进行|自带|安排|带|借|用|带上)","",m[1])
            if len(obj)>=2 and (obj in need or obj[:2] in need and len(obj)<=4 and obj[-1] in "的者用等"):
                return raw
        for t in TIME.findall(need):
            if t in clause and CLOSED.search(clause):
                return raw
        for a,b in EXCLUSIVE:
            for required,opposite in ((a,b),(b,a)):
                if required in need and opposite not in need and opposite in clause:
                    if re.search(r"(?:只|仅|必须|限|须|统一|一律|要求).{0,6}"+opposite,clause):
                        return raw
        if "免费" in need and re.search(r"^(?:必须|需要|需|按次|现场)?(?:收费|付费)",clause):
            return raw
        if "防水" in need and re.search("会渗漏|会进水|遇水容易湿透",clause):
            return raw
        if "防风" in need and re.search("挡不住.{0,2}风",clause):
            return raw
        limit=re.search(r"(?:只限|只能|仅限|仅可|只在|仅在)(周[一二三四五六日]|工作日|周末|白天|夜间)(?:使用|开放|营业|入场|供应|接待|办理|$)",clause)
        if limit and limit[1] not in need:
            days={"工作日":set("一二三四五"),"周末":set("六日")}
            day=lambda x: days.get(x,{x[-1]} if x.startswith("周") else set())
            if any(day(t) and day(limit[1]) and day(t).isdisjoint(day(limit[1])) for t in TIME.findall(need)):
                return raw
        if "周六" in need or "周日" in need:
            if re.search("周末(?:停|关|闭|休)",clause) or re.search("(仅|只限)工作日",clause):
                return raw
        for amount,unit in re.findall(r"(?:至少|容纳|需要|坐满|可坐|满)(\d+)(人|位|件|台|个)",need):
            cap=re.search(r"(?:上限|最多|至多|仅能|限额)(?:为|容纳|坐|接待|可坐)?(\d+)"+unit,clause)
            if cap and int(cap[1])<int(amount):
                return raw
    return ""


def both_excluded(query,items):
    if len(items)<2 or not re.search(r"符合|满足|可行|适合|合适|可用|可选|可以|能否|选哪|达标|要求|必须|需要|能用|哪些|哪个",query):
        return None
    bodies=[re.sub(r"^# .+?\n","",s["text"]).strip() for s in items[:2]]
    need=query
    for s in items[:2]:
        need=need.replace(s['title'],"")
    clauses=[conflict(need,body) for body in bodies]
    if not all(clauses):
        return None
    return "两项都不符合要求。\n"+"\n".join(
        f"《{s['title']}》{body} [{i}]" for i,(s,body) in enumerate(zip(items,bodies),1))
