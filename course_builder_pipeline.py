import os
import sys
import json
import time
import argparse
import traceback
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import fitz
from PIL import Image
import pytesseract
import io
from groq import Groq
from docx import Document
from docx.shared import Pt, RGBColor, Inches

from dotenv import load_dotenv
load_dotenv()

# --- CONFIGURATION ---
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = "llama-3.1-8b-instant" # Upgraded for high tokens / rate limit resistance
PAGES_PER_CHUNK = 5
OCR_WORKERS = 6
OCR_DPI = 150
TESSERACT_PATH = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
TESS_CONFIG = "--oem 1 --psm 6"

MAX_RETRIES = 3
WORDS_PER_MINUTE = 130

if os.path.exists(TESSERACT_PATH):
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH

# --- STEP 1: OCR EXTRACTION ---
def extract_text_from_page(page_num_and_doc: tuple) -> tuple:
    page_idx, pdf_path = page_num_and_doc
    try:
        doc = fitz.open(pdf_path)
        page = doc[page_idx]
        text = page.get_text("text").strip()
        if len(text) > 50:
            doc.close()
            return (page_idx + 1, text)
        # OCR fallback
        mat = fitz.Matrix(OCR_DPI / 72, OCR_DPI / 72)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        text = pytesseract.image_to_string(img, lang="eng", config=TESS_CONFIG)
        doc.close()
        return (page_idx + 1, text.strip())
    except Exception as e:
        return (page_idx + 1, "")

def extract_pdf_text(pdf_path: str):
    doc = fitz.open(pdf_path)
    total = len(doc)
    doc.close()
    
    print(f"[*] Extracting raw text from {total} pages using {OCR_WORKERS} workers...")
    results = {}
    with ThreadPoolExecutor(max_workers=OCR_WORKERS) as pool:
        futures = {pool.submit(extract_text_from_page, (i, pdf_path)): i for i in range(total)}
        for future in as_completed(futures):
            page_num, text = future.result()
            results[page_num] = text
            print(f"  -> Extracted page {page_num}/{total}", end='\r')
            
    print(f"\n[*] Extraction complete.")
    pages = [{"page_num": pn, "text": txt} for pn, txt in sorted(results.items()) if txt]
    return pages

# --- STEP 2: REGEX-BASED SECTION SPLITTING & CONTENT GENERATION ---
import re

def generate_section_content(client: Groq, section_title: str, section_text: str) -> dict:
    prompt = f"""You are a professional educational course designer.
I am providing you the full text for a specific section of a course: "{section_title}".

INSTRUCTIONS:
1. Identify the logical "Subtopics" within this section text.
2. For each Subtopic, create:
   - A descriptive Title.
   - Slides Content: 1 to 3 slides (each containing a title and 3-5 bullet points representing the core info).
   - Presentation Script: A detailed, engaging speaker script covering the content of these slides. Provide enough detail to make a good lecture.
3. IMPORTANT: SKIP and DO NOT include any of the following sections — they are NOT needed:
   - "Learning Activities" or "Activities"
   - "Exercises" or "Practice Exercises"
   - "Suggested Readings" or "Recommended Books" or "Further Reading" or "References" or "Bibliography"
   - "Self Assessment" or "Check Your Progress" or "Review Questions"
   - "Assignments" or "Quizzes"
   Only generate content from the main lecture/teaching material.

OUTPUT FORMAT:
Generate ONLY valid JSON. Your response must strictly follow this schema without markdown code blocks framing it:
{{
  "subtopics": [
    {{
      "subtopic_title": "Name of Subtopic",
      "slides": [
         {{ "title": "Slide Headline", "bullets": ["Point 1", "Point 2"] }}
      ],
      "script": "Full verbose spoken script for this subtopic here..."
    }}
  ]
}}

TEXT FOR "{section_title}":
{section_text}
"""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
            )
            raw = response.choices[0].message.content
            raw = raw.replace("```json", "").replace("```", "").strip()
            data = json.loads(raw)
            return data
        except Exception as e:
            if "rate_limit_exceeded" in str(e).lower() or "429" in str(e):
                print(f"    [!] Rate limited. Waiting 10s... (Attempt {attempt})")
                time.sleep(10)
                continue
            
            print(f"    [!] Parsing error on attempt {attempt}: {e}")
            if attempt == MAX_RETRIES:
                break
            time.sleep(3)
            
    # Exhausted retries or Rate Limits
    return {
        "subtopics": [{
            "subtopic_title": "Extraction Error",
            "slides": [{"title": "Error", "bullets": ["Content failed to structure due to API limits."]}],
            "script": f"Error processing '{section_title}'. API Rate Limit or failure."
        }]
    }

