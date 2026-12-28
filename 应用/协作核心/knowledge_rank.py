"""Keyword index, weighted reciprocal ranks and one-hop evidence selection."""
import re
import sqlite3

WORDS = re.compile(r"[\u3400-\u9fff]+|[a-z0-9_.-]+", re.I)
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")


def terms(text):
    words = set()
    for word in WORDS.findall(text.casefold()):
        if word[0].isascii() or len(word) < 2:
            words.add(word)
        else:
            words.update(word[i:i+2] for i in range(len(word)-1))
    return words


def identifiers(text):
    result = set()
    for value in IDENTIFIER.findall(text):
        word = value.rstrip(".-")
        if "_" in word or "." in word or re.fullmatch(r"[a-z]+[A-Z][A-Za-z0-9]*", word):
            result.add(word.casefold())
    return result


def _tokens(text):
    # Encode literal terms so punctuation in identifiers cannot become MATCH syntax.
    return ["w" + word.encode().hex() for word in sorted(terms(text))]


def _index(db, rows):
    db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS library_fts USING fts5(
        path UNINDEXED, version UNINDEXED, n UNINDEXED, title, body)""")
    existing = {(r[1], r[2], r[3]): r[0] for r in db.execute(
        "SELECT rowid,path,version,n FROM library_fts")}
    new = []
    for row in rows:
        key = (row["path"], row["version"], row["n"])
        if existing.pop(key, None) is None:
            new.append((*key, " ".join(_tokens(row["title"])), " ".join(_tokens(row["text"]))))
    db.executemany("DELETE FROM library_fts WHERE rowid=?", ((i,) for i in existing.values()))
    db.executemany("INSERT INTO library_fts VALUES(?,?,?,?,?)", new)


def clear_index(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='library_fts'").fetchone():
        db.execute("DROP TABLE library_fts")


def lexical(db, rows, query):
    try:
        _index(db, rows)
        tokens = _tokens(query)
        if not tokens:
            return [], ""
        positions = {(row["path"],row["n"]): i for i,row in enumerate(rows)}
        hits = db.execute("""SELECT path,n FROM library_fts WHERE library_fts MATCH ?
            ORDER BY bm25(library_fts,0,0,0,2,1),path,n LIMIT 5""", (" OR ".join(tokens),))
        return [positions[(path,n)] for path,n in hits], ""
    except sqlite3.OperationalError as exc:
        if "no such module: fts5" not in str(exc).lower():
            raise
        words = terms(query)
        scores = [2 * len(words & terms(r["title"])) + len(words & terms(r["text"])) for r in rows]
        return sorted((i for i,v in enumerate(scores) if v), key=scores.__getitem__, reverse=True)[:5], \
            "当前 SQLite 缺少 FTS5，已使用词项匹配"


def weighted(lex, semantic):
    scores = {idx: 0.25/(2+rank) for rank,idx in enumerate(lex[:5])}
    for rank,idx in enumerate(semantic[:12]):
        scores[idx] = scores.get(idx,0) + 1/(2+rank)
    return sorted(scores, key=scores.get, reverse=True)


def select(rows, query, lex, semantic):
    """Promote explicit evidence. Follow only direct references inside this snapshot."""
    ranked = weighted(lex, semantic)
    titles = {}
    codes = {}
    for i,row in enumerate(rows):
        title = row["title"].strip().casefold()
        if len(title) >= 3:
            titles.setdefault(title, []).append(i)
        for key in identifiers(row["text"]):
            codes.setdefault(key, []).append(i)
    order = {idx: pos for pos,idx in enumerate(ranked)}

    def unique(hits):
        # Ambiguous references keep their original retrieval order.
        if hits and len({rows[i]["path"] for i in hits}) == 1:
            return [min(hits,key=lambda i:order.get(i,len(order)))]
        return []

    folded = query.casefold()
    anchors = []
    for key in sorted(identifiers(query),key=folded.find):
        anchors.extend(unique(codes.get(key)))
    # A lone product name often matches a general overview instead of a specific note.
    named = [t for t in titles if t in folded]
    named = [t for t in named if not any(t != other and t in other for other in named)]
    for title in sorted(named, key=folded.find):
        if len(named)>1 or f"《{title}》" in folded or query.casefold()==title:
            anchors.extend(unique(titles[title]))
    primary = list(dict.fromkeys(anchors + ranked))
    if not primary:
        return []
    first = primary[0]
    body = rows[first]["text"].casefold()
    linked = []
    for title,hits in titles.items():
        if title in body and title != rows[first]["title"].casefold():
            linked.extend(unique(hits))
    for key in sorted(identifiers(rows[first]["text"]) - identifiers(query)):
        linked.extend(unique([i for i in codes[key] if rows[i]["path"] != rows[first]["path"]]))
    linked = sorted(set(linked)-set(anchors)-{first}, key=lambda i:(order.get(i,len(order)),i))
    return list(dict.fromkeys(anchors + [first] + linked[:2] + primary))[:5]
