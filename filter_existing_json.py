"""Quick script to filter existing JSON course data files and remove unwanted subtopics."""
import json
import os
import sys

FILTER_KEYWORDS = [
    "learning activity",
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

def filter_json(filepath):
    with open(filepath, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    removed = 0
    filtered_modules = []
    
    for module in data:
        filtered_subtopics = []
        for sub in module.get('subtopics', []):
            title = sub.get('subtopic_title', '').lower().strip()
            if any(kw in title for kw in FILTER_KEYWORDS):
                removed += 1
                print(f"  [REMOVED] {sub.get('subtopic_title')}")
            else:
                filtered_subtopics.append(sub)
        
        if filtered_subtopics:
            module['subtopics'] = filtered_subtopics
            filtered_modules.append(module)
    
    # Save back
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(filtered_modules, f, indent=2, ensure_ascii=False)
    
    print(f"\n[DONE] Removed {removed} subtopics from {os.path.basename(filepath)}")

# Filter both JSON files
json_files = [
    "course_output/Extracted_OCR_Raw_Text_COURSE_DATA.json",
    "course_output/SLM Eeffective Communication and Professional Etiquette ODL_COURSE_DATA.json",
]

for jf in json_files:
    if os.path.exists(jf):
        print(f"\n{'='*50}")
        print(f"Filtering: {jf}")
        print(f"{'='*50}")
        filter_json(jf)
