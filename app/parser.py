"""
Deterministic, non-AI lab report extraction engine.

Pipeline:
1. Password-protected PDFs -> decrypted locally via qpdf (preferred) or pypdf.
2. Text-layer PDFs -> extracted with `pdftotext -layout` (poppler-utils) or pypdf.
3. Scanned / image-based PDFs (or uploaded PNG/JPG/TIFF) -> rasterized at 300 DPI
   via `pdftoppm`, preprocessed with Pillow (grayscale, 2x upscale if low-res,
   autocontrast, sharpen), OCR'd with local Tesseract (`image_to_data` TSV), and
   reconstructed into column-aligned layout text using word bounding boxes.
4. Column-aligned text -> parsed deterministically into canonical lab-tracker rows,
   handling dual Conventional/SI columns (preferring Conventional), qualitative
   urinalysis results, blood vs. urine disambiguation, and Lab Order ID detection.
"""

import io
import json
import re
import shutil
import statistics
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional

from openpyxl import load_workbook
from PIL import Image, ImageFilter, ImageOps
from pypdf import PdfReader, PdfWriter

from app.analysis import categorize_test, parse_ref_range, status_for

try:
    import pytesseract
    from pytesseract import Output as TessOutput
except ImportError:  # pragma: no cover
    pytesseract = None
    TessOutput = None


# ---------------------------------------------------------------------------
# Canonical test-name normalization (deterministic lookup, zero AI)
# ---------------------------------------------------------------------------

CANONICAL_ALIASES: dict[str, str] = {
    # Diabetes / Blood Sugar
    "fbs": "Glucose (Fasting)",
    "fasting blood sugar": "Glucose (Fasting)",
    "fasting blood glucose": "Glucose (Fasting)",
    "fasting glucose": "Glucose (Fasting)",
    "glucose, fasting": "Glucose (Fasting)",
    "glucose (fasting)": "Glucose (Fasting)",
    "glucose fasting": "Glucose (Fasting)",
    "hba1c": "HbA1c",
    "hb a1c": "HbA1c",
    "hemoglobin a1c": "HbA1c",
    "glycosylated hemoglobin": "HbA1c",
    "glycated hemoglobin": "HbA1c",
    "hba1c (ngsp)": "HbA1c (NGSP)",
    "hba1c (ifcc)": "HbA1c (IFCC)",
    "estimated average glucose": "Estimated Average Glucose",
    "eag": "Estimated Average Glucose",
    # Lipids
    "cholesterol": "Total Cholesterol",
    "cholesterol, total": "Total Cholesterol",
    "cholesterol (total)": "Total Cholesterol",
    "total cholesterol": "Total Cholesterol",
    "total chol": "Total Cholesterol",
    "hdl": "HDL Cholesterol",
    "hdl-c": "HDL Cholesterol",
    "hdl cholesterol": "HDL Cholesterol",
    "hdl-cholesterol": "HDL Cholesterol",
    "ldl": "LDL Cholesterol",
    "ldl-c": "LDL Cholesterol",
    "ldl cholesterol": "LDL Cholesterol",
    "ldl-cholesterol": "LDL Cholesterol",
    "ldl cholesterol (direct)": "LDL Cholesterol",
    "ldl cholesterol (calc)": "LDL Cholesterol",
    "ldl cholesterol (calculated)": "LDL Cholesterol",
    "non-hdl": "Non-HDL Cholesterol",
    "non hdl cholesterol": "Non-HDL Cholesterol",
    "non-hdl cholesterol": "Non-HDL Cholesterol",
    "triglyceride": "Triglycerides",
    "triglycerides": "Triglycerides",
    "vldl": "VLDL Cholesterol",
    "vldl cholesterol": "VLDL Cholesterol",
    "cholesterol/hdl ratio": "Total Cholesterol/HDL Ratio",
    "total cholesterol/hdl": "Total Cholesterol/HDL Ratio",
    "total cholesterol/hdl ratio": "Total Cholesterol/HDL Ratio",
    "tc/hdl ratio": "Total Cholesterol/HDL Ratio",
    # Kidney
    "creatinine": "Creatinine",
    "serum creatinine": "Creatinine",
    "creatinine, serum": "Creatinine",
    "creatinine with egfr": "Creatinine",
    "egfr": "eGFR",
    "gfr": "eGFR",
    "estimated gfr": "eGFR",
    "uric acid": "Uric Acid (BUA)",
    "blood uric acid": "Uric Acid (BUA)",
    "bua": "Uric Acid (BUA)",
    "uric acid (bua)": "Uric Acid (BUA)",
    "bun": "Urea / BUN",
    "blood urea nitrogen": "Urea / BUN",
    "urea": "Urea / BUN",
    "urea/bun": "Urea / BUN",
    "urea / bun": "Urea / BUN",
    # Liver
    "alt": "ALT (SGPT)",
    "sgpt": "ALT (SGPT)",
    "alt/sgpt": "ALT (SGPT)",
    "sgpt/alt": "ALT (SGPT)",
    "alt (sgpt)": "ALT (SGPT)",
    "sgpt (alt)": "ALT (SGPT)",
    "alanine aminotransferase": "ALT (SGPT)",
    "ast": "AST (SGOT)",
    "sgot": "AST (SGOT)",
    "ast/sgot": "AST (SGOT)",
    "sgot/ast": "AST (SGOT)",
    "ast (sgot)": "AST (SGOT)",
    "sgot (ast)": "AST (SGOT)",
    "aspartate aminotransferase": "AST (SGOT)",
    # Electrolytes & Minerals
    "sodium": "Sodium",
    "na": "Sodium",
    "na+": "Sodium",
    "potassium": "Potassium",
    "k": "Potassium",
    "k+": "Potassium",
    "chloride": "Chloride",
    "cl": "Chloride",
    "cl-": "Chloride",
    "calcium": "Calcium",
    "ca": "Calcium",
    # CBC
    "hemoglobin": "Hemoglobin",
    "hgb": "Hemoglobin",
    "hb": "Hemoglobin",
    "hematocrit": "Hematocrit",
    "hct": "Hematocrit",
    "rbc": "RBC Count (Blood)",
    "rbc count": "RBC Count (Blood)",
    "red blood cell count": "RBC Count (Blood)",
    "red cell count": "RBC Count (Blood)",
    "rbc count (blood)": "RBC Count (Blood)",
    "wbc": "WBC Count (Blood)",
    "wbc count": "WBC Count (Blood)",
    "white blood cell count": "WBC Count (Blood)",
    "white cell count": "WBC Count (Blood)",
    "wbc count (blood)": "WBC Count (Blood)",
    "platelet": "Platelet Count",
    "platelets": "Platelet Count",
    "platelet count": "Platelet Count",
    "plt": "Platelet Count",
    "mcv": "MCV",
    "mch": "MCH",
    "mchc": "MCHC",
    "rdw": "RDW-CV",
    "rdw-cv": "RDW-CV",
    "neutrophils": "Neutrophils",
    "segmenters": "Neutrophils",
    "lymphocytes": "Lymphocytes",
    "monocytes": "Monocytes",
    "eosinophils": "Eosinophils",
    "basophils": "Basophils",
}

