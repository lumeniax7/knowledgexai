FROM python:3.12-slim
# Tesseract (OCR des scans/images, FR+EN). LibreOffice (.doc/.ppt/.rtf) est lourd : activez-le avec
#   --build-arg WITH_LIBREOFFICE=1  (sur Render : Environment > Docker Build Args)
ARG WITH_LIBREOFFICE=0
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra tesseract-ocr-eng \
 && if [ "$WITH_LIBREOFFICE" = "1" ]; then apt-get install -y --no-install-recommends libreoffice-writer libreoffice-impress; fi \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
COPY . .
EXPOSE 8000
# $PORT est fourni par Render ; --proxy-headers : sans cela, tous les visiteurs ont l'IP du proxy Render
# et 5 mots de passe erronés bloquent TOUT LE MONDE (anti-brute-force par IP).
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
