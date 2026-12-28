"""Conservative checks on requested facts, using source text without citation indices."""
import re

from knowledge_verify import missing_attribute

_NUMBER = r"(?:\d+(?:[,.]\d+)*|[一二三四五六七八九十百千万两零〇]+)"
_UNITS = (
    (r"GB|GiB|MB|MiB|KB|字节", r"[KMGT]i?B|字节|兆|吉字节"),
    (r"毫秒|分钟|秒钟?|小时|天|周|个月|年", r"ms\b|[smh]\b|毫秒|分钟?|秒钟?|小时|天|周|个月|年"),
    (r"%|％|百分比|比例|百分之", r"[%％]|成"),
    (r"万元|美元|元|块钱", r"万元|美元|元|块钱"),
)
# Fields with very different semantics even in documents about the same object.
_FIELDS = (
    (r"快捷键|组合键",r"快捷键|组合键|ctrl|shift|alt|cmd|⌘|F\d+\b"),
    (r"分辨率",r"分辨率|\d+\s*[x×*]\s*\d+"),
    (r"备份",r"备份|备存|副本|backup"),
    (r"显存",r"显存|VRAM|GPU 内存"),
    (r"总容量|总大小|总空间",r"总容量|总大小|总空间|累计|合计|总计|共占|总共"),
    (r"排序|先后顺序",r"顺序|排序|先后|排列|拖动|依次|先.+再|之后|前面|后面|按序"),
    (r"失效|有效期|过期",r"有效|期限|过期|失效|到期|超时|ttl"),
    (r"吞吐|每秒",r"每秒|吞吐|/s\b|qps|rps"),
    (r"屏幕尺寸",r"寸|英寸|屏幕尺寸"),
    (r"默认值|缺省值",r"默认|缺省|不指定|未指定|省略|初始值"),
)
_DATE = r"哪天|哪一天|几月几[日号]|具体日期|确切日期"
_COUNT = r"(?:多少|(?<![好那这])几)(个|名|份|行|台|项|次|页|条|人|字(?!节)|种|层|组|家|套|张|款|位)"
_UNLIMITED = r"不限|没有限制|无上限|不限制|无限制|不设上限|无时间限制"


def parts(query):
    return [p for p in re.split(r'[？?；;。！\n]', query) if p.strip()]


_FACTS = (
    (r'实测|压测|基准测试|测试环境', r'实测|测得|压测|基准测试|测试环境|测试结果|测量|实验结果'),
    (r'审校|校对人|审核人|审批人|签字人',r'审校|校对|审核|审批|签字'),
    (r'截止日|截至哪|截止时间|截止到',r'截止|截至|到期|有效期'),
    (r'最早合并|提交哈希|提交号',r'\b[a-f0-9]{7,40}\b'),
    (r'试点|试用名单',r'试点|试用名单'),
    (r'配额|额度',r'配额|额度|免费量|上限'),
    (r'保质期|能保存多久|保存期限',r'保质|保存|存放|冷藏|冷冻|储存'),
    (r'热量|卡路里|千卡|能量值',r'千卡|大卡|热量|卡路里|kcal|千焦'),
    (r'总耗时|总时长|全程多久|一共要多久',r'总共|总计|全程|总耗时|总时长|一共|合计'),
    (r'成本|总价|单价|预算|花多少钱',r'免费|成本|价格|元|￥|¥|预算'),
    (r'哪一版|版本号',r'版本|版号|\d+\.\d+|v\d+'),
    (r'百分之多少|百分比|占比多少', r'\d+(?:\.\d+)?\s*[%％]|百分之'+_NUMBER),
    (r'姓名|全名|负责人是谁|谁负责|由谁负责', r'姓名|全名|负责|联系人|作者|署名|维护人|维护者|名叫'),
    (r'编号|序列号|订单号|单号|批号|错误码', r'编号|序列号|订单号|单号|批号|错误码|code\b|id\b|[A-Z]+[-_]\d+'),
    (r'哪个目录|哪个文件夹|保存路径|绝对路径|什么路径', r'目录|文件夹|路径|(?:[a-zA-Z]:|~|\.)[/\\]|/[\w-]+/'),
    (r'厂商|制造商|生产商', r'厂商|制造商|生产商|出品|品牌'),
    (r'版本号|最低版本|哪个版本', r'版本|版号|\d+\.\d+|v\d+'),
)


