"""Indexation + recherche hybride (sémantique multilingue + mots-clés BM25)."""
import os, re, sqlite3, threading, time
import numpy as np

DB = os.getenv("DB_PATH", "data/index.db")
MODEL = os.getenv("EMBED_MODEL", "paraphrase-multilingual-MiniLM-L12-v2")  # comprend le français
STOP = set("le la les un une des de du et ou en au aux sur dans avec pour par qui que quoi est a ce ces mon ma mes".split())
_model, _cache = None, None

def db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, check_same_thread=False)
    cols = [r[1] for r in c.execute("PRAGMA table_info(chunks)")]
    if cols and "ref" not in cols:
        # Migration non destructive : garder les chunks, le FTS et les fichiers déjà indexés.
        c.execute("ALTER TABLE chunks ADD COLUMN ref TEXT")
    c.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, path TEXT, mtime TEXT, url TEXT);
    CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, file_id TEXT, ref TEXT, text TEXT, emb BLOB);
    CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
    CREATE TABLE IF NOT EXISTS failures(file_id TEXT PRIMARY KEY, path TEXT, stage TEXT, error TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS file_meta(id TEXT PRIMARY KEY, size TEXT, version TEXT, checksum TEXT, mime TEXT);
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

class SyncError(Exception):
    """Erreur bloquante de synchronisation (kind + message lisible, sans secret)."""
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind, self.message = kind, message

def _safe(e):
    return f"{type(e).__name__}: {str(e)[:200]}"

def meta_set(c, k, v):
    c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, v))
    c.commit()

def meta_get(c, k):
    r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else None

def record_error(msg):
    c = db(); meta_set(c, "last_error", f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}")

def _drop(c, fid):
    c.execute("DELETE FROM fts WHERE rowid IN (SELECT id FROM chunks WHERE file_id=?)", (fid,))
    c.execute("DELETE FROM chunks WHERE file_id=?", (fid,))
    c.execute("DELETE FROM files WHERE id=?", (fid,))
    c.execute("DELETE FROM file_meta WHERE id=?", (fid,))
    c.execute("DELETE FROM failures WHERE file_id=?", (fid,))

def _fail(c, r, f, stage, msg):
    """Enregistre l'échec sans retirer l'ancienne version indexée ; réessaiera au prochain passage."""
    c.execute("DELETE FROM failures WHERE file_id=?", (f["id"],))
    c.execute("INSERT INTO failures VALUES(?,?,?,?,?)", (f["id"], f["path"], stage, msg, time.strftime("%Y-%m-%d %H:%M:%S")))
    c.commit()
    r["failed"] += 1
    if len(r["errors"]) < 50:
        r["errors"].append({"path": f["path"], "stage": stage, "message": msg})
    print(f"ERREUR [{stage}] {f['path']} : {msg}")

def _summary(r, folder):
    if r["detected"] == 0:
        if r["unsupported"]:
            return "warn", (f"Dossier « {folder} » accessible, mais aucun des {r['unsupported']} fichiers n'est d'un format pris en charge "
                            f"({', '.join(f'{k}×{v}' for k, v in list(r['unsupported_ext'].items())[:6])}).")
        return "warn", f"Dossier « {folder} » accessible mais vide (aucun fichier, sous-dossiers compris). Vérifiez que les documents sont bien dans CE dossier."
    if r["todo"] == 0:
        return "ok", f"Index à jour : {r['detected']} fichiers détectés, aucun changement."
    if r["indexed"] == 0:
        last = r["errors"][-1] if r["errors"] else None
        return "error", (f"Aucun fichier indexé sur {r['todo']} traités : {r['failed']} en erreur, {r['empty']} sans texte exploitable."
                         + (f" Dernière erreur [{last['stage']}] : {last['message']}" if last else ""))
    lvl = "warn" if (r["failed"] or r["empty"]) else "ok"
    return lvl, (f"Terminé : {r['indexed']} fichiers indexés ({r['chunks']} passages), {r['empty']} sans texte exploitable, "
                 f"{r['failed']} en erreur, {r['unchanged']} inchangés.")