# --- FILTER: Remove unwanted subtopics (Learning Activities, Exercises, etc.) ---
FILTER_KEYWORDS = [
    "learning activit",
    "exercise",
    "activit",
    "suggested reading",
    "recommended book",
    "recommended reading",
    "additional resource",
    "further reading",
    "reference",
    "bibliograph",
    "extraction error",
    "self.assessment",
    "self assessment",
    "self-assessment",
    "check your progress",
    "review question",
    "assignment",
    "quiz",
    "paper-setter",
    "paper setter",
    "examiner",
    "instructions for the paper",
    "instructions for candidate",
    "question paper format",
    "practice exercise",
    "etiquette practice",
]

def filter_unwanted_subtopics(course_modules: list) -> list:
    """Remove subtopics whose titles match any of the filter keywords."""
    filtered_modules = []
    removed_count = 0
    
    for module in course_modules:
        filtered_subtopics = []
        for sub in module.get('subtopics', []):
            title = sub.get('subtopic_title', '').lower().strip()
            
            should_remove = any(kw in title for kw in FILTER_KEYWORDS)
            
            if should_remove:
                removed_count += 1
                print(f"    [FILTERED] Removed subtopic: '{sub.get('subtopic_title')}'")
            else:
                filtered_subtopics.append(sub)
        
        if filtered_subtopics:
            module_copy = dict(module)
            module_copy['subtopics'] = filtered_subtopics
            filtered_modules.append(module_copy)
    
    print(f"[*] Filter complete. Removed {removed_count} unwanted subtopics.")
    return filtered_modules


def export_to_word(course_data: list, output_path: str, course_title: str):
    doc = Document()
    head = doc.add_heading(f"Course: {course_title}", level=0)
    
    total_words = 0
    total_slides = 0
    
    for m in course_data:
        doc.add_heading(m.get('module_name', 'Unnamed Module'), level=1)
        for sub in m.get('subtopics', []):
            doc.add_heading(sub.get('subtopic_title', 'Unnamed Subtopic'), level=2)
            for s in sub.get('slides', []):
                total_slides += 1
                doc.add_heading(s.get('title', 'Slide'), level=3)
                for b in s.get('bullets', []):
                    doc.add_paragraph(b, style='List Bullet')
            
            doc.add_heading("Lecture Script", level=3)
            script = sub.get('script', '')
            total_words += len(script.split())
            p = doc.add_paragraph(script)
            p.italic = True
            doc.add_page_break()
            
    doc.save(output_path)
    print(f"[*] Word Document generated: {output_path}")
    print(f"    Total Slides: {total_slides}")
    print(f"    Total Script Words: {total_words} (~{round(total_words/WORDS_PER_MINUTE,1)} mins speech)")

# --- PRE-LLM FILTER: Strip unwanted sections from raw OCR text to save API credits ---
RAW_TEXT_FILTER_HEADINGS = [
    r"learning\s*activit",
    r"activit(?:y|ies)",
    r"exercise[s]?",
    r"practice\s*exercise",
    r"suggested\s*reading",
    r"recommended\s*(?:book|reading)",
    r"further\s*reading",
    r"additional\s*resource",
    r"reference[s]?",
    r"bibliograph",
    r"self[\s\-\.]*assessment",
    r"check\s*your\s*progress",
    r"review\s*question",
    r"assignment[s]?",
    r"quiz(?:zes)?",
    r"glossary",
    r"answer[s]?\s*to\s*(?:self|check|exercise|activit)",
    r"key\s*(?:terms|words)",
    r"summary\s*of\s*(?:the\s+)?(?:unit|chapter|module|lesson)",
    r"instruction[s]?\s*for\s*(?:the\s+)?(?:paper[\s\-]*setter|examiner|candidate)",
    r"question\s*paper\s*(?:format|pattern|structure)",
]

def clean_raw_text(full_text: str) -> str:
    """Remove unwanted sections (Learning Activities, Exercises, etc.) from raw OCR text
    BEFORE sending to LLM. This saves API credits by not processing garbage content."""
    
    # Build one big pattern: match a line starting with any filter heading,
    # and consume everything until the next major heading or end of text
    heading_pattern = "|".join(RAW_TEXT_FILTER_HEADINGS)
    
    # Match: line starting with filter heading -> everything until next SECTION/CHAPTER/MODULE/page marker or another major heading
    pattern = re.compile(
        r"(?:^|\n)\s*(?:" + heading_pattern + r").*?"
        r"(?=\n\s*(?:SECTION\s+[A-Z0-9]|CHAPTER\s+[A-Z0-9]|MODULE\s+[A-Z0-9]|---\s*\[Page\s+\d+\])|$)",
        re.IGNORECASE | re.DOTALL
    )
    
    cleaned = pattern.sub("\n", full_text)
    
    original_len = len(full_text)
    cleaned_len = len(cleaned)
    removed_chars = original_len - cleaned_len
    
    if removed_chars > 0:
        print(f"[*] Pre-LLM Filter: Removed {removed_chars} chars ({removed_chars*100//original_len}%) of unwanted content")
        print(f"    Original: {original_len} chars -> Cleaned: {cleaned_len} chars")
    else:
        print(f"[*] Pre-LLM Filter: No unwanted sections found in raw text.")
    
    return cleaned