def _absent_fact(q, evidence):
    """Match the actual requested field, ignoring examples and incidental counts in the question."""
    for asks, supports in _FACTS:
        if re.search(asks, q) and not re.search(supports, evidence, re.I):
            return True
    # A named object after a classifier should leave a lexical trace in the cited text.
    for noun in re.findall(r'哪(?:款|次|场|台|位|家|座|辆|支|本|份)([\u3400-\u9fff]{2,12})', q):
        noun = re.split(r'上|中|里|来|进行|负责|使用|测试|验证|提供|的', noun)[0]
        if len(noun)>=2 and not any(noun[i:i+2] in evidence for i in range(len(noun)-1)):
            return True
    return False


def _unverified(question, evidence):
    q = question.strip()
    if missing_attribute(q, evidence) or _absent_fact(q, evidence):
        return True
    if re.search(_DATE, q) and not re.search(r"\d{1,2}(?:月|[./-])\d{1,2}|[一二三四五六七八九十]+月.{1,3}[日号]", evidence):
        return True
    if re.search(r"多少钱|金额|费用|价格|售价|单价|价钱", q) and not re.search(
            r"\d[\d,.]*\s*[美欧日万]?元|[￥¥$]\s*\d|免费|免收|不收费|无偿|零元|人民币\s*\d", evidence):
        return True
    for key, required in _FIELDS:
        if re.search(key, q, re.I) and not re.search(required, evidence, re.I):
            return True
    if re.search(r'多少|几[个名份行台项次页条人字种层组家套张款位天秒分年]|多长|多久|上限|比例|多大|多快', q):
        unlimited = re.search(_UNLIMITED, evidence)
        for asked, allowed in _UNITS:
            match = r'(?:多少|几|多长|用时|耗时|需时|至少|最多)\s*(?:'+asked+r')'
            if re.search(match, q, re.I) or ('%' in asked and re.search(r'比例|百分比', q)):
                if not unlimited and not re.search(_NUMBER+r"\s*(?:"+allowed+r")", evidence, re.I):
                    return True
        for unit in re.findall(_COUNT, q):
            if not unlimited and not re.search(_NUMBER+r"\s*"+unit, evidence):
                return True
        if '多少' in q and not unlimited and not re.search(_NUMBER+r'|免费|免收', evidence):
            return True
    return False


def unsupported(query, excerpts, titles=()):
    # Never use the user's question, markdown link targets, or reference numbers as evidence.
    body = '\n'.join(re.sub(r'\]\([^)]+\)', ']', text) for text in excerpts)
    if not body.strip():
        return True
    for q in parts(query):
        if _unverified(q, body):
            return True
    # Version and platform constraints must be witnessed, including both sides of comparisons.
    versions = re.findall(r'(?<![\w.])v\d+(?:\.\d+)*\b|(?<![a-z])(?:macOS|Windows|Linux|Android|iOS)(?![a-z])', query, re.I|re.ASCII)
    if any(not re.search(r'\b'+re.escape(v)+r'\b',body+' '+' '.join(titles),re.I|re.ASCII) for v in versions):
        return True
    for name in re.findall(r'[\x60“]([^\x60”\n]{2,70})[\x60”]',query):
        if name.isascii() and name.casefold() not in body.casefold():
            return True
    return False

def unsupported_date(query, answer, sources):
    """A specification date in another reference is not a cited release date."""
    if not re.search(_DATE, query):
        return False
    dates = re.findall(r'\d{4}[-./年]\d{1,2}[-./月]\d{1,2}', answer)
    refs = {int(n) for n in re.findall(r'\[([1-5])\]', answer)}
    for date in dates:
        if not any(date in line and ('发布' not in query or re.search(r'发布|上线|发行|推出', line))
                   for i, src in enumerate(sources, 1) if i in refs for line in src['text'].splitlines()):
            return True
    return False


