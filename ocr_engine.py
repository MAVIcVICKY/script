import fitz
from PIL import Image
import pytesseract
import io
import os

OCR_DPI = 150
TESSERACT_PATH = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
TESS_CONFIG = "--oem 1 --psm 6"

if os.path.exists(TESSERACT_PATH):
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH

def extract_text_ocr(args):
    """Fallback native text extraction + Tesseract OCR"""
    page_idx, pdf_path = args
    try:
        doc = fitz.open(pdf_path)
        page = doc[page_idx]
        
        # 1. Native fitz attempt
        text = page.get_text("text").strip()
        if len(text) > 50:
            doc.close()
            return (page_idx + 1, text)
            
        # 2. PyTesseract Fallback
        mat = fitz.Matrix(OCR_DPI / 72, OCR_DPI / 72)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        text = pytesseract.image_to_string(img, lang="eng", config=TESS_CONFIG)
        
        doc.close()
        return (page_idx + 1, text.strip())
    except Exception as e:
        print(f"OCR Error on page {page_idx}: {e}")
        return (page_idx + 1, "")
