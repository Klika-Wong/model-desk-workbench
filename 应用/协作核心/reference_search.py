"""On-demand, project-bound retrieval. Only explicit use and independent review affect outcomes."""
from collections import Counter, defaultdict
import hashlib
from heapq import nlargest
from pathlib import Path
import re

from memory_flow import MemoryFlow, MEMORY_DIR_NAME, _unlinked
from pool_import import _sensitive_labels
from project_resources import discovery, learned_examples, reference_examples

PAGE = 6
ID = re.compile(r"[0-9a-f]{24}")


def _key(*values):
    return hashlib.sha256("\0".join(map(str,values)).encode()).hexdigest()[:24]


def record_use(db, task, references):
    """Same transaction as the claim-checked submission, including resubmissions."""
    if references is None:
        references = []
    if (not isinstance(references,list) or len(references)>3 or
            not all(isinstance(i,str) and ID.fullmatch(i) for i in references)):
        raise ValueError("最多关联三个检索结果 ID")
    if not references and not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_uses'").fetchone():
        return
    db.execute("CREATE TABLE IF NOT EXISTS reference_uses(task TEXT,item TEXT,PRIMARY KEY(task,item))")
    db.execute("DELETE FROM reference_uses WHERE task=?", (task,))
    db.executemany("INSERT INTO reference_uses VALUES(?,?)",[(task,i) for i in dict.fromkeys(references)])
    db.execute("DELETE FROM reference_uses WHERE rowid <= "
               "(SELECT rowid FROM reference_uses ORDER BY rowid DESC LIMIT 1 OFFSET 256)")


def _signals(exchange, topic):
    counts = defaultdict(Counter)
    ratings = {}
    with exchange.connect() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "reference_uses" in tables:
            for item,state in db.execute(
                    "SELECT u.item,t.state FROM reference_uses u JOIN tasks t ON t.id=u.task "
                    "WHERE t.state IN ('accepted','blocked')"):
                counts[item][state] += 1
        if "reference_ratings" in tables:
            ratings = dict(db.execute("SELECT item,rating FROM reference_ratings WHERE topic=?", (topic,)))
    return counts,ratings


def _normalize(text):
    return " ".join(text.casefold().split())


def _words(term):
    return list(dict.fromkeys([term, *re.findall(r"[^\W_]+",term)]))[:8]


def _relevance(term, words, title, extra, *, match_tags=True):
    name = _normalize(title)
    if term == name:
        return 5
    if term in name:
        return 4
    fields = [_normalize(v) for v in extra if v]
    if term in fields:
        return 3
    if any(term in f for f in fields):
        return 2
    if len(words)>1 and (match_tags or " " in term) and all(any(w in f for f in (name,*fields)) for w in words[1:]):
        return 2
    # Match tags in a natural-language goal, not an arbitrary one-character overlap.
    if not match_tags:
        return int(len(name)>=2 and name in term and
                   bool(re.search(r"(?<![a-z0-9_-])"+re.escape(name)+r"(?![a-z0-9_-])",term)))
    if any(len(f)>=2 and f in term for f in (name,*fields)):
        return 1
    return 0