URINALYSIS_ANALYTES: dict[str, str] = {
    "color": "Urinalysis - Color",
    "appearance": "Urinalysis - Appearance",
    "transparency": "Urinalysis - Appearance",
    "clarity": "Urinalysis - Appearance",
    "specific gravity": "Urinalysis - Specific Gravity",
    "sp. gravity": "Urinalysis - Specific Gravity",
    "ph": "Urinalysis - pH",
    "reaction": "Urinalysis - pH",
    "glucose": "Urinalysis - Glucose",
    "sugar": "Urinalysis - Glucose",
    "protein": "Urinalysis - Protein",
    "albumin": "Urinalysis - Protein",
    "ketones": "Urinalysis - Ketones",
    "ketone": "Urinalysis - Ketones",
    "nitrite": "Urinalysis - Nitrite",
    "nitrites": "Urinalysis - Nitrite",
    "bilirubin": "Urinalysis - Bilirubin",
    "urobilinogen": "Urinalysis - Urobilinogen",
    "blood": "Urinalysis - Blood",
    "occult blood": "Urinalysis - Blood",
    "leucocytes": "Urinalysis - Leucocytes",
    "leukocytes": "Urinalysis - Leucocytes",
    "leukocyte esterase": "Urinalysis - Leucocytes",
    "rbc": "Urinalysis - RBC Count (Urine)",
    "rbc count": "Urinalysis - RBC Count (Urine)",
    "red blood cells": "Urinalysis - RBC Count (Urine)",
    "wbc": "Urinalysis - WBC Count (Urine)",
    "wbc count": "Urinalysis - WBC Count (Urine)",
    "pus cells": "Urinalysis - WBC Count (Urine)",
    "white blood cells": "Urinalysis - WBC Count (Urine)",
    "epithelial cells": "Urinalysis - Epithelial Cells",
    "bacteria": "Urinalysis - Bacteria",
    "casts": "Urinalysis - Casts",
}

