"""Lecture du dossier Drive (récursif), diagnostic d'accès et téléchargement.

Toutes les erreurs Google sont traduites en DriveError (kind + message lisible, sans secret) :
  config   : variable manquante, fichier JSON absent/invalide, API Drive non activée
  auth     : Google refuse le compte de service
  folder   : dossier introuvable / non partagé / accès refusé
  network  : Google Drive injoignable
  download : échec sur un fichier précis (quota, export trop gros, supprimé...)
"""
import io, json, os
import httplib2
from google.auth.exceptions import GoogleAuthError
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload

FOLDER = "application/vnd.google-apps.folder"
OK = {"pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "rtf", "txt", "md", "csv", "json",
      "jpg", "jpeg", "png", "webp"} | ({"html", "htm"} if os.getenv("INDEX_HTML") == "1" else set())  # js/css ignorés (bruit)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GOOGLE = {
    "application/vnd.google-apps.document": ("text/plain", "txt"),
    "application/vnd.google-apps.spreadsheet": (XLSX, "xlsx"),  # toutes les feuilles + formules (le CSV n'exportait que la 1re)
    "application/vnd.google-apps.presentation": ("text/plain", "txt"),
}


class DriveError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind, self.message = kind, message


def _sa_path():
    p = os.getenv("GOOGLE_SA_FILE", "").strip()
    if not p:
        raise DriveError("config", "GOOGLE_SA_FILE n'est pas défini. Sur Render : ajoutez un Secret File "
                                   "(ex. service-account.json) puis mettez GOOGLE_SA_FILE=/etc/secrets/service-account.json.")
    if not os.path.isfile(p):
        raise DriveError("config", f"Fichier du compte de service introuvable : {p}. Sur Render, un Secret File est "
                                   "monté dans /etc/secrets/<nom> ; GOOGLE_SA_FILE doit contenir ce chemin complet.")
    return p


def sa_email():
    """Adresse du compte de service (identifiant public, pas un secret) ou None."""
    try:
        with open(_sa_path(), encoding="utf-8") as fh:
            return json.load(fh).get("client_email")
    except Exception:
        return None


def translate(e, what="drive"):
    """Exception technique -> DriveError lisible (jamais de clé ni de jeton dans le message)."""
    if isinstance(e, DriveError):
        return e
    if isinstance(e, GoogleAuthError):
        return DriveError("auth", "Google a refusé l'authentification du compte de service (clé révoquée ou supprimée, "
                                  "JSON altéré, ou horloge du serveur décalée).")
    if isinstance(e, HttpError):
        st = getattr(e.resp, "status", 0)
        body = (e.content or b"").decode("utf-8", "ignore") if isinstance(e.content, (bytes, bytearray)) else str(e.content)
        if st == 401:
            return DriveError("auth", "Google a refusé les identifiants du compte de service (HTTP 401).")
        if st == 403 and ("accessNotConfigured" in body or "SERVICE_DISABLED" in body):
            return DriveError("config", "L'API Google Drive n'est pas activée dans le projet Google Cloud du compte de service.")
        if st in (403, 429) and "ateLimit" in body:
            return DriveError("download", "Quota Google Drive dépassé : réessayez plus tard.")
        if what == "folder" and st == 404:
            mail = sa_email()
            return DriveError("folder", "Dossier introuvable OU non partagé avec le compte de service. Partagez le dossier "
                                        f"(rôle Lecteur) avec {mail or 'l’adresse client_email du compte de service'}, et vérifiez DRIVE_FOLDER_ID.")
        if what == "folder" and st == 403:
            return DriveError("folder", "Accès refusé au dossier : le compte de service n'a pas les droits de lecture.")
        if what == "download" and "exportSizeLimitExceeded" in body:
            return DriveError("download", "Fichier Google trop volumineux pour l'export (limite Drive : 10 Mo).")
        return DriveError("download" if what == "download" else "folder" if what == "folder" else "network",
                          f"Erreur Google Drive (HTTP {st}).")
    if isinstance(e, (OSError, httplib2.HttpLib2Error)):
        return DriveError("network", f"Connexion à Google Drive impossible ({type(e).__name__}).")
    return None


def service():
    p = _sa_path()
    try:
        cred = service_account.Credentials.from_service_account_file(
            p, scopes=["https://www.googleapis.com/auth/drive.readonly"])
    except (ValueError, KeyError, OSError) as e:
        raise DriveError("config", f"Le fichier {os.path.basename(p)} n'est pas une clé de compte de service valide "
                                   f"({type(e).__name__}). Re-téléchargez la clé JSON depuis Google Cloud.")
    return build("drive", "v3", credentials=cred, cache_discovery=False)


def check_folder(svc, fid):
    """Vérifie que le dossier existe ET est lisible. Sans cela, Drive renvoie une liste vide, sans erreur."""
    if not fid:
        raise DriveError("config", "DRIVE_FOLDER_ID n'est pas défini.")
    try:
        meta = svc.files().get(fileId=fid, fields="id,name,mimeType", supportsAllDrives=True).execute()
    except Exception as e:
        err = translate(e, "folder")
        if err is None:
            raise
        raise err
    if meta.get("mimeType") != FOLDER:
        raise DriveError("folder", "DRIVE_FOLDER_ID ne désigne pas un dossier (c'est un fichier).")
    return meta


def list_files(svc, root, stats=None):
    """Parcours récursif paginé. stats (dict) reçoit : folders, unsupported, unsupported_ext."""
    stats = stats if stats is not None else {}
    stats.update(folders=0, unsupported=0, unsupported_ext={})
    out, stack = [], [(root, "")]
    try:
        while stack:
            fid, path = stack.pop()
            stats["folders"] += 1
            tok = None
            while True:
                r = svc.files().list(
                    q=f"'{fid}' in parents and trashed=false", pageSize=1000, pageToken=tok,
                    fields="nextPageToken,files(id,name,mimeType,modifiedTime,version,size,md5Checksum,webViewLink)",
                    supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
                for f in r["files"]:
                    if f["mimeType"] == FOLDER:
                        stack.append((f["id"], f"{path}{f['name']}/"))
                        continue
                    if f["name"].startswith("~$"):
                        continue
                    ext = f["name"].rsplit(".", 1)[-1].lower() if "." in f["name"] else ""
                    if f["mimeType"] in GOOGLE or ext in OK:
                        f.update(path=path + f["name"], ext=ext)
                        out.append(f)
                    else:
                        stats["unsupported"] += 1
                        k = ext or f["mimeType"]
                        stats["unsupported_ext"][k] = stats["unsupported_ext"].get(k, 0) + 1
                tok = r.get("nextPageToken")
                if not tok:
                    break
    except Exception as e:
        err = translate(e, "folder")
        if err is None:
            raise
        raise err
    return out


def download(svc, f):
    try:
        if f["mimeType"] in GOOGLE:
            mime, f["ext"] = GOOGLE[f["mimeType"]]
            req = svc.files().export_media(fileId=f["id"], mimeType=mime)
        else:
            req = svc.files().get_media(fileId=f["id"], supportsAllDrives=True)
        buf, done = io.BytesIO(), False
        dl = MediaIoBaseDownload(buf, req)
        while not done:
            _, done = dl.next_chunk()
        return buf.getvalue()
    except Exception as e:
        err = translate(e, "download")
        if err is None:
            raise
        raise err