def _candidates(exchange,term,memory,refresh):
    project = exchange.project
    words = _words(term)
    def make(kind, identity, title, outcome, extra, **details):
        strength = _relevance(term, words, title, extra)
        if strength and not _sensitive_labels(title,outcome,details.get("method")):
            return (strength,dict(id=_key(project,kind,identity),kind=kind,
                                 start=title[:120],end=outcome[:100]),details)

    for row in reference_examples(limit=32,include_tags=True):
        yield make("example",(row["start"],row["end"],row["shortcut"],row["detail"]),
                   row["start"],row["end"],[*row["tags"],row["end"],row["shortcut"],"工具组合"],
                   method=row["shortcut"],detail=row["detail"])
    for row in learned_examples(project,limit=24,include_tags=True,ranked=True):
        item = make("history",(row["method"],row["end"]),row["start"],row["end"],
                    [*row["tags"],row["method"]],method=row["method"])
        if item:
            item[1]["accepted_runs"] = row["accepted_runs"]
            yield item

    logs = Path(project)/MEMORY_DIR_NAME/"events"
    _unlinked(logs)
    if logs.is_dir() and any(logs.glob("*.jsonl")):
        labels = ["项目经验","经验","lesson","lessons"]
        for row in (memory or MemoryFlow(project)).lesson_previews([""] if term in labels else words):
            body = row["body"]
            if _sensitive_labels(row["title"],body):
                continue
            yield make("lesson",(row["entry_id"],row["seq"],row["title"],body),row["title"],body[:88],
                       [body,*labels],method=body,memory_id=row["entry_id"],truncated=bool(row["truncated"]))

    def manifests():
        # Match the desktop source catalog without hashing every shared folder on each keystroke.
        from skill_sharing import _registry, TARGETS
        _, shares = _registry(project)
        copies = {(TARGETS[host],name) for key in shares for host,_,name in [key.partition("/")]
                  if host in TARGETS and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}",name)}
        for skill in discovery(project,refresh=refresh):
            if skill["scope"] == "项目" and (skill["source"],skill["name"]) in copies:
                continue
            rank = _relevance(term,words,skill["name"],[skill["scope"],skill["source"]],match_tags=False)
            if rank:
                yield rank,skill
    # Bound filesystem checks even on large plugin collections. Never read SKILL.md bodies.
    for strength,row in nlargest(64,manifests(),key=lambda pair:pair[0]):
        path = Path(row["path"])
        try:
            _unlinked(path)
            stat = path.stat()
            if stat.st_nlink != 1 or not path.is_file():
                continue
        except (OSError, ValueError):
            continue
        source = row["scope"] if row["scope"]==row["source"] else row["scope"]+" · "+row["source"]
        yield make("skill",(path,stat.st_mtime_ns,stat.st_size),row["name"],source,
                   [row["scope"],row["source"]],path=str(path))


def search(exchange,query,*,offset=0,item_id="",refresh=False,memory=None):
    if not isinstance(query,str) or len(query)>160 or type(offset) is not int or offset<0:
        raise ValueError("检索词最多 160 字符，起点不能为负")
    if not isinstance(item_id,str) or (item_id and not ID.fullmatch(item_id)):
        raise ValueError("检索结果 ID 无效")
    term = _normalize(query)
    if not term:
        if item_id:
            raise ValueError("请带上原检索词")
        return dict(total=0,items=[],has_more=False)
    counts,ratings = _signals(exchange,_key(term))
    matches = {}
    for row in _candidates(exchange,term,memory,refresh):
        if not row:
            continue
        strength,preview,details = row
        key = preview["id"]
        if key in matches:
            continue
        accepted,blocked = counts[key]["accepted"],counts[key]["blocked"]
        rating = ratings.get(key,0)
        if rating:
            preview["rating"] = rating
        if accepted or blocked:
            preview.update(accepted=accepted,blocked=blocked)
        if item_id == key:
            return dict(item={**preview,**details})
        # Exact text tiers dominate. Sparse evidence has a deliberately small influence.
        prior = (accepted-blocked)/(accepted+blocked+4)
        if preview.get("accepted_runs"):
            n = preview["accepted_runs"]
            prior += .2*n/(n+4)
        matches[key] = (strength, rating, prior, preview)
    if item_id:
        raise ValueError("该结果已变化或失效，请重新检索")
    ordered = sorted(matches.values(),key=lambda r:r[:3],reverse=True)
    return dict(total=len(ordered),items=[r[3] for r in ordered[offset:offset+PAGE]],
                has_more=offset+PAGE<len(ordered))


def rate(exchange,query,item_id,rating,*,memory=None):
    if type(rating) is not int or rating not in (-1,0,1) or not item_id:
        raise ValueError("请选择有帮助、不适用或撤销")
    search(exchange,query,item_id=item_id,memory=memory)
    topic = _key(_normalize(query))
    with exchange.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS reference_ratings(topic TEXT,item TEXT,rating INTEGER,"
                   "PRIMARY KEY(topic,item))")
        if rating:
            db.execute("INSERT OR REPLACE INTO reference_ratings VALUES(?,?,?)",(topic,item_id,rating))
            db.execute("DELETE FROM reference_ratings WHERE rowid <= "
                       "(SELECT rowid FROM reference_ratings ORDER BY rowid DESC LIMIT 1 OFFSET 128)")
        else:
            db.execute("DELETE FROM reference_ratings WHERE topic=? AND item=?", (topic,item_id))
    return dict(rating=rating)
