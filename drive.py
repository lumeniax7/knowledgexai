"""Lecture du dossier Drive (récursif) + extraction du texte."""
import io, os
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

OK = {"pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "rtf", "txt", "md", "csv", "json",
      "jpg", "jpeg", "png", "webp"} | ({"html", "htm"} if os.getenv("INDEX_HTML") == "1" else set())  # js/css ignorés (bruit)
GOOGLE = {
    "application/vnd.google-apps.document": ("text/plain", "txt"),
    "application/vnd.google-apps.spreadsheet": ("text/csv", "csv"),
    "application/vnd.google-apps.presentation": ("text/plain", "txt"),
}

def service():
    cred = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_SA_FILE"], scopes=["https://www.googleapis.com/auth/drive.readonly"])
    return build("drive", "v3", credentials=cred, cache_discovery=False)

def list_files(svc, root):
    out, stack = [], [(root, "")]
    while stack:
        fid, path = stack.pop()
        tok = None
        while True:
            r = svc.files().list(
                q=f"'{fid}' in parents and trashed=false", pageSize=1000, pageToken=tok,
                fields="nextPageToken,files(id,name,mimeType,modifiedTime,webViewLink)",
                supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
            for f in r["files"]:
                if f["mimeType"] == "application/vnd.google-apps.folder":
                    stack.append((f["id"], f"{path}{f['name']}/"))
                    continue
                ext = f["name"].rsplit(".", 1)[-1].lower() if "." in f["name"] else ""
                if f["name"].startswith("~$"):
                    continue
                if f["mimeType"] in GOOGLE or ext in OK:
                    f.update(path=path + f["name"], ext=ext)
                    out.append(f)
            tok = r.get("nextPageToken")
            if not tok:
                break
    return out

def download(svc, f):
    if f["mimeType"] in GOOGLE:
        mime, f["ext"] = GOOGLE[f["mimeType"]]
        req = svc.files().export_media(fileId=f["id"], mimeType=mime)
    else:
        req = svc.files().get_media(fileId=f["id"], supportsAllDrives=True)
    buf, dl, done = io.BytesIO(), None, False
    dl = MediaIoBaseDownload(buf, req)
    while not done:
        _, done = dl.next_chunk()
    return buf.getvalue()