CONVENTIONAL_UNITS = {
    "mg/dl", "g/dl", "u/l", "iu/l", "meq/l", "%", "ml/min", "ml/min/1.73m2", "ml/min/1.73m^2",
    "ng/ml", "ug/dl", "pg/ml", "uiu/ml", "miu/l", "fl", "pg", "ratio",
    "x10^9/l", "x10^12/l", "10^9/l", "10^12/l", "x10^3/ul", "k/ul", "m/ul", "/hpf", "/lpf", "sec", "mm/hr",
}
SI_UNITS = {"mmol/l", "mmol/mol", "umol/l", "µmol/l", "g/l", "l/l", "ukat/l", "pmol/l", "nmol/l"}

_UNIT_PATTERN = (
    r"mg/dL|mmol/mol|mmol/L|umol/L|µmol/L|g/dL|g/L|L/L|U/L|IU/L|mEq/L|meq/L|%|ratio|"
    r"mL/min(?:/1\.73m\^?2)?|x?10\^?(?:3|9|12)/(?:uL|L)|"
    r"K/uL|M/uL|fL|pg/mL|pg|ng/mL|ug/dL|µg/dL|uIU/mL|µIU/mL|mIU/L|"
    r"sec|mm/hr|cells/uL|/HPF|/LPF|HPF|LPF"
)

_UNIT_RE = re.compile(rf"^({_UNIT_PATTERN})$", re.IGNORECASE)
_REF_RE = re.compile(
    r"^(?:[<>≤≥]=?\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:[-–—]|to)\s*\d+(?:\.\d+)?)$",
    re.IGNORECASE,
)
_NUM_VAL_RE = re.compile(r"^[<>≤≥]?\s*\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?$")
_QUAL_VAL_RE = re.compile(
    r"^(?:negative|positive|non[-\s]?reactive|reactive|trace|none|normal|abnormal|"
    r"clear|slightly\s+cloudy|cloudy|hazy|turbid|yellow|light\s+yellow|pale\s+yellow|"
    r"dark\s+yellow|straw|amber|few|rare|moderate|many|abundant|occasional|"
    r"1\+|2\+|3\+|4\+|\+\d|not\s+detected|detected)$",
    re.IGNORECASE,
)
_FLAG_TOKEN_RE = re.compile(r"^(H|L|HH|LL|HI|LO|High|Low|Normal|Abnormal|\*|\*\*|Ÿ|ŸŸ|ź|źź|↑|↓|▲|▼)$", re.IGNORECASE)

_DATE_PATTERNS = [
    (r"\b(\d{4}-\d{2}-\d{2})\b", "%Y-%m-%d"),
    (r"\b(\d{2}/\d{2}/\d{4})\b", "%m/%d/%Y"),
    (r"\b(\d{2}-\d{2}-\d{4})\b", "%m-%d-%Y"),
    (r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*-\d{1,2}-\d{4})\b", "%b-%d-%Y"),
    (r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4})\b", "%d %b %Y"),
    (r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})\b", "%b %d %Y"),
]

_ORDER_ID_RE = re.compile(
    r"(?:lab\s*(?:id|no\.?)|order\s*(?:no\.?|id|#)|accession\s*(?:no\.?|id|#)?|ref(?:erence)?\.?\s*(?:no\.?|id|#)|specimen\s*id)"
    r"\s*[:#-]?\s*([A-Z0-9][A-Z0-9\-/]{4,36})",
    re.IGNORECASE,
)

_SKIP_LINE_RE = re.compile(
    r"^(patient|age\b|gender\b|sex\b|doctor|physician|requesting|referring|client|page\s*[:\d]|lab\s*(?:id|no)|order\s*no|ref\.?\s*no|date\s|"
    r"sample\s+(?:received|collection)|serum\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d)|"
    r"edta\s+whole\s+blood|urine\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d)|"
    r"collected|received|released|reported|printed|verified|validated\s+by|performed\s+by|"
    r"pathologist|medical\s+technologist|prc#|important\s+notice|result\s+flags|"
    r"test\s+name|examination|analyte|parameter|result|conventional|si\s+unit|note:|remarks?:|disclaimer:|"
    r"this\s+(?:report|is\s+a\s+computer)|electronically\s+signed|end\s+of\s+report|"
    r"american\s+diabetes|guidelines\s+in|prediabetes|diabetes\s+\d|normal\s+less\s+than|[-=]{5,})",
    re.IGNORECASE,
)


