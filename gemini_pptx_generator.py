"""
PPTX Generator with Black Theme from Template.
Clones decorative elements from template slides and injects black backgrounds.
"""
import os
import json
from copy import deepcopy
from lxml import etree
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN

# --- CONFIG ---
TEMPLATE_PATH = "Black and Grey 3D Shapes Tech Company Presentation.pptx"
JSON_DATA_PATH = "course_output/Extracted_OCR_Raw_Text_COURSE_DATA.json"
OUTPUT_PPTX = "course_output/DARK_THEME_FINAL.pptx"
MAX_SLIDES = 5  # Limit for testing

# XML Namespaces
NSMAP = {
    'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
}

def extract_template_assets(prs):
    """Extract backgrounds and decorative shapes from template slides."""
    assets = {
        'bg_xml': None,
        'decor_shapes': [],     # Freeform decorative 3D shapes
        'title_slide': None,    # Full XML of slide 0 (title)
        'section_slide': None,  # Full XML of a section-style slide
    }
    
    if len(prs.slides) > 0:
        # Get background from first slide
        slide0 = prs.slides[0]
        csld = slide0._element.find('p:cSld', NSMAP)
        bg = csld.find('p:bg', NSMAP)
        if bg is not None:
            assets['bg_xml'] = deepcopy(bg)
        
        # Collect decorative freeform shapes from slide 3 (Vision - nice balanced layout)
        if len(prs.slides) > 3:
            slide3 = prs.slides[3]
            sp_tree = slide3._element.find('p:cSld', NSMAP).find('p:spTree', NSMAP)
            for child in sp_tree:
                tag = child.tag.split('}')[-1] if '}' in child.tag else child.tag
                if tag == 'sp':
                    # Check if it's a Freeform (decorative shape, not a TextBox)
                    nvSpPr = child.find('.//p:nvSpPr/p:cNvPr', NSMAP)
                    if nvSpPr is not None:
                        name = nvSpPr.get('name', '')
                        if 'Freeform' in name:
                            assets['decor_shapes'].append(deepcopy(child))
    
    return assets


def add_black_background(slide, bg_xml_template=None):
    """Add solid black background to a slide."""
    csld = slide._element.find('p:cSld', NSMAP)
    
    # Remove existing background if any
    existing_bg = csld.find('p:bg', NSMAP)
    if existing_bg is not None:
        csld.remove(existing_bg)
    
    if bg_xml_template is not None:
        csld.insert(0, deepcopy(bg_xml_template))
    else:
        # Fallback: create black background XML
        bg_xml = '''<p:bg xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
                          xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
            <p:bgPr>
                <a:solidFill>
                    <a:srgbClr val="000000"/>
                </a:solidFill>
                <a:effectLst/>
            </p:bgPr>
        </p:bg>'''
        csld.insert(0, etree.fromstring(bg_xml))


def add_decorative_shapes(slide, decor_shapes):
    """Add decorative freeform shapes to a slide."""
    sp_tree = slide._element.find('p:cSld', NSMAP).find('p:spTree', NSMAP)
    for shape_xml in decor_shapes:
        sp_tree.append(deepcopy(shape_xml))


def add_text_box(slide, text, left, top, width, height, 
                 font_size=14, bold=False, color=RGBColor(0xFF, 0xFF, 0xFF),
                 alignment=PP_ALIGN.LEFT, font_name='Calibri'):
    """Add a styled text box to a slide."""
    txBox = slide.shapes.add_textbox(left, top, width, height)
    tf = txBox.text_frame
    tf.word_wrap = True
    
    p = tf.paragraphs[0]
    p.text = text
    p.font.size = font_size
    p.font.bold = bold
    p.font.color.rgb = color
    p.font.name = font_name
    p.alignment = alignment
    
    return txBox


def create_title_slide(prs, assets, title, subtitle):
    """Create a title slide with black background and white text."""
    slide_layout = prs.slide_layouts[6]  # Blank
    slide = prs.slides.add_slide(slide_layout)
    
    add_black_background(slide, assets['bg_xml'])
    add_decorative_shapes(slide, assets['decor_shapes'])
    
    # Title - large centered text
    add_text_box(slide, title.upper(),
                 left=Inches(2.0), top=Inches(3.0),
                 width=Inches(16.0), height=Inches(2.0),
                 font_size=Pt(44), bold=True,
                 color=RGBColor(0xFF, 0xFF, 0xFF),
                 alignment=PP_ALIGN.CENTER)
    
    # Subtitle
    add_text_box(slide, subtitle,
                 left=Inches(4.0), top=Inches(5.5),
                 width=Inches(12.0), height=Inches(1.0),
                 font_size=Pt(18), bold=False,
                 color=RGBColor(0xAA, 0xAA, 0xAA),
                 alignment=PP_ALIGN.CENTER)
    
    return slide


