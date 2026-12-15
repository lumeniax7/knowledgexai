"""Indexation + recherche hybride (sémantique multilingue + mots-clés BM25)."""
import os, re, sqlite3, threading
import numpy as np

DB = os.getenv("DB_PATH", "data/index.db")
MODEL = os.getenv("EMBED_MODEL", "paraphrase-multilingual-MiniLM-L12-v2")  # comprend le français
STOP = set("le la les un une des de du et ou en au aux sur dans avec pour par qui que quoi est a ce ces mon ma mes".split())
_model, _cache = None, None

def db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, check_same_thread=False)
    cols = [r[1] for r in c.execute("PRAGMA table_info(chunks)")]
    if cols and "ref" not in cols:  # ancien schéma : l'index est reconstructible
        c.executescript("DROP TABLE chunks; DROP TABLE fts; DROP TABLE files;")
    c.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, path TEXT, mtime TEXT, url TEXT);
    CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, file_id TEXT, ref TEXT, text TEXT, emb BLOB);
    CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
    """)
    return c

def embed(texts):
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL)
    return _model.encode(texts, normalize_embeddings=True, batch_size=32).astype("float32")

def chunk(text, size=900, overlap=150):
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()
    out, i = [], 0
    while i < len(text):
        j = min(i + size, len(text))
        if j < len(text):
            k = max(text.rfind("\n", i, j), text.rfind(". ", i, j))
            if k > i + size // 2:
                j = k + 1
        out.append(text[i:j].strip())
        if j >= len(text):
            break
        i = j - overlap
    return [c for c in out if len(c) >= 3]  # ne jamais perdre une formule ou une note courte

def build_parts(segments, path):
    """[(texte, ref)] -> [(ref, texte_indexé)] ; le chemin du fichier est indexé avec chaque passage."""
    return [(ref, f"Fichier : {path}" + (f" ({ref})" if ref else "") + f"\n{c}")
            for text, ref in segments for c in chunk(text)]

def _drop(c, fid):
    c.execute("DELETE FROM fts WHERE rowid IN (SELECT id FROM chunks WHERE file_id=?)", (fid,))
    c.execute("DELETE FROM chunks WHERE file_id=?", (fid,))
    c.execute("DELETE FROM files WHERE id=?", (fid,))

def sync(progress=lambda *a: None):
    """Incrémental : n'indexe que les fichiers nouveaux/modifiés, purge les supprimés."""
    global _cache
    from drive import service, list_files, download
    from extract import extract
    c, svc = db(), service()
    files = list_files(svc, os.environ["DRIVE_FOLDER_ID"])
    known = dict(c.execute("SELECT id, mtime FROM files"))
    for fid in set(known) - {f["id"] for f in files}:
        _drop(c, fid)
    todo = [f for f in files if known.get(f["id"]) != f["modifiedTime"]]
    for n, f in enumerate(todo, 1):
        progress(n, len(todo), f["path"])
        try:
            _drop(c, f["id"])
            parts = build_parts(extract(download(svc, f), f["ext"]), f["path"])
            if parts:
                for (ref, t), e in zip(parts, embed([t for _, t in parts])):
                    cur = c.execute("INSERT INTO chunks(file_id,ref,text,emb) VALUES(?,?,?,?)", (f["id"], ref, t, e.tobytes()))
                    c.execute("INSERT INTO fts(rowid,text) VALUES(?,?)", (cur.lastrowid, t))
            c.execute("INSERT INTO files VALUES(?,?,?,?)", (f["id"], f["path"], f["modifiedTime"], f.get("webViewLink", "")))
            c.commit()
        except Exception as e:  # un fichier illisible ne bloque pas le reste
            print("ERREUR", f["path"], e)  # TODO phase 4 : journal en base
    c.commit()
    _cache = None

def stats():
    c = db()
    return c.execute("SELECT COUNT(*) FROM files").fetchone()[0], c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

def search(q, k=8):
    global _cache
    c = db()
    if _cache is None:
        rows = c.execute("SELECT id, emb FROM chunks").fetchall()
        _cache = (np.array([r[0] for r in rows]),
                  np.vstack([np.frombuffer(r[1], dtype="float32") for r in rows])) if rows else (np.array([]), None)
    ids, M = _cache
    if not len(ids):
        return []
    sem = ids[np.argsort(-(M @ embed([q])[0]))[:40]].tolist()
    words = [w for w in re.findall(r"\w{2,}", q.lower()) if w not in STOP]
    kw = []
    if words:
        expr = " OR ".join(f'"{w}"*' for w in words)
        kw = [r[0] for r in c.execute("SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT 40", (expr,))]
    score = {}
    for lst in (sem, kw):  # fusion RRF
        for rank, i in enumerate(lst):
            score[i] = score.get(i, 0) + 1 / (60 + rank)
    out = []
    for i in sorted(score, key=score.get, reverse=True)[:k]:
        t, p, u, ref = c.execute("SELECT c.text, f.path, f.url, c.ref FROM chunks c JOIN files f ON f.id=c.file_id WHERE c.id=?", (i,)).fetchone()
        out.append({"file": p, "url": u, "ref": ref, "text": t})
    return out
