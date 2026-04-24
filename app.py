"""
Flask UI for Course Builder Pipeline.
Drag & drop PDFs → OCR → Clean → Groq LLM → Download outputs.
"""
import os
import re
import json
import time
import queue
import threading
from pathlib import Path
from datetime import datetime

from flask import Flask, render_template, request, jsonify, send_file, Response
from werkzeug.utils import secure_filename

import fitz
from concurrent.futures import ThreadPoolExecutor, as_completed
from groq import Groq
from dotenv import load_dotenv

from ocr_engine import extract_text_ocr
from gemini_engine import extract_text_gemini_batch
from image_extractor import extract_images_from_pdf
import google.generativeai as genai

load_dotenv()

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
if GOOGLE_API_KEY:
    genai.configure(api_key=GOOGLE_API_KEY)

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # 100MB max upload
app.config["UPLOAD_FOLDER"] = "uploads"

os.makedirs("uploads", exist_ok=True)
os.makedirs("outputs", exist_ok=True)

# --- PIPELINE CONFIG ---
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = "llama-3.1-8b-instant"

OCR_WORKERS = 6
MAX_RETRIES = 3
CHUNK_LIMIT = 8000

# Global progress queue per session
progress_queues = {}

# --- FILTERS ---
RAW_TEXT_FILTER_HEADINGS = [
    r"learning\s*activit", r"activit(?:y|ies)", r"exercise[s]?",
    r"practice\s*exercise", r"suggested\s*reading",
    r"recommended\s*(?:book|reading)", r"further\s*reading",
    r"additional\s*resource", r"reference[s]?", r"bibliograph",
    r"self[\s\-\.]*assessment", r"check\s*your\s*progress",
    r"review\s*question", r"assignment[s]?", r"quiz(?:zes)?",
    r"glossary", r"answer[s]?\s*to\s*(?:self|check|exercise|activit)",
    r"key\s*(?:terms|words)",
    r"summary\s*of\s*(?:the\s+)?(?:unit|chapter|module|lesson)",
    r"instruction[s]?\s*for\s*(?:the\s+)?(?:paper[\s\-]*setter|examiner|candidate)",
    r"question\s*paper\s*(?:format|pattern|structure)",
]

FILTER_KEYWORDS = [
    "learning activit", "exercise", "activit", "suggested reading",
    "recommended book", "recommended reading", "additional resource",
    "further reading", "reference", "bibliograph", "extraction error",
    "self.assessment", "self assessment", "self-assessment",
    "check your progress", "review question", "assignment", "quiz",
    "paper-setter", "paper setter", "examiner",
    "instructions for the paper", "instructions for candidate",
    "question paper format", "practice exercise", "etiquette practice",
]


def emit(session_id, msg_type, data):
    """Send progress to the frontend via SSE."""
    if session_id in progress_queues:
        progress_queues[session_id].put({"type": msg_type, "data": data})


# --- PIPELINE FUNCTIONS ---

