import fitz
import os

def extract_images_from_pdf(pdf_path, session_id):
    """
    Extracts all images natively embedded in the PDF and saves them locally.
    Returns a mapping of page numbers to the paths of saved images.
    """
    out_dir = os.path.join("outputs", "images", session_id)
    os.makedirs(out_dir, exist_ok=True)
    
    doc = fitz.open(pdf_path)
    image_mapping = {}  # {page_num: [image_paths]}
    
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        image_list = page.get_images(full=True)
        
        if not image_list:
            continue
            
        page_num = page_idx + 1
        image_mapping[page_num] = []
        
        for img_index, img_info in enumerate(image_list):
            xref = img_info[0]
            base_image = doc.extract_image(xref)
            image_bytes = base_image["image"]
            image_ext = base_image["ext"]
            
            # Filter noise: Ignore tiny sub-2kb elements (often lines, icons, backgrounds)
            if len(image_bytes) < 2048: 
                continue
                
            img_filename = f"page_{page_num}_img_{img_index + 1}.{image_ext}"
            img_filepath = os.path.join(out_dir, img_filename)
            
            with open(img_filepath, "wb") as f:
                f.write(image_bytes)
                
            # Path to use in outputs: relative or absolute. We use relative to outputs/
            relative_path = os.path.join("images", session_id, img_filename)
            image_mapping[page_num].append(relative_path)
            
    doc.close()
    return image_mapping