def split_text_into_sections(full_text: str) -> list[dict]:
    # Looks for lines starting with "SECTION A", "CHAPTER 1", "MODULE 1" (accounting for potential OCR noise/newlines)
    # The regex splits the document at these boundaries.
    pattern = r"(?=\nSECTION\s+[A-Z0-9]+|\nCHAPTER\s+[A-Z0-9]+|\nMODULE\s+[A-Z0-9]+)"
    parts = re.split(pattern, full_text, flags=re.IGNORECASE)
    
    sections = []
    # If the document has an intro before the first SECTION keyword:
    if parts[0].strip():
        sections.append({
            "title": "Introduction & Syllabus",
            "content": parts[0].strip()
        })
        
    for part in parts[1:]:
        # Extract the exact section title from the first line of the part
        lines = part.strip().split('\n')
        title = lines[0].strip() if lines else "Unknown Section"
        content = '\n'.join(lines[1:]).strip()
        sections.append({
            "title": title,
            "content": content
        })
        
    return sections

def process_file(pdf_path: str, out_folder: str):
    os.makedirs(out_folder, exist_ok=True)
    pdf_name = Path(pdf_path).stem
    client = Groq(api_key=GROQ_API_KEY)
    
    pages = extract_pdf_text(pdf_path)
    
    # Combine everything into one string
    full_text_blocks = []
    for p in pages:
        full_text_blocks.append(f"\n--- [Page {p['page_num']}] ---\n{p['text']}")
    
    full_text = "".join(full_text_blocks)
    
    print(f"[*] Total OCR text length: {len(full_text)} characters")
    
    # --- PRE-LLM: Remove Learning Activities, Exercises, etc. from raw text to SAVE CREDITS ---
    full_text = clean_raw_text(full_text)
    
    sections = split_text_into_sections(full_text)
    print(f"[*] Divided document into {len(sections)} distinct sections based on Headings.")
    
    course_modules = []
    
    # MAX characters we want to send to LLM in one go to avoid 429/TPM errors
    CHUNK_LIMIT = 8000 
    
    for idx, sec in enumerate(sections, 1):
        section_title = sec['title']
        section_content = sec['content']
        
        print(f"  -> Processing Section [{idx}/{len(sections)}]: {section_title[:50]}... (Total Length: {len(section_content)} chars)")
        if len(section_content) < 100:
            print("     [!] Section content too short, skipping.")
            continue
            
        # Divide section_content into smaller sub-parts if it's too large
        sub_parts = []
        if len(section_content) > CHUNK_LIMIT:
            print(f"     [!] Section too large. Splitting into smaller sub-chunks...")
            for i in range(0, len(section_content), CHUNK_LIMIT):
                sub_parts.append(section_content[i : i + CHUNK_LIMIT])
        else:
            sub_parts = [section_content]
            
        all_subtopics = []
        for p_idx, part in enumerate(sub_parts, 1):
            if len(sub_parts) > 1:
                print(f"     -> Processing sub-part {p_idx}/{len(sub_parts)}...")
            
            # Add context for LLM if it's a part of a larger section
            part_title = f"{section_title} (Part {p_idx})" if len(sub_parts) > 1 else section_title
            
            result = generate_section_content(client, part_title, part)
            all_subtopics.extend(result.get('subtopics', []))
            
            # Small delay to respect rate limits between sub-parts
            if len(sub_parts) > 1:
                time.sleep(2)
        
        module_data = {
            "module_name": section_title,
            "subtopics": all_subtopics
        }
        course_modules.append(module_data)
        
        # Save intermediate JSON
        temp_json = os.path.join(out_folder, f"{pdf_name}_COURSE_DATA.json")
        with open(temp_json, 'w', encoding='utf-8') as f:
            json.dump(course_modules, f, indent=2, ensure_ascii=False)
            
    # --- FILTER unwanted subtopics (Learning Activities, Exercises, etc.) ---
    print(f"\n[*] Filtering unwanted subtopics (Learning Activities, Exercises, Readings, etc.)...")
    course_modules = filter_unwanted_subtopics(course_modules)
    
    # Save filtered JSON
    filtered_json = os.path.join(out_folder, f"{pdf_name}_COURSE_DATA.json")
    with open(filtered_json, 'w', encoding='utf-8') as f:
        json.dump(course_modules, f, indent=2, ensure_ascii=False)
    print(f"[*] Filtered JSON saved: {filtered_json}")
    
    # Final Output
    word_path = os.path.join(out_folder, f"{pdf_name}_COURSE_STRUCTURED.docx")
    export_to_word(course_modules, word_path, pdf_name)
    print(f"[SUCCESS] Processing completed successfully! Saved to {word_path}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True, type=str)
    parser.add_argument("--out", default="./course_output", type=str)
    args = parser.parse_args()
    process_file(args.pdf, args.out)