def create_section_slide(prs, assets, section_title):
    """Create a section header slide."""
    slide_layout = prs.slide_layouts[6]  # Blank
    slide = prs.slides.add_slide(slide_layout)
    
    add_black_background(slide, assets['bg_xml'])
    add_decorative_shapes(slide, assets['decor_shapes'])
    
    # Section title - large
    add_text_box(slide, section_title.upper(),
                 left=Inches(3.0), top=Inches(3.5),
                 width=Inches(14.0), height=Inches(2.5),
                 font_size=Pt(40), bold=True,
                 color=RGBColor(0xFF, 0xFF, 0xFF),
                 alignment=PP_ALIGN.CENTER)
    
    return slide


def create_content_slide(prs, assets, title, bullets):
    """Create a content slide with title and bullet points."""
    slide_layout = prs.slide_layouts[6]  # Blank
    slide = prs.slides.add_slide(slide_layout)
    
    add_black_background(slide, assets['bg_xml'])
    add_decorative_shapes(slide, assets['decor_shapes'])
    
    # Slide Title
    add_text_box(slide, title.upper(),
                 left=Inches(1.5), top=Inches(0.8),
                 width=Inches(10.0), height=Inches(1.2),
                 font_size=Pt(28), bold=True,
                 color=RGBColor(0xFF, 0xFF, 0xFF),
                 alignment=PP_ALIGN.LEFT)
    
    # Bullet points - each as its own text box with bullet marker
    y_pos = Inches(2.5)
    for bullet in bullets:
        bullet_text = f"•  {bullet}"
        add_text_box(slide, bullet_text,
                     left=Inches(2.0), top=y_pos,
                     width=Inches(14.0), height=Inches(1.0),
                     font_size=Pt(16), bold=False,
                     color=RGBColor(0xDD, 0xDD, 0xDD),
                     alignment=PP_ALIGN.LEFT)
        y_pos += Inches(1.2)
    
    return slide


def remove_all_slides(prs):
    """Remove all existing slides from the presentation."""
    while len(prs.slides) > 0:
        rId = prs.slides._sldIdLst[0].rId
        prs.part.drop_rel(rId)
        del prs.slides._sldIdLst[0]


def generate_pptx():
    if not os.path.exists(JSON_DATA_PATH):
        print(f"Error: {JSON_DATA_PATH} not found.")
        return

    with open(JSON_DATA_PATH, 'r', encoding='utf-8') as f:
        course_data = json.load(f)

    # Load template
    prs = Presentation(TEMPLATE_PATH)
    
    print("[*] Extracting template assets (backgrounds, 3D shapes)...")
    assets = extract_template_assets(prs)
    print(f"    Background: {'Found' if assets['bg_xml'] is not None else 'NOT FOUND'}")
    print(f"    Decorative shapes: {len(assets['decor_shapes'])} found")
    
    # Remove all template slides
    print("[*] Clearing template slides...")
    remove_all_slides(prs)
    
    print("[*] Generating slides with dark theme...")
    print()

    # Add opening title slide
    create_title_slide(prs,  assets,
        "Communication & Professional Etiquette",
        "Certificate Course — AI Generated Presentation"
    )
    print("  [+] Title Slide")

    slide_count = 0
    
    for module in course_data:
        module_name = module.get('module_name', 'Unnamed Section')
        
        # Skip modules that only have error subtopics
        subtopics = module.get('subtopics', [])
        valid_subtopics = [s for s in subtopics if s.get('subtopic_title') != 'Extraction Error']
        if not valid_subtopics:
            print(f"  [~] Skipping error module: {module_name}")
            continue

        # Add section header
        create_section_slide(prs, assets, module_name)
        print(f"  [+] Section: {module_name}")

        for subtopic in valid_subtopics:
            for slide_data in subtopic.get('slides', []):
                slide_title = slide_data.get('title', 'Slide')
                bullets = slide_data.get('bullets', [])

                if not bullets or slide_title == 'Error':
                    continue

                create_content_slide(prs, assets, slide_title, bullets)
                slide_count += 1
                print(f"    [{slide_count}] {slide_title}")

                if slide_count >= MAX_SLIDES:
                    break
            if slide_count >= MAX_SLIDES:
                break
        if slide_count >= MAX_SLIDES:
            break

    # Save
    os.makedirs(os.path.dirname(OUTPUT_PPTX), exist_ok=True)
    prs.save(OUTPUT_PPTX)
    print(f"\n[SUCCESS] {slide_count} content slides + section/title slides saved")
    print(f"[SUCCESS] Output: {OUTPUT_PPTX}")


if __name__ == "__main__":
    generate_pptx()