def unsupported_citation(query, answer, sources):
    """Apply field checks even to free-text answers. Use cited originals only."""
    if not answer or not (_ASK_FIELD.search(query) or _MEASUREMENT.search(query)):
        return False
    refs = {int(n) for n in re.findall(r'\[([1-5])\]', answer)}
    if not refs:
        return False
    body = '\n'.join(s['text'] for i,s in enumerate(sources,1) if i in refs)
    return _absent_fact(query,body) or missing_value(query, answer)


_ASK_FIELD = re.compile(r'多少|谁|哪些|哪家|哪[个位次款本种家台]|多久|什么|怎样|怎么|如何|几[个秒天分]|能否|有没有|是否|名字|写出来|列出|排名|排出')


# Groups distinguish dimensions with the same unit, and measurements from nominal values.
_MEASUREMENT = re.compile(r'几(?:毫米|厘米|公斤|毫升|瓦|度|千克|克)|多厚|多宽|多高|多重|多深|多大|多长时间')
_SCALAR_FIELDS = (
    (r'厚度|多厚', r'厚度|厚片|厚薄|厚约|厚为|厚'),
    (r'直径|口径', r'直径|口径|Φ|φ'),
    (r'半径', r'半径'),
    (r'高度|多高', r'高度|高约|高为|高出|长宽高|[米m]高|高(?:数|达|约为)?[一二三四五六七八九十百千万0-9]|高.{0,9}\d+\s*(?:千米|公里|米|km|m)'),
    (r'深度|多深', r'深度|深约|深为|[米m]深'),
    (r'净重|净含量|净成品|成品重量|出成率', r'净重|净含量|成品|出成率|制成|做出|做成|产出'),
    (r'耗电|度电|用电量',r'度电|千瓦时|kwh|耗电|用电量'),
    (r'电压',r'电压|伏特|\d\s*V\b'),
    (r'功率|多少瓦',r'功率|瓦特|\d\s*[k千]?[w瓦]'),
    (r'工作压力|千帕|压强',r'压力值|工作压力|压强|千帕|kpa|mpa|气压'),
    (r'蛋白质|脂肪含量|碳水化合物|钠含量|膳食纤维',None),
    (r'实测|测得|测量数据',r'测得|测量|实测|检测|测出'),
)
_TEXT_FIELDS = (
    (r'条形码|条码|商品编码',r'条码|条形码|商品编码|EAN|UPC'),
    (r'品种|种属|学名',r'品种|种属|学名|拉丁名'),
    (r'生产日期|出厂日期',r'生产日期|出厂日期|生产于|出厂于'),
    (r'生产厂家|出品方|制造商|供应商',r'生产厂家|厂商|出品方|制造商|供应商|生产商'),
    (r'产区|原产地|产自哪里',r'产区|产地|产自|出产'),
    (r'保修|质保',r'保修|质保'),
    (r'作者|摄影师|发明人|设计者|创始人',r'作者|摄影|拍摄|发明|设计者|创始人|署名'),
)


def missing_value(q, answer):
    """Do not accept width for thickness, wattage for consumption, or unrelated list amounts."""
    clean=re.sub(r'\[\d+\]|\]\([^)]+\)|[*_\x60]', '',answer)
    for trigger,labels in _TEXT_FIELDS:
        if re.search(trigger,q) and not re.search(labels,clean,re.I):
            if '作者' in q and not re.search(r'谁|姓名|名字|哪位|叫什么|署名',q):
                continue
            return True
    if not (_MEASUREMENT.search(q) or re.search(r'多少|数值|几[度瓦]|精确|实测值|净含量',q)):
        return False
    clauses=re.split(r'[\n。；！？]',clean)
    for trigger,labels in _SCALAR_FIELDS:
        match=re.search(trigger,q)
        if not match:
            continue
        # A dimension mentioned only as input is not the missing output.
        if re.match(r'\s*(?:为|是|约)?\s*\d',q[match.end():]):
            continue
        label=labels or re.escape(match.group())
        if not any(re.search(label,line,re.I) and re.search(_NUMBER,line) for line in clauses):
            return True
    return False