def run_ocr(pdf_path, session_id, engine="tesseract"):
    doc = fitz.open(pdf_path)
    total = len(doc)
    doc.close()

    engine_name = "Gemini VLM" if engine == "gemini" else "Tesseract OCR"
    emit(session_id, "status", f"Starting {engine_name} on {total} pages...")
    results = {}

    if engine == "gemini":
        batch_size = 5
        batches = [list(range(i, min(i + batch_size, total))) for i in range(0, total, batch_size)]
        
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {pool.submit(extract_text_gemini_batch, (b, pdf_path)): b for b in batches}
            done_count = 0
            for future in as_completed(futures):
                batch_res = future.result()
                for pn, text in batch_res:
                    results[pn] = text
                done_count += len(batch_res)
                pct = int(done_count * 100 / total)
                emit(session_id, "progress", {"percent": pct, "msg": f"{engine_name}: Page {done_count}/{total}"})
    else:
        with ThreadPoolExecutor(max_workers=OCR_WORKERS) as pool:
            futures = {pool.submit(extract_text_ocr, (i, pdf_path)): i for i in range(total)}
            done_count = 0
            for future in as_completed(futures):
                page_num, text = future.result()
                results[page_num] = text
                done_count += 1
                pct = int(done_count * 100 / total)
                emit(session_id, "progress", {"percent": pct, "msg": f"{engine_name}: Page {done_count}/{total}"})

    # Extra Step: Natively extract all layout images and figures from the PDF
    emit(session_id, "status", "Extracting native images and diagrams from PDF...")
    extracted_images = extract_images_from_pdf(pdf_path, session_id)
    img_count = sum(len(imgs) for imgs in extracted_images.values())
    emit(session_id, "status", f"Found and saved {img_count} high-res images.")

    pages = [{"page_num": pn, "text": txt} for pn, txt in sorted(results.items()) if txt]
    full_text_blocks = []
    for p in pages:
        full_text_blocks.append(f"--- PAGE {p['page_num']} ---")
        
        # Inject extracted image placeholder data so Llama LLM knows references exist
        page_imgs = extracted_images.get(p['page_num'], [])
        for img_path in page_imgs:
            full_text_blocks.append(f"\n[DIAGRAM/FIGURE EXTRACTED: {img_path}]\n")
            
        full_text_blocks.append(p["text"])
        
    raw_ocr_text = "\n\n".join(full_text_blocks)
    return raw_ocr_text


def llm_logical_chunking(full_text):
    prompt = """You are an expert curriculum designer. 
I am providing you with the full raw OCR text of an educational document.
Your task is to divide this entire text into logical, standalone course topics/modules based on the actual flow of subject matter.
Clean the content: absolutely remove any "Exercises", "Activities", "References", "Bibliography", "Self-assessment", or garbage OCR values.
Keep ALL educational theory, definitions, and concepts intact.
Return the result strictly as a valid JSON array of objects, where each object contains:
- "title": A descriptive name for the logical topic/module.
- "content": All the relevant educational text belonging to this module (keep it highly detailed and comprehensive, do not summarize, just group and clean).

Output ONLY pure valid JSON code block. Example:
[
  {
    "title": "Introduction to Communication",
    "content": "Detailed educational text here..."
  }
]

Here is the document text:
----------------
""" + full_text

    model = genai.GenerativeModel('gemini-2.5-flash')
    response = model.generate_content(prompt)
    raw = response.text
    raw = raw.replace("```json", "").replace("```", "").strip()
    return json.loads(raw)


