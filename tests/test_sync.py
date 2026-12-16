"""Synchronisation Drive (MOCKÉE : aucun accès réseau, aucun identifiant Google réel) et diagnostic."""
import os, json, time, hashlib, shutil
os.environ.setdefault("DB_PATH", "/tmp/audit/test_sync_boot.db")
os.environ["APP_PASSWORD"] = "secret"
import numpy as np, pytest
import index, drive, extract as ex, app as appmod
from drive import DriveError
from fastapi.testclient import TestClient

H = {"X-Token": "secret"}

def fake(texts):
    out = []
    for x in texts:
        v = np.zeros(384, "float32")
        for w in x.lower().split(): v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 384] += 1
        out.append(v / (np.linalg.norm(v) or 1))
    return np.array(out)

def F(i, name, mtime="t1", ext=None):
    return {"id": i, "name": name, "path": name, "ext": ext or name.rsplit(".", 1)[-1], "mimeType": "x", "modifiedTime": mtime, "webViewLink": ""}

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(index, "DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(index, "embed", fake)
    monkeypatch.setattr(index, "_cache", None)
    monkeypatch.setenv("DRIVE_FOLDER_ID", "ROOT")
    class E:
        files, texts, folder = [], {}, {"name": "Biblio", "mimeType": drive.FOLDER}
    e = E(); e.files = []; e.texts = {}
    monkeypatch.setattr(drive, "service", lambda: object())
    monkeypatch.setattr(drive, "check_folder", lambda s, f: e.folder)
    monkeypatch.setattr(drive, "list_files", lambda s, r, st=None: (st.update(folders=1, unsupported=e.__dict__.get("unsup", 0), unsupported_ext=e.__dict__.get("unsup_ext", {})) if st is not None else None) or e.files)
    monkeypatch.setattr(drive, "download", lambda s, f: e.texts[f["id"]] if not isinstance(e.texts[f["id"]], Exception) else (_ for _ in ()).throw(e.texts[f["id"]]))
    return e

def run(): 
    r = {}; index.sync(report=r); return r

# --- 1 / 2 / 5 : configuration, JSON, dossier ---------------------------------
def test_env_sa_file_absent(monkeypatch):
    monkeypatch.delenv("GOOGLE_SA_FILE", raising=False)
    with pytest.raises(DriveError) as e: drive.service()
    assert e.value.kind == "config" and "GOOGLE_SA_FILE" in e.value.message

def test_chemin_json_inexistant(monkeypatch):
    monkeypatch.setenv("GOOGLE_SA_FILE", "/nope/sa.json")
    with pytest.raises(DriveError, match="/etc/secrets"): drive.service()

def test_json_invalide_sans_fuite(monkeypatch, tmp_path):
    p = tmp_path / "sa.json"; p.write_text('{"private_key": "TOP-SECRET-KEY", "client_email": "a@b.c"')
    monkeypatch.setenv("GOOGLE_SA_FILE", str(p))
    with pytest.raises(DriveError) as e: drive.service()
    assert e.value.kind == "config" and "TOP-SECRET-KEY" not in e.value.message

def test_dossier_non_partage_404():
    from googleapiclient.errors import HttpError
    import httplib2
    class Req:
        def execute(s): raise HttpError(httplib2.Response({"status": 404}), b'{"error":{"message":"File not found"}}')
    class Fs:
        def get(s, **k): return Req()
    class Svc:
        def files(s): return Fs()
    with pytest.raises(DriveError) as e: drive.check_folder(Svc(), "X")
    assert e.value.kind == "folder" and "partag" in e.value.message

# --- 4 : pagination + récursivité + filtres ------------------------------------
def test_pagination_recursion_filtres():
    class Req:
        def __init__(s, r): s.r = r
        def execute(s): return s.r
    class Fs:
        def list(s, **kw):
            q, tok = kw["q"], kw["pageToken"]
            if "'ROOT'" in q:
                return Req({"files": [{"id": "d", "name": "sub", "mimeType": drive.FOLDER}, {"id": "a", "name": "a.pdf", "mimeType": "p", "modifiedTime": "t"}], "nextPageToken": "P2"}) if tok is None \
                    else Req({"files": [{"id": "b", "name": "b.docx", "mimeType": "x", "modifiedTime": "t"}]})
            return Req({"files": [{"id": "c", "name": "c.xlsx", "mimeType": "x", "modifiedTime": "t"}, {"id": "t", "name": "~$t.docx", "mimeType": "x"},
                                  {"id": "w", "name": "app.js", "mimeType": "x"}, {"id": "g", "name": "Budget", "mimeType": "application/vnd.google-apps.spreadsheet", "modifiedTime": "t"}]})
    class Svc:
        def files(s): return Fs()
    st = {}
    r = drive.list_files(Svc(), "ROOT", st)
    assert sorted(f["path"] for f in r) == ["a.pdf", "b.docx", "sub/Budget", "sub/c.xlsx"]
    assert st["unsupported"] == 1 and st["unsupported_ext"] == {"js": 1} and st["folders"] == 2

# --- 3 : liste vide != « Terminé » ---------------------------------------------
def test_dossier_vide_explique(env):
    r = run()
    assert r["level"] == "warn" and "vide" in r["message"] and r["detected"] == 0
    assert index.stats()["indexed"] == 0

def test_dossier_sans_format_supporte(env):
    env.unsup, env.unsup_ext = 3, {"dwg": 3}
    r = run()
    assert r["level"] == "warn" and "format" in r["message"] and "dwg" in r["message"]

# --- 7 / 8 / 9 : extraction, vide, chunks, SQLite ------------------------------
def test_indexation_nominale_compteurs(env):
    env.files = [F("1", "a.txt"), F("2", "b.txt")]
    env.texts = {"1": b"Tisane de gingembre contre les maux de tete.", "2": b"Budget annuel 2026 : formule SOUS.TOTAL"}
    r = run()
    s = index.stats()
    assert (r["detected"], r["downloaded"], r["indexed"], r["failed"], r["empty"]) == (2, 2, 2, 0, 0)
    assert s["indexed"] == 2 and s["chunks"] == r["chunks"] >= 2 and r["level"] == "ok"
    assert index.search("gingembre")[0]["file"] == "a.txt"          # 12 : lexicale ; 13 : voir test_app (embeddings factices)

def test_fichier_sans_texte_pas_compte_indexe(env):
    env.files = [F("1", "vide.txt")]; env.texts = {"1": b"   \n  "}
    r = run()
    assert r["empty"] == 1 and r["indexed"] == 0 and r["level"] == "error"
    s = index.stats(); assert s["indexed"] == 0 and s["empty"] == 1

# --- erreurs visibles + retentées ----------------------------------------------
def test_erreur_telechargement_visible_et_retentee(env):
    env.files = [F("1", "a.txt")]; env.texts = {"1": DriveError("download", "Quota Google Drive dépassé")}
    r = run()
    assert r["failed"] == 1 and r["level"] == "error" and "Quota" in r["message"]
    s = index.stats(); assert s["failed"] == 1 and s["failures"][0]["stage"] == "téléchargement"
    env.texts = {"1": b"contenu valide maintenant"}                   # 10 bis : nouvelle indexation après erreur
    r = run()
    assert r["indexed"] == 1 and index.stats()["failed"] == 0

def test_erreur_extraction_message_clair(env):
    env.files = [F("1", "x.docx")]; env.texts = {"1": b"pas un docx"}
    r = run()
    assert r["failed"] == 1 and r["errors"][0]["stage"] == "extraction" and "corrompu" in r["errors"][0]["message"]

def test_modele_embeddings_indisponible_bloquant(env, monkeypatch):
    env.files = [F("1", "a.txt")]; env.texts = {"1": b"texte"}
    def boom(t): raise MemoryError("oom")
    monkeypatch.setattr(index, "embed", boom)
    with pytest.raises(index.SyncError) as e: index.sync()
    assert e.value.kind == "embedding" and "mémoire" in e.value.message

# --- 10 / 11 : incrémental, modification, suppression -------------------------
def test_incremental_modification_suppression(env, monkeypatch):
    env.files = [F("1", "a.txt"), F("2", "b.txt")]
    env.texts = {"1": b"version un du document", "2": b"document deux"}
    run()
    calls = []
    orig = drive.download; monkeypatch.setattr(drive, "download", lambda s, f: calls.append(f["id"]) or orig(s, f))
    r = run(); assert calls == [] and r["unchanged"] == 2 and "à jour" in r["message"]   # inchangés : rien retraité
    env.files = [F("1", "a.txt", "t2")]; env.texts["1"] = b"version deux entierement nouvelle"   # a modifié, b supprimé
    r = run()
    assert calls == ["1"] and r["deleted"] == 1
    assert index.search("nouvelle")[0]["file"] == "a.txt" and index.stats()["files_total"] == 1
    assert all("version un" not in h["text"] for h in index.search("version"))

def test_liste_vide_inattendue_ne_purge_pas(env):
    env.files = [F("1", "a.txt")]; env.texts = {"1": b"contenu important"}
    run(); env.files = []
    r = run()
    assert index.stats()["indexed"] == 1 and r["level"] == "warn"

def test_echec_retraitement_conserve_ancienne_version(env):
    env.files = [F("1", "a.txt", "t1")]; env.texts = {"1": b"ancienne version encore valide"}
    run()
    env.files = [F("1", "a.txt", "t2")]; env.texts = {"1": DriveError("download", "échec simulé")}
    r = run()
    assert r["failed"] == 1 and index.stats()["indexed"] == 1
    assert index.search("ancienne version")[0]["file"] == "a.txt"

def test_detecte_version_meme_si_mtime_identique(env):
    f = F("1", "a.txt", "t1"); f.update(version="1", size="10", md5Checksum="abc")
    env.files = [f]; env.texts = {"1": b"contenu ancien"}; run()
    newer = dict(f, version="2", md5Checksum="def")
    env.files = [newer]; env.texts["1"] = b"contenu nouveau"
    r = run()
    assert r["downloaded"] == 1 and r["indexed"] == 1
    assert index.search("nouveau")[0]["file"] == "a.txt"

# --- OCR indisponible : erreur explicite, pas un faux « vide » -----------------
def test_ocr_indisponible_explicite(monkeypatch):
    from PIL import Image
    import io
    monkeypatch.setattr(shutil, "which", lambda n: None)
    b = io.BytesIO(); Image.new("RGB", (200, 80), "white").save(b, "PDF")
    with pytest.raises(ex.ExtractError, match="Tesseract"): ex.extract(b.getvalue(), "pdf")
    b = io.BytesIO(); Image.new("RGB", (200, 80), "white").save(b, "PNG")
    with pytest.raises(ex.ExtractError, match="Tesseract"): ex.extract(b.getvalue(), "png")

# --- API : statut, diagnostic, protection --------------------------------------
@pytest.fixture
def client(env): 
    appmod.fails.clear(); appmod.state.update(running=False, msg="", level="idle", kind="", report={})
    return TestClient(appmod.app)

def test_routes_protegees(client):
    for m, u in (("get", "/api/status"), ("get", "/api/diagnostic"), ("post", "/api/sync")):
        assert getattr(client, m)(u).status_code == 401

def test_status_index_vide_explique_render(client):
    s = client.get("/api/status", headers=H).json()
    assert s["files"] == 0 and "persistant" in s["hint"]

def test_sync_api_erreur_visible(client, env, monkeypatch):
    def deny(s, f): raise DriveError("folder", "Dossier introuvable OU non partagé")
    monkeypatch.setattr(drive, "check_folder", deny)
    client.post("/api/sync", headers=H)
    for _ in range(50):
        time.sleep(0.1)
        if not appmod.state["running"]: break
    s = client.get("/api/status", headers=H).json()
    assert s["level"] == "error" and s["kind"] == "folder" and "non partagé" in s["msg"] and "hint" in s
    assert "non partagé" in s["last_error"]

def test_diagnostic_sans_secret(client, monkeypatch, tmp_path):
    p = tmp_path / "sa.json"; p.write_text(json.dumps({"private_key": "TOP-SECRET-KEY", "client_email": "bot@proj.iam.gserviceaccount.com"}))
    monkeypatch.setenv("GOOGLE_SA_FILE", str(p))
    monkeypatch.setattr(drive, "service", lambda: object())
    d = client.get("/api/diagnostic", headers=H).json()
    names = {x["name"]: x for x in d["steps"]}
    assert "TOP-SECRET-KEY" not in json.dumps(d)
    assert names["Fichier du compte de service (GOOGLE_SA_FILE)"]["ok"]
    assert names["Accès au dossier Drive"]["ok"] and names["Listage récursif"]["ok"]

def test_llm_indisponible_signale(client, env, monkeypatch):
    env.files = [F("1", "a.txt")]; env.texts = {"1": b"gingembre contre les maux de tete"}; run()
    monkeypatch.setenv("LLM_PROVIDER", "anthropic"); monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = client.post("/api/ask", headers=H, json={"q": "gingembre"})
    assert r.status_code == 502 and "Aucune réponse IA" in r.json()["detail"]