def sync(progress=lambda *a: None, report=None):
    """Incrémental : n'indexe que les fichiers nouveaux/modifiés, purge les supprimés. Remplit `report` en direct."""
    global _cache
    from drive import service, check_folder, list_files, download, DriveError, translate
    from extract import extract, ExtractError
    r = report if report is not None else {}
    r.clear()
    r.update(stage="connexion à Google Drive", detected=0, unsupported=0, unsupported_ext={}, todo=0, unchanged=0, deleted=0,
             downloaded=0, processed=0, indexed=0, empty=0, failed=0, chunks=0, current="", folder="", errors=[],
             level="info", message="")
    c = db()
    try:
        svc = service()
        r["stage"] = "vérification du dossier"
        folder = check_folder(svc, os.getenv("DRIVE_FOLDER_ID", "").strip())["name"]
        r["folder"] = folder
        r["stage"] = "listage des fichiers"
        ls = {}
        files = list_files(svc, os.environ["DRIVE_FOLDER_ID"].strip(), ls)
        r.update(detected=len(files), unsupported=ls["unsupported"], unsupported_ext=ls["unsupported_ext"])
        known = {row[0]: row[1:] for row in c.execute("SELECT id,mtime,path,url FROM files")}
        details = {row[0]: row[1:] for row in c.execute(
            "SELECT id,size,version,checksum,mime FROM file_meta")}
        gone = (set(known) | {x[0] for x in c.execute("SELECT file_id FROM failures")}) - {f["id"] for f in files}
        if gone and not files:
            # liste vide alors que l'index contient des fichiers : on ne purge pas sur un listage douteux
            print("AVERTISSEMENT : listage vide, purge de l'index ignorée")
        else:
            for fid in gone:
                _drop(c, fid)
            r["deleted"] = len(gone)
        def signature(f):
            return (str(f.get("size", "")), str(f.get("version", "")),
                    str(f.get("md5Checksum", "")), str(f.get("mimeType", "")))
        def changed(f):
            fid = f["id"]
            if (fid not in known or known[fid][0] != f.get("modifiedTime")
                    or known[fid][1] != f.get("path")
                    or known[fid][2] != f.get("webViewLink", "")):
                return True
            # Ancien index sans ces métadonnées : conserver sa compatibilité sur modifiedTime.
            return fid in details and tuple(details[fid]) != signature(f)
        todo = [f for f in files if changed(f)]
        r.update(todo=len(todo), unchanged=len(files) - len(todo))
        if todo:
            r["stage"] = "chargement du modèle d'embeddings"
            try:
                embed(["test"])
            except Exception as e:
                raise SyncError("embedding", f"Modèle d'embeddings indisponible ({_safe(e)}). Causes fréquentes : mémoire insuffisante "
                                             "(offre Render gratuite 512 Mo) ou téléchargement du modèle impossible. Voir les journaux Render.")
        r["stage"] = "indexation"
        for n, f in enumerate(todo, 1):
            progress(n, len(todo), f["path"])
            r["current"] = f["path"]
            r["processed"] = n
            try:
                data = download(svc, f)
            except Exception as e:
                err = translate(e, "download")
                _fail(c, r, f, "téléchargement", err.message if err else _safe(e)); continue
            r["downloaded"] += 1
            try:
                segs = extract(data, f["ext"])
            except ExtractError as e:
                _fail(c, r, f, "extraction", str(e)); continue
            except Exception as e:
                _fail(c, r, f, "extraction", _safe(e)); continue
            try:
                parts = build_parts(segs, f["path"])
                c.execute("SAVEPOINT replace_file")
                _drop(c, f["id"])
                if parts:
                    for (ref, t), e in zip(parts, embed([t for _, t in parts])):
                        cur = c.execute("INSERT INTO chunks(file_id,ref,text,emb) VALUES(?,?,?,?)", (f["id"], ref, t, e.tobytes()))
                        c.execute("INSERT INTO fts(rowid,text) VALUES(?,?)", (cur.lastrowid, t))
                    r["indexed"] += 1; r["chunks"] += len(parts)
                else:
                    r["empty"] += 1  # téléchargé et lu, mais aucun texte : jamais compté comme « indexé »
                c.execute("INSERT INTO files(id,path,mtime,url) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET path=excluded.path,mtime=excluded.mtime,url=excluded.url",
                          (f["id"], f["path"], f["modifiedTime"], f.get("webViewLink", "")))
                c.execute("INSERT OR REPLACE INTO file_meta(id,size,version,checksum,mime) VALUES(?,?,?,?,?)",
                          (f["id"], *signature(f)))
                c.execute("RELEASE SAVEPOINT replace_file")
                c.commit()
            except Exception as e:
                try:
                    c.execute("ROLLBACK TO SAVEPOINT replace_file")
                    c.execute("RELEASE SAVEPOINT replace_file")
                except sqlite3.Error:
                    c.rollback()
                _fail(c, r, f, "indexation", _safe(e))
        c.commit()
        _cache = None
        r["current"], r["stage"] = "", "terminé"
        r["level"], r["message"] = _summary(r, folder)
        meta_set(c, "last_sync", time.strftime("%Y-%m-%d %H:%M:%S"))
        meta_set(c, "last_error", "" if r["level"] != "error" else r["message"])
        return r
    except (DriveError, SyncError) as e:
        _cache = None
        r.update(stage="échec", level="error", message=e.message, kind=e.kind)
        raise
    except Exception as e:
        _cache = None
        err = translate(e)
        if err is None:
            raise
        r.update(stage="échec", level="error", message=err.message, kind=err.kind)
        raise err

def stats():
    c = db()
    q = lambda s: c.execute(s).fetchone()[0]
    total, indexed = q("SELECT COUNT(*) FROM files"), q("SELECT COUNT(DISTINCT file_id) FROM chunks")
    return {"files_total": total, "indexed": indexed, "empty": total - indexed, "failed": q("SELECT COUNT(*) FROM failures"),
            "chunks": q("SELECT COUNT(*) FROM chunks"), "last_sync": meta_get(c, "last_sync"), "last_error": meta_get(c, "last_error") or "",
            "failures": [dict(path=a, stage=b, message=m, at=t) for a, b, m, t in
                         c.execute("SELECT path, stage, error, at FROM failures ORDER BY at DESC LIMIT 20")]}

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