def generate_section_content(client, section_title, section_text):
    prompt = f"""You are a professional educational course designer.
I am providing you the full text for a specific section of a course: "{section_title}".

INSTRUCTIONS:
1. Identify the logical "Subtopics" within this section text.
2. For each Subtopic, create:
   - A descriptive Title.
   - Slides Content: 1 to 3 slides (each containing a title and 3-5 bullet points).
   - If the source text contains a [DIAGRAM/FIGURE EXTRACTED: path] tag that is relevant to a slide's content, assign that exactly formatted path to the slide's "image_path" field. Otherwise, set it to an empty string.
   - Presentation Script: Write an INCREDIBLY LONG (1000+ words per subtopic), exhaustive, highly engaging, and conversational lecture script strictly in the tone of a passionate college professor. Explain every theory deeply with multiple relatable real-world examples and analogies. This script must read like a transcript from an extensive 10-hour masterclass course! Speak to the students directly, be motivational, and do NOT simply summarize! Dive incredibly deep into the content.
3. IMPORTANT: SKIP and DO NOT include any of the following sections:
   - "Learning Activities" or "Activities"
   - "Exercises" or "Practice Exercises"
   - "Suggested Readings" or "Recommended Books" or "Further Reading" or "References"
   - "Self Assessment" or "Check Your Progress" or "Review Questions"
   - "Assignments" or "Quizzes"
   - "Instructions for Paper-Setter/Examiner"
   Only generate content from the main lecture/teaching material.

OUTPUT FORMAT:
Generate ONLY valid JSON:
{{
  "subtopics": [
    {{
      "subtopic_title": "Name of Subtopic",
      "slides": [
         {{"title": "Slide Headline", "bullets": ["Point 1", "Point 2"], "image_path": "images/example.png"}}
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
            return json.loads(raw)
        except Exception as e:
            if "rate_limit" in str(e).lower() or "429" in str(e):
                time.sleep(10)
                continue
            if attempt == MAX_RETRIES:
                break
            time.sleep(3)

    return {"subtopics": [{"subtopic_title": "Extraction Error",
                           "slides": [{"title": "Error", "bullets": ["Content failed to structure."]}],
                           "script": f"Error processing '{section_title}'."}]}


def filter_unwanted_subtopics(course_modules):
    filtered = []
    for module in course_modules:
        subs = []
        for sub in module.get('subtopics', []):
            title = sub.get('subtopic_title', '').lower().strip()
            if not any(kw in title for kw in FILTER_KEYWORDS):
                subs.append(sub)
        if subs:
            m = dict(module)
            m['subtopics'] = subs
            filtered.append(m)
    return filtered


def run_pipeline(pdf_path, session_id, engine="tesseract"):
    """Full pipeline run in one thread."""
    pdf_name = Path(pdf_path).stem
    out_dir = "outputs"

    try:
        # --- STEP 1: OCR ---
        engine_label = "Gemini VLM" if engine == "gemini" else "Tesseract OCR"
        emit(session_id, "stage", f"🔍 Extracting text using {engine_label}...")
        raw_ocr_text = run_ocr(pdf_path, session_id, engine)

        # Save raw OCR
        raw_path = os.path.join(out_dir, f"{session_id}_raw_ocr.txt")
        with open(raw_path, 'w', encoding='utf-8') as f:
            f.write(raw_ocr_text)
        emit(session_id, "download", {"id": "raw_ocr", "label": "📄 Raw OCR Text", "file": f"{session_id}_raw_ocr.txt"})

        # --- STEP 2: Clean & Chunk via Gemini LLM ---
        emit(session_id, "stage", "🧠 Structuring raw text into logical modules via Gemini...")
        sections = llm_logical_chunking(raw_ocr_text)
        
        # Save a reference file just so user can see it
        cleaned_path = os.path.join(out_dir, f"{session_id}_cleaned_modules.json")
        with open(cleaned_path, 'w', encoding='utf-8') as f:
            json.dump(sections, f, indent=2, ensure_ascii=False)
        emit(session_id, "download", {"id": "cleaned_ocr", "label": "🧠 Gemini Structured Modules", "file": f"{session_id}_cleaned_modules.json"})
        emit(session_id, "status", f"Gemini structured the text into {len(sections)} distinct modules.")

        # --- STEP 3: Groq LLM Content Generation ---
        emit(session_id, "stage", "🤖 Generating masterclass script with Groq AI...")
        
        client = Groq(api_key=GROQ_API_KEY)
        course_modules = []

        for idx, sec in enumerate(sections, 1):
            section_title = sec['title']
            section_content = sec['content']
            pct = int(idx * 100 / len(sections))
            emit(session_id, "progress", {"percent": pct, "msg": f"AI: Section {idx}/{len(sections)} — {section_title[:40]}"})

            if len(section_content) < 100:
                continue

            sub_parts = []
            if len(section_content) > CHUNK_LIMIT:
                for i in range(0, len(section_content), CHUNK_LIMIT):
                    sub_parts.append(section_content[i:i + CHUNK_LIMIT])
            else:
                sub_parts = [section_content]

            all_subtopics = []
            for p_idx, part in enumerate(sub_parts, 1):
                part_title = f"{section_title} (Part {p_idx})" if len(sub_parts) > 1 else section_title
                result = generate_section_content(client, part_title, part)
                all_subtopics.extend(result.get('subtopics', []))
                if len(sub_parts) > 1:
                    time.sleep(2)

            course_modules.append({"module_name": section_title, "subtopics": all_subtopics})

        # Filter
        emit(session_id, "stage", "🧹 Filtering unwanted content...")
        course_modules = filter_unwanted_subtopics(course_modules)

        # Save final JSON
        json_path = os.path.join(out_dir, f"{session_id}_course_data.json")
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(course_modules, f, indent=2, ensure_ascii=False)

        # Count stats
        total_sub = sum(len(m.get('subtopics', [])) for m in course_modules)
        total_slides = sum(len(s.get('slides', [])) for m in course_modules for s in m.get('subtopics', []))
        total_words = sum(len(s.get('script', '').split()) for m in course_modules for s in m.get('subtopics', []))

        # Compile Master Professor Script
        script_path = os.path.join(out_dir, f"{session_id}_professor_script.txt")
        with open(script_path, 'w', encoding='utf-8') as f:
            f.write(f"Course: {pdf_name}\n")
            f.write("Professor's Master Lecture Script\n")
            f.write("=" * 50 + "\n\n")
            for m in course_modules:
                f.write(f"=== MODULE: {m.get('module_name', '')} ===\n\n")
                for sub in m.get('subtopics', []):
                    f.write(f"--- Subtopic: {sub.get('subtopic_title', '')} ---\n")
                    f.write(f"{sub.get('script', '')}\n\n")
                    
        emit(session_id, "download", {"id": "course_json", "label": "📦 Final Course JSON", "file": f"{session_id}_course_data.json"})
        emit(session_id, "download", {"id": "prof_script", "label": "🎙️ Professor Script (Lecture)", "file": f"{session_id}_professor_script.txt"})
        emit(session_id, "stats", {"modules": len(course_modules), "subtopics": total_sub, "slides": total_slides, "words": total_words, "speech_mins": round(total_words / 130, 1)})
        emit(session_id, "stage", "✅ Pipeline complete!")
        emit(session_id, "done", True)

    except Exception as e:
        emit(session_id, "error", str(e))


# --- ROUTES ---

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify({"error": "No file"}), 400

    file = request.files["file"]
    if not file.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Only PDF files allowed"}), 400

    session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = secure_filename(file.filename)
    filepath = os.path.join("uploads", f"{session_id}_{filename}")
    file.save(filepath)

    engine = request.form.get("engine", "tesseract")

    # Create progress queue
    progress_queues[session_id] = queue.Queue()

    # Run pipeline in background thread
    thread = threading.Thread(target=run_pipeline, args=(filepath, session_id, engine), daemon=True)
    thread.start()

    return jsonify({"session_id": session_id, "filename": filename})


@app.route("/progress/<session_id>")
def progress(session_id):
    """SSE endpoint for real-time progress."""
    def event_stream():
        q = progress_queues.get(session_id)
        if not q:
            yield f"data: {json.dumps({'type': 'error', 'data': 'Invalid session'})}\n\n"
            return

        while True:
            try:
                msg = q.get(timeout=120)
                yield f"data: {json.dumps(msg)}\n\n"
                if msg.get("type") == "done" or msg.get("type") == "error":
                    break
            except queue.Empty:
                yield f"data: {json.dumps({'type': 'heartbeat'})}\n\n"

        # Clean up
        if session_id in progress_queues:
            del progress_queues[session_id]

    return Response(event_stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/download/<path:filename>")
def download(filename):
    filepath = os.path.join("outputs", filename)
    if os.path.exists(filepath):
        return send_file(filepath, as_attachment=True, download_name=filename)
    return jsonify({"error": "File not found"}), 404


if __name__ == "__main__":
    app.run(debug=True, port=5000, threaded=True)
