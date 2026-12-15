"""Extraction de texte AVEC références (page, feuille/lignes, section, diapo). Aucune dépendance Google."""
import io, json, os, re, subprocess, tempfile
from html.parser import HTMLParser

MAX_BYTES = int(os.getenv("MAX_FILE_MB", "50")) * 1024 * 1024
LEGACY = {"doc": "docx", "rtf": "docx", "ppt": "pptx"}  # convertis via LibreOffice si présent
IMAGES = {"jpg", "jpeg", "png", "webp"}

class ExtractError(Exception):
    """Fichier corrompu, protégé, trop gros ou non pris en charge (message lisible pour le journal)."""

def ocr(img):
    import shutil
    if not shutil.which("tesseract"):
        raise ExtractError("OCR indisponible : Tesseract n'est pas installé sur le serveur (ajoutez tesseract-ocr au Dockerfile)")
    import pytesseract
    lang = os.getenv("OCR_LANG", "fra+eng")
    try:
        return pytesseract.image_to_string(img, lang=lang)
    except pytesseract.TesseractError:  # langue absente -> anglais seul plutôt que rien
        return pytesseract.image_to_string(img, lang="eng")

def _pdf(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    if r.is_encrypted and not r.decrypt(""):
        raise ExtractError("PDF protégé par mot de passe")
    pdfium, out, ocr_missing = None, [], None
    for n, p in enumerate(r.pages, 1):
        t = (p.extract_text() or "").strip()
        if len(t) < 20:  # page scannée -> OCR
            try:
                import pypdfium2
                pdfium = pdfium or pypdfium2.PdfDocument(data)
                t = ocr(pdfium[n - 1].render(scale=2).to_pil()).strip()
                ref = f"page {n} (OCR)"
            except ExtractError as e:  # OCR absent : on garde les pages texte, mais on le saura si rien n'est lisible
                ocr_missing, t, ref = e, "", ""
            except Exception:
                t, ref = "", ""
        else:
            ref = f"page {n}"
        if t:
            out.append((t, ref))
    if not out and ocr_missing:
        raise ocr_missing  # PDF scanné + OCR indisponible : erreur explicite, pas un faux « sans texte »
    return out

def _docx(data):
    import docx
    d = docx.Document(io.BytesIO(data))
    out, head, buf = [], "début du document", []
    def flush():
        if "".join(buf).strip():
            out.append(("\n".join(buf), f"section « {head} »"))
        buf.clear()
    for p in d.paragraphs:
        if p.style is not None and re.match(r"(Heading|Titre)", p.style.name or "") and p.text.strip():
            flush(); head = p.text.strip()[:80]
        elif p.text.strip():
            buf.append(p.text)
    for t in d.tables:
        buf.extend(" | ".join(c.text.strip() for c in r.cells) for r in t.rows)
    flush()
    return out

def _blocks(sheet, lines, size=25):
    return [("\n".join(t for _, t in lines[i:i + size]),
             f"feuille « {sheet} », lignes {lines[i][0]}-{lines[min(i + size, len(lines)) - 1][0]}")
            for i in range(0, len(lines), size)]

def _xlsx(data):
    import openpyxl
    wf = openpyxl.load_workbook(io.BytesIO(data))                  # formules
    wv = openpyxl.load_workbook(io.BytesIO(data), data_only=True)  # valeurs calculées
    out = []
    for ws in wf.worksheets:
        vs, lines = wv[ws.title], []
        for row in ws.iter_rows():
            cells = []
            for c in row:
                if c.value is None:
                    continue
                if isinstance(c.value, str) and c.value.startswith("="):
                    cells.append(f"{c.coordinate}: {c.value} (résultat : {vs[c.coordinate].value})")
                else:
                    cells.append(f"{c.coordinate}: {c.value}")
            if cells:
                lines.append((row[0].row, " | ".join(cells)))
        out += _blocks(ws.title, lines)
    return out

def _xls(data):  # .xls : valeurs seulement (le format ne fournit pas les formules)
    import xlrd
    out = []
    for s in xlrd.open_workbook(file_contents=data).sheets():
        lines = [(i + 1, " | ".join(f"{xlrd.colname(j)}{i + 1}: {v}" for j, v in enumerate(s.row_values(i)) if v != ""))
                 for i in range(s.nrows)]
        out += _blocks(s.name, [l for l in lines if l[1]])
    return out

def _pptx(data):
    from pptx import Presentation
    out = []
    for n, s in enumerate(Presentation(io.BytesIO(data)).slides, 1):
        t = "\n".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip())
        if t.strip():
            out.append((t, f"diapo {n}"))
    return out

class _Html(HTMLParser):
    skip = False
    def __init__(self): super().__init__(); self.t = []
    def handle_starttag(self, tag, a): self.skip = tag in ("script", "style")
    def handle_endtag(self, tag): self.skip = False
    def handle_data(self, d):
        if not self.skip and d.strip(): self.t.append(d.strip())

def _convert(data, ext, target):
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, f"in.{ext}")
        open(src, "wb").write(data)
        try:
            subprocess.run(["soffice", "--headless", "--convert-to", target, "--outdir", d, src],
                           check=True, capture_output=True, timeout=120)
            return open(os.path.join(d, f"in.{target}"), "rb").read()
        except (FileNotFoundError, subprocess.SubprocessError, OSError):
            raise ExtractError(f".{ext} : LibreOffice est requis pour ce format (non installé ou conversion échouée)")

def extract(data, ext):
    """-> liste de (texte, référence). Lève ExtractError avec un message clair."""
    ext = ext.lower()
    if len(data) > MAX_BYTES:
        raise ExtractError(f"fichier trop volumineux (> {MAX_BYTES // 2**20} Mo)")
    try:
        if ext in LEGACY:
            return extract(_convert(data, ext, LEGACY[ext]), LEGACY[ext])
        if ext == "pdf": return _pdf(data)
        if ext == "docx": return _docx(data)
        if ext == "xlsx": return _xlsx(data)
        if ext == "xls": return _xls(data)
        if ext == "pptx": return _pptx(data)
        if ext in IMAGES:
            from PIL import Image
            t = ocr(Image.open(io.BytesIO(data))).strip()
            return [(t, "image (OCR)")] if t else []
        text = data.decode("utf-8", "ignore")
        if ext in ("html", "htm"):
            p = _Html(); p.feed(text); text = "\n".join(p.t)
        elif ext == "json":
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
        return [(text, "")] if text.strip() else []
    except ExtractError:
        raise
    except Exception as e:
        raise ExtractError(f"fichier illisible ou corrompu ({type(e).__name__})")
