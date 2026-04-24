import fitz
import time
import os
import threading
import google.generativeai as genai
from dotenv import load_dotenv

load_dotenv()
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
if GOOGLE_API_KEY:
    genai.configure(api_key=GOOGLE_API_KEY)

def extract_text_gemini_batch(args):
    """Native PDF File API Extraction: Slices PDF and uploads chunks directly for rapid processing."""
    page_indices, pdf_path = args
    try:
        doc = fitz.open(pdf_path)
        images = []
        for p in page_indices:
            page = doc[p]
            # Speed Optimization: Reduced matrix scale (1.3x) minimizes image dimension.
            mat = fitz.Matrix(1.3, 1.3)
            pix = page.get_pixmap(matrix=mat, alpha=False, colorspace=fitz.csRGB)
            
            # Compress image loosely using PIL JPEG conversion in-memory
            from PIL import Image
            import io
            img = Image.open(io.BytesIO(pix.tobytes("png"))).convert('RGB')
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            buf.seek(0)
            
            jpeg_img = Image.open(buf)
            images.append(jpeg_img)
        doc.close()
        
        system_instruction = """You are an expert educational content extractor. Your goal is to extract core educational concepts, theory, and information strictly useful for course generation, presentation slides, and speaker scripts.

CRITICAL EXCLUSIONS - You MUST IGNORE and SKIP any text or sections related to:
- Activities: "Learning activity", "Exercise", "Activity", "Practice exercise", "Etiquette practice"
- Assessments: "Self-assessment", "Check your progress", "Review question", "Quiz", "Assignment"
- References: "Suggested reading", "Recommended book", "Recommended reading", "Additional resource", "Further reading", "Reference", "Bibliography"
- Meta/Admin: "Extraction error", "Paper-setter", "Instructions for the paper-setter/examiner/candidate", "Question paper format"

Process each page independently. Only extract the strictly useful instructional text (headings, subheadings, definitions, detailed concepts, bullet points). Do not wrap your output in markdown code blocks.
CRITICAL: You MUST separate the extracted text of each page STRICTLY using this exact marker on a new line: ---PAGE_BREAK---"""

        prompt = [system_instruction] + images
        
        model = genai.GenerativeModel('gemini-2.5-flash')
        
        for attempt in range(4):
            try:
                response = model.generate_content(prompt)
                try: 
                    # Try text access, could be blocked by safety.
                    raw_text = response.text
                except Exception as eval_e:
                    raw_text = "ERROR: " + str(eval_e)
                texts = raw_text.split("---PAGE_BREAK---")
                
                results = []
                for i, p_idx in enumerate(page_indices):
                    txt = texts[i].strip() if i < len(texts) else ""
                    results.append((p_idx, txt))
                return results
            except Exception as e:
                err_str = str(e).lower()
                last_error = e
                if "429" in err_str or "quota" in err_str or "rate" in err_str:
                    print(f"Gemini Rate Limit on batch {page_indices}. Retrying in 10s...")
                    time.sleep(10)
                    continue
                print(f"Gemini API Error on batch {page_indices}: {e}")
                time.sleep(3)
        
        # If we reach here, all 4 attempts failed
        raise RuntimeError(f"Gemini API exhausted retries. Last error: {last_error}")
    except Exception as e:
        print(f"Gemini Prep Error on batch {page_indices}: {e}")
        raise RuntimeError(f"Gemini Setup Error: {e}")
