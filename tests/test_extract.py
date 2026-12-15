import io, pytest
from extract import extract, ExtractError

def docx_bytes():
    import docx
    d = docx.Document()
    d.add_heading("Recettes naturelles", 1)
    d.add_paragraph("Tisane de gingembre : infuser 10 minutes. Efficace contre les maux de tête.")
    d.add_heading("Autre", 1); d.add_paragraph("Texte sans rapport avec le sujet principal du document.")
    t = d.add_table(rows=1, cols=2); t.rows[0].cells[0].text = "Ingrédient"; t.rows[0].cells[1].text = "Menthe"
    b = io.BytesIO(); d.save(b); return b.getvalue()

def test_docx_sections_et_tableaux():
    segs = extract(docx_bytes(), "docx")
    refs = [r for _, r in segs]
    assert any("Recettes naturelles" in r for r in refs)
    assert any("gingembre" in t for t, _ in segs)
    assert any("Menthe" in t for t, _ in segs)

def test_xlsx_formules_feuilles_cellules():
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Budget"
    ws["A1"], ws["A2"], ws["A3"] = 2, 3, "=SUM(A1:A2)"
    wb.create_sheet("Autre")["B2"] = "hello"
    b = io.BytesIO(); wb.save(b)
    segs = extract(b.getvalue(), "xlsx")
    txt = "\n".join(t for t, _ in segs)
    assert "A3: =SUM(A1:A2)" in txt           # la formule est conservée
    assert "feuille « Budget », lignes 1-3" in [r for _, r in segs]
    assert "feuille « Autre », lignes 2-2" in [r for _, r in segs]
    # NB : openpyxl n'a pas de moteur de calcul -> "résultat : None" tant que le fichier n'a pas été enregistré par Excel
    assert "résultat" in txt

def test_pdf_texte_avec_pages():
    from reportlab.pdfgen import canvas
    b = io.BytesIO(); c = canvas.Canvas(b)
    c.drawString(72, 750, "Premiere page : recette de tisane au gingembre et citron pour la migraine."); c.showPage()
    c.drawString(72, 750, "Deuxieme page : tableau des quantites et des temps de preparation."); c.save()
    segs = extract(b.getvalue(), "pdf")
    assert [r for _, r in segs] == ["page 1", "page 2"]

def _scan_png():
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1400, 300), "white")
    f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 60)
    ImageDraw.Draw(img).text((40, 100), "Recette tisane gingembre", font=f, fill="black")
    return img

def test_ocr_image():
    b = io.BytesIO(); _scan_png().save(b, "PNG")
    segs = extract(b.getvalue(), "png")
    assert segs and "gingembre" in segs[0][0].lower() and segs[0][1] == "image (OCR)"

def test_pdf_scanne_ocr():
    b = io.BytesIO(); _scan_png().save(b, "PDF")   # PDF sans couche texte
    segs = extract(b.getvalue(), "pdf")
    assert segs and segs[0][1] == "page 1 (OCR)" and "tisane" in segs[0][0].lower()

def test_pdf_protege():
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas
    b = io.BytesIO(); c = canvas.Canvas(b); c.drawString(72, 750, "secret"); c.save()
    w = PdfWriter(); w.append(PdfReader(io.BytesIO(b.getvalue()))); w.encrypt("pw")
    o = io.BytesIO(); w.write(o)
    with pytest.raises(ExtractError, match="protégé"):
        extract(o.getvalue(), "pdf")

def test_fichier_corrompu_et_trop_gros(monkeypatch):
    with pytest.raises(ExtractError, match="corrompu"):
        extract(b"ceci n'est pas un docx", "docx")
    monkeypatch.setattr("extract.MAX_BYTES", 10)
    with pytest.raises(ExtractError, match="volumineux"):
        extract(b"x" * 11, "txt")

def test_csv_html_json_pptx_xls_rtf():
    assert "a;b" in extract(b"a;b\n1;2", "csv")[0][0]
    h = extract(b"<html><script>evil()</script><p>Bonjour</p></html>", "html")[0][0]
    assert "Bonjour" in h and "evil" not in h
    assert "é" in extract('{"k":"é"}'.encode(), "json")[0][0]
    from pptx import Presentation
    p = Presentation(); s = p.slides.add_slide(p.slide_layouts[1]); s.shapes.title.text = "Titre diapo"
    b = io.BytesIO(); p.save(b)
    assert extract(b.getvalue(), "pptx")[0][1] == "diapo 1"
    r = extract(rb"{\rtf1\ansi Bonjour du RTF}", "rtf")   # via LibreOffice
    assert "Bonjour" in r[0][0]