def _try_parse_float(val: str) -> Optional[float]:
    s = val.strip()
    # Don't turn a range like "0-2" into a single float
    if re.match(r"^\d+(?:\.\d+)?\s*[-–]\s*\d+(?:\.\d+)?$", s):
        return None
    cleaned = s.lstrip("<>≤≥= ").replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _normalize_ref_range(raw: str) -> str:
    s = raw.strip().strip("()[]")
    s = re.sub(r"\s+to\s+", "-", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*[-–—]\s*", "-", s)
    s = re.sub(r"\s+", "", s)
    return s


def _normalize_flag(raw: Optional[str], value_numeric: Optional[float], ref_range: str) -> str:
    if raw:
        r = raw.strip().lower()
        if r in ("h", "hh", "hi", "high", "ÿ", "ÿÿ", "↑", "▲"):
            return "High"
        if r in ("l", "ll", "lo", "low", "ź", "źź", "↓", "▼"):
            return "Low"
        if r in ("normal", "n"):
            return "Normal"
        if r in ("*", "**", "abnormal", "a"):
            return "Abnormal"
    computed = status_for(value_numeric, ref_range)
    return computed or ""


def canonicalize_test_name(raw_name: str, in_urinalysis: bool = False) -> str:
    cleaned = re.sub(r"\s+", " ", raw_name).strip(" :-•·*")
    low = cleaned.lower()
    if in_urinalysis:
        if low.startswith("urinalysis"):
            sub = re.sub(r"^urinalysis\s*[-:]\s*", "", low).strip()
            if sub in URINALYSIS_ANALYTES:
                return URINALYSIS_ANALYTES[sub]
        elif low in URINALYSIS_ANALYTES:
            return URINALYSIS_ANALYTES[low]
    if low in CANONICAL_ALIASES:
        return CANONICAL_ALIASES[low]
    stripped = re.sub(r"\s*\([^)]*\)\s*$", "", low).strip()
    if stripped in CANONICAL_ALIASES and not in_urinalysis:
        return CANONICAL_ALIASES[stripped]
    return cleaned


def detect_lab_date(text: str) -> Optional[str]:
    lines = text.splitlines()
    prioritized = [
        line for line in lines
        if re.search(r"collect|draw|sample|specimen|exam|test\s*date|date\s*collected", line, re.IGNORECASE)
    ]
    for pool in (prioritized, lines[:50]):
        for line in pool:
            for pattern, fmt in _DATE_PATTERNS:
                m = re.search(pattern, line, re.IGNORECASE)
                if not m:
                    continue
                candidate = m.group(1).replace(",", "").replace(".", "")
                for try_fmt in (fmt, fmt.replace("%b", "%B")):
                    try:
                        dt = datetime.strptime(candidate, try_fmt)
                        if 2000 <= dt.year <= 2035:
                            return dt.strftime("%Y-%m-%d")
                    except ValueError:
                        continue
    return None


def detect_lab_order_id(text: str) -> Optional[str]:
    m = _ORDER_ID_RE.search(text[:3000])
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------------------
# Deterministic OCR (Pillow preprocessing + Tesseract TSV column reconstruction)
# ---------------------------------------------------------------------------

def preprocess_image_for_ocr(img: Image.Image) -> Image.Image:
    """Deterministic preprocessing to maximize table OCR accuracy on scans/photos."""
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    gray = ImageOps.grayscale(img)
    w, h = gray.size
    if w < 1600:
        scale = min(2.5, 1800 / max(w, 1))
        gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    gray = ImageOps.autocontrast(gray, cutoff=1)
    gray = gray.filter(ImageFilter.SHARPEN)
    return gray


def reconstruct_layout_from_tsv(data: dict) -> tuple[str, float]:
    """
    Reconstruct column-aligned text from Tesseract `image_to_data` dict.
    Groups words into visual horizontal lines by Y-center and inserts proportional
    multi-space column gaps based on X coordinates.
    """
    words = []
    n = len(data.get("text", []))
    for i in range(n):
        txt = (data["text"][i] or "").strip()
        if not txt:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if conf < 15:
            continue
        left = int(data["left"][i])
        top = int(data["top"][i])
        width = int(data["width"][i])
        height = int(data["height"][i])
        words.append(
            {
                "text": txt,
                "left": left,
                "right": left + width,
                "top": top,
                "height": max(height, 1),
                "yc": top + height / 2.0,
                "conf": conf,
            }
        )

    if not words:
        return "", 0.0

    median_h = statistics.median(w["height"] for w in words)
    y_tol = max(8.0, median_h * 0.55)
    char_widths = [
        (w["right"] - w["left"]) / max(len(w["text"]), 1)
        for w in words
        if len(w["text"]) >= 2
    ]
    avg_char_w = max(4.0, statistics.median(char_widths) if char_widths else median_h * 0.5)

    # Sort top-to-bottom, then left-to-right, and cluster into visual rows
    words.sort(key=lambda w: (w["yc"], w["left"]))
    rows: list[list[dict]] = []
    for w in words:
        placed = False
        for row in reversed(rows[-4:]):
            row_yc = statistics.mean(item["yc"] for item in row)
            if abs(w["yc"] - row_yc) <= y_tol:
                row.append(w)
                placed = True
                break
        if not placed:
            rows.append([w])

    # Sort rows top-to-bottom and words within each row left-to-right
    rows.sort(key=lambda r: statistics.mean(item["yc"] for item in r))
    lines = []
    for row in rows:
        row.sort(key=lambda item: item["left"])
        parts = [row[0]["text"]]
        for prev, curr in zip(row, row[1:]):
            gap = curr["left"] - prev["right"]
            if gap > avg_char_w * 1.9:
                spaces = max(2, min(14, int(round(gap / avg_char_w))))
                parts.append(" " * spaces + curr["text"])
            else:
                parts.append(" " + curr["text"])
        lines.append("".join(parts))

    avg_conf = round(statistics.mean(w["conf"] for w in words), 1)
    return "\n".join(lines), avg_conf


def ocr_image_to_layout_text(img: Image.Image) -> tuple[str, float]:
    if pytesseract is None or not shutil.which("tesseract"):
        raise ValueError(
            "Local Tesseract OCR is not installed on this host. "
            "Run LabTracker via Docker Compose (where tesseract-ocr is bundled) to OCR scanned PDFs or images."
        )
    processed = preprocess_image_for_ocr(img)
    tsv = pytesseract.image_to_data(
        processed,
        lang="eng",
        config="--oem 3 --psm 6",
        output_type=TessOutput.DICT,
    )
    return reconstruct_layout_from_tsv(tsv)


# ---------------------------------------------------------------------------
# PDF Decryption + Hybrid Text-Layer / Deterministic OCR Extraction
# ---------------------------------------------------------------------------

def _decrypt_pdf_bytes(pdf_bytes: bytes, password: Optional[str]) -> tuple[bytes, bool]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    if not reader.is_encrypted:
        return pdf_bytes, False

    if not password:
        raise ValueError("This PDF is password-protected. Enter the PDF password and try again.")

    # Prefer qpdf when installed (handles AES-256 portal exports reliably)
    if shutil.which("qpdf"):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "in.pdf"
            dst = Path(tmpdir) / "out.pdf"
            src.write_bytes(pdf_bytes)
            proc = subprocess.run(
                ["qpdf", f"--password={password}", "--decrypt", str(src), str(dst)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 0 and dst.exists():
                return dst.read_bytes(), True
            if "invalid password" in (proc.stderr or "").lower():
                raise ValueError("Incorrect PDF password. Please verify the password and try again.")

    # Pure-Python pypdf fallback
    res = reader.decrypt(password)
    if res == 0:
        raise ValueError("Incorrect PDF password. Please verify the password and try again.")
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), True


def _extract_pdf_text_layer(working_bytes: bytes) -> tuple[str, int]:
    reader = PdfReader(io.BytesIO(working_bytes))
    page_count = len(reader.pages)

    if shutil.which("pdftotext"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
            tmp.write(working_bytes)
            tmp.flush()
            proc = subprocess.run(
                ["pdftotext", "-layout", tmp.name, "-"],
                capture_output=True,
                text=True,
                timeout=25,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout, page_count

    chunks = []
    for page in reader.pages:
        try:
            chunks.append(page.extract_text(extraction_mode="layout") or "")
        except Exception:
            chunks.append(page.extract_text() or "")
    return "\n".join(chunks), page_count


def _ocr_pdf_bytes(working_bytes: bytes, max_pages: int = 12) -> tuple[str, int, float]:
    if not shutil.which("pdftoppm"):
        raise ValueError(
            "Scanned PDF detected, but poppler-utils (pdftoppm) is not installed on this host. "
            "Run LabTracker via Docker Compose for full OCR support."
        )
    with tempfile.TemporaryDirectory() as tmpdir:
        pdf_path = Path(tmpdir) / "doc.pdf"
        prefix = Path(tmpdir) / "page"
        pdf_path.write_bytes(working_bytes)
        proc = subprocess.run(
            ["pdftoppm", "-png", "-r", "300", "-l", str(max_pages), str(pdf_path), str(prefix)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            raise ValueError(f"Failed to rasterize PDF pages for OCR: {proc.stderr.strip()}")

        page_images = sorted(Path(tmpdir).glob("page-*.png"))
        if not page_images:
            raise ValueError("No pages could be rendered from this PDF.")

        page_texts = []
        confs = []
        for img_path in page_images:
            with Image.open(img_path) as im:
                txt, conf = ocr_image_to_layout_text(im)
                page_texts.append(txt)
                if conf > 0:
                    confs.append(conf)

        avg_conf = round(statistics.mean(confs), 1) if confs else 0.0
        return "\n\n".join(page_texts), len(page_images), avg_conf


def extract_pdf(pdf_bytes: bytes, password: Optional[str] = None, force_ocr: bool = False) -> dict:
    working_bytes, was_encrypted = _decrypt_pdf_bytes(pdf_bytes, password)
    text = ""
    page_count = 0
    method = "pdf-text-layer"
    ocr_conf = None
    warning = None

    if not force_ocr:
        text, page_count = _extract_pdf_text_layer(working_bytes)

    non_ws = len(re.sub(r"\s+", "", text))
    if force_ocr or non_ws < 40:
        try:
            text, page_count, ocr_conf = _ocr_pdf_bytes(working_bytes)
            method = "pdf-ocr"
        except ValueError as exc:
            if non_ws == 0:
                warning = str(exc)
            else:
                method = "pdf-text-layer"

    parsed = parse_lab_text(text)
    parsed["was_encrypted"] = was_encrypted
    parsed["extraction_method"] = method
    parsed["pages_processed"] = page_count
    parsed["ocr_avg_confidence"] = ocr_conf
    parsed["file_type"] = "pdf"
    if warning:
        parsed["warning"] = warning
    elif method == "pdf-ocr" and ocr_conf is not None and ocr_conf < 65:
        parsed["warning"] = (
            f"OCR completed with low average confidence ({ocr_conf}%). "
            "Please double-check extracted values against the text preview before saving."
        )
    return parsed


def extract_image(image_bytes: bytes) -> dict:
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            text, ocr_conf = ocr_image_to_layout_text(img)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not read image file: {exc}")

    parsed = parse_lab_text(text)
    parsed["was_encrypted"] = False
    parsed["extraction_method"] = "image-ocr"
    parsed["pages_processed"] = 1
    parsed["ocr_avg_confidence"] = ocr_conf
    parsed["file_type"] = "image"
    if ocr_conf < 65:
        parsed["warning"] = (
            f"Image OCR average confidence was {ocr_conf}%. "
            "Verify values against the original image before saving."
        )
    return parsed


# ---------------------------------------------------------------------------
# Deterministic Multi-Column Lab Table Parser
# ---------------------------------------------------------------------------

def _split_value_and_inline_flag(token: str) -> tuple[str, Optional[str]]:
    s = token.strip()
    # Leading flag glyph (e.g. "Ÿ 84" or "ź 3.1")
    m_lead = re.match(r"^(ŸŸ|Ÿ|źź|ź|↑|↓|▲|▼|H|L)\s+([<>≤≥]?\s*\d+(?:,\d{3})*(?:\.\d+)?)$", s, re.IGNORECASE)
    if m_lead:
        return m_lead.group(2).strip(), m_lead.group(1).strip()
    # Trailing flag (e.g. "218 H" or "84*")
    m_trail = re.match(r"^([<>≤≥]?\s*\d+(?:,\d{3})*(?:\.\d+)?)\s*(H|L|HH|LL|\*|ŸŸ|Ÿ|źź|ź|↑|↓)$", s, re.IGNORECASE)
    if m_trail:
        return m_trail.group(1).strip(), m_trail.group(2).strip()
    return s, None


def _extract_result_groups(columns: list[str]) -> list[dict]:
    """
    Scan columns after the test name to collect (value, unit, ref_range, flag) groups.
    A single line may contain 1 group (standard) or 2 groups (SI + Conventional).
    """
    groups = []
    i = 0
    pending_flag = ""
    while i < len(columns):
        tok = columns[i].strip()
        if not tok:
            i += 1
            continue

        if _FLAG_TOKEN_RE.match(tok):
            pending_flag = tok
            i += 1
            continue

        val_part, inline_flag = _split_value_and_inline_flag(tok)
        is_num = bool(_NUM_VAL_RE.match(val_part))
        is_qual = bool(_QUAL_VAL_RE.match(val_part))

        if not (is_num or is_qual):
            pending_flag = ""
            i += 1
            continue

        group = {
            "value": val_part,
            "value_numeric": _try_parse_float(val_part) if is_num else None,
            "unit": "",
            "ref_range": "",
            "flag": inline_flag or pending_flag,
        }
        pending_flag = ""
        j = i + 1
        while j < len(columns):
            nxt = columns[j].strip()
            if not nxt:
                j += 1
                continue
            # If we already have unit or ref_range and encounter a flag or numeric value, it belongs to the NEXT group (e.g. Conv column)
            if (group["unit"] or group["ref_range"]) and _FLAG_TOKEN_RE.match(nxt):
                break
            nxt_val, _ = _split_value_and_inline_flag(nxt)
            if (group["unit"] or group["ref_range"]) and _NUM_VAL_RE.match(nxt_val) and not _REF_RE.match(nxt):
                break
            if _FLAG_TOKEN_RE.match(nxt) and not group["flag"]:
                group["flag"] = nxt
                j += 1
                continue
            if _UNIT_RE.match(nxt) and not group["unit"]:
                group["unit"] = nxt
                j += 1
                continue
            # Combined "unit  ref" inside one loosely spaced cell
            m_combo = re.match(rf"^({_UNIT_PATTERN})\s+(.+)$", nxt, re.IGNORECASE)
            if m_combo and not group["unit"]:
                group["unit"] = m_combo.group(1)
                rest = m_combo.group(2).strip()
                if _REF_RE.match(rest.strip("()[]")):
                    group["ref_range"] = _normalize_ref_range(rest)
                j += 1
                continue
            if _REF_RE.match(nxt.strip("()[]")) and not group["ref_range"]:
                group["ref_range"] = _normalize_ref_range(nxt)
                j += 1
                continue
            if nxt.lower() in ("negative", "non-reactive", "none", "clear", "normal") and not group["ref_range"] and is_qual:
                group["ref_range"] = nxt
                j += 1
                continue
            break

        groups.append(group)
        i = j

    return groups


def _choose_preferred_group(groups: list[dict]) -> Optional[dict]:
    if not groups:
        return None
    if len(groups) == 1:
        return groups[0]
    # Prefer Conventional/US units when a report prints both Conventional and SI columns
    for g in groups:
        if g["unit"].lower() in CONVENTIONAL_UNITS:
            return g
    for g in groups:
        if g["unit"].lower() not in SI_UNITS:
            return g
    return groups[0]


def parse_lab_text(text: str) -> dict:
    detected_date = detect_lab_date(text)
    lab_order_id = detect_lab_order_id(text)
    rows = []
    unmatched_lines = []
    seen = set()
    in_urinalysis = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or len(line) < 4:
            continue

        # Track section headings to disambiguate Blood vs. Urine analytes
        if re.search(r"\burinalysis\b|\burine\s+(?:exam|analysis|microscopy)\b", line, re.IGNORECASE) and len(line) < 60:
            in_urinalysis = True
            continue
        if re.search(
            r"\b(?:hematology|complete\s+blood\s+count|cbc|clinical\s+chemistry|lipid\s+profile|lipid\s+panel|liver\s+function|electrolytes)\b",
            line,
            re.IGNORECASE,
        ) and len(line) < 60:
            in_urinalysis = False
            continue

        if _SKIP_LINE_RE.match(line):
            continue

        # Split by 2+ spaces (layout-preserving columns)
        cols = [c.strip() for c in re.split(r"\s{2,}", line) if c.strip()]
        if len(cols) < 2:
            # Single-spaced fallback: "<Test Name> <NumericVal> [H/L] <Unit> [Ref]"
            m_single = re.match(
                rf"^([A-Za-z][A-Za-z0-9\s/().,\-]+?)\s+([<>≤≥]?\d+(?:\.\d+)?)\s*"
                rf"(H|L|High|Low|\*)?\s*({_UNIT_PATTERN})(?:\s+(.+))?$",
                line,
                re.IGNORECASE,
            )
            if m_single:
                cols = [x for x in m_single.groups() if x]
            else:
                continue

        raw_name = cols[0]
        if not re.match(r"^[A-Za-z]", raw_name) or len(raw_name) > 64:
            continue

        groups = _extract_result_groups(cols[1:])
        chosen = _choose_preferred_group(groups)
        if not chosen:
            # Record lines that have digits/units so the user can see anything missed
            if re.search(r"\d", " ".join(cols[1:])) and len(unmatched_lines) < 25:
                unmatched_lines.append(line)
            continue

        canonical_name = canonicalize_test_name(raw_name, in_urinalysis=in_urinalysis)
        cat = categorize_test(canonical_name)

        # Guard against header/footer false positives: require unit, ref_range, known category, or urinalysis
        if not chosen["unit"] and not chosen["ref_range"] and cat == "Other Tests" and not in_urinalysis:
            continue

        key = canonical_name.lower()
        if key in seen:
            continue
        seen.add(key)

        flag = _normalize_flag(chosen["flag"], chosen["value_numeric"], chosen["ref_range"])
        rows.append(
            {
                "test_name": canonical_name,
                "value": chosen["value"],
                "value_numeric": chosen["value_numeric"],
                "unit": chosen["unit"],
                "ref_range": chosen["ref_range"],
                "flag": flag,
                "category": cat,
            }
        )

    return {
        "detected_date": detected_date,
        "lab_order_id": lab_order_id,
        "rows": rows,
        "unmatched_lines": unmatched_lines,
        "raw_text_preview": text[:6000],
    }


# ---------------------------------------------------------------------------
# Excel (.xlsx) & JSON Importers (lab-tracker compatible)
# ---------------------------------------------------------------------------

def parse_xlsx_database(xlsx_bytes: bytes) -> dict:
    """Import rows from a lab-tracker Excel workbook (<Patient>_Lab_Database.xlsx)."""
    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    ws = wb.active
    rows = []
    dates = set()

    for r in ws.iter_rows(min_row=2, values_only=True):
        vals = (list(r) + [None] * 8)[:8]
        date_val, test_name, value, value_numeric, unit, ref_range, flag, _source = vals
        if not test_name:
            continue
        if isinstance(date_val, datetime):
            date_str = date_val.strftime("%Y-%m-%d")
        else:
            date_str = str(date_val or "").strip()[:10]
        if date_str:
            dates.add(date_str)
        val_str = "" if value is None else str(value).strip()
        val_num = value_numeric if isinstance(value_numeric, (int, float)) else _try_parse_float(val_str)
        ref_str = str(ref_range or "").strip()
        flag_str = _normalize_flag(str(flag or ""), val_num, ref_str)
        name_str = str(test_name).strip()
        rows.append(
            {
                "date": date_str,
                "test_name": name_str,
                "value": val_str,
                "value_numeric": val_num,
                "unit": str(unit or "").strip(),
                "ref_range": ref_str,
                "flag": flag_str,
                "category": categorize_test(name_str),
            }
        )

    return {
        "detected_date": max(dates) if dates else None,
        "lab_order_id": None,
        "multi_date": len(dates) > 1,
        "extraction_method": "xlsx",
        "pages_processed": 1,
        "ocr_avg_confidence": None,
        "rows": rows,
        "unmatched_lines": [],
        "raw_text_preview": f"Imported {len(rows)} rows across {len(dates)} date(s) from Excel workbook.",
    }


def parse_json_import(json_bytes: bytes) -> dict:
    """Import either rows.json or a lab-tracker *_Lab_Summary.json."""
    data = json.loads(json_bytes.decode("utf-8"))
    rows = []
    dates = set()

    if isinstance(data, dict) and isinstance(data.get("tests"), list):
        for test in data["tests"]:
            name = str(test.get("test_name", "")).strip()
            for h in test.get("history", []):
                d = str(h.get("date") or "").strip()
                if d:
                    dates.add(d)
                val = str(h.get("value", "")).strip()
                val_num = h.get("value_numeric")
                ref_range = str(h.get("ref_range") or "").strip()
                rows.append(
                    {
                        "date": d,
                        "test_name": name,
                        "value": val,
                        "value_numeric": val_num,
                        "unit": str(h.get("unit") or "").strip(),
                        "ref_range": ref_range,
                        "flag": _normalize_flag(h.get("flag") or h.get("status"), val_num, ref_range),
                        "category": categorize_test(name),
                    }
                )
    elif isinstance(data, list):
        for item in data:
            name = str(item.get("test_name", "")).strip()
            if not name:
                continue
            d = str(item.get("date") or "").strip()
            if d:
                dates.add(d)
            val = str(item.get("value", "")).strip()
            val_num = item.get("value_numeric")
            if val_num is None:
                val_num = _try_parse_float(val)
            ref_range = str(item.get("ref_range") or "").strip()
            rows.append(
                {
                    "date": d,
                    "test_name": name,
                    "value": val,
                    "value_numeric": val_num,
                    "unit": str(item.get("unit") or "").strip(),
                    "ref_range": ref_range,
                    "flag": _normalize_flag(item.get("flag"), val_num, ref_range),
                    "category": categorize_test(name),
                }
            )
    else:
        raise ValueError("Unsupported JSON format. Expected a lab-tracker summary JSON or a rows array.")

    return {
        "detected_date": max(dates) if dates else None,
        "lab_order_id": None,
        "multi_date": len(dates) > 1,
        "extraction_method": "json",
        "pages_processed": 1,
        "ocr_avg_confidence": None,
        "rows": rows,
        "unmatched_lines": [],
        "raw_text_preview": f"Parsed {len(rows)} rows from JSON.",
    }
