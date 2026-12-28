import io
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Font

_REFERENCES_DIR = Path(__file__).resolve().parent / "references"
_DESCRIPTIONS_PATH = _REFERENCES_DIR / "test_descriptions.json"
_CATEGORIES_PATH = _REFERENCES_DIR / "test_categories.json"
_DESCRIPTIONS_CACHE = None
_CATEGORIES_CACHE = None

STATUS_SORT_ORDER = {"Abnormal": 0, "High": 1, "Low": 2, "Normal": 3, "-": 4}

CATEGORY_ORDER = [
    "Diabetes / Blood Sugar",
    "Lipid Panel",
    "Kidney Function",
    "Electrolytes",
    "Liver Function",
    "Minerals & Vitamins",
    "Complete Blood Count",
    "Urinalysis",
    "Imaging & Cardiac",
    "Other Tests",
]

FINDING_GUIDANCE = [
    {
        "key": "lipids_high",
        "trigger": {
            "total cholesterol": "High",
            "ldl cholesterol": "High",
            "non-hdl cholesterol": "High",
            "total cholesterol/hdl ratio": "High",
        },
        "title": "Elevated Cholesterol (Total, LDL, Non-HDL, and Total/HDL Ratio)",
        "steps": [
            "Repeat a fasting lipid panel in 8-12 weeks to confirm the trend before deciding on treatment.",
            "Discuss overall cardiovascular risk with a doctor (blood pressure, family history, smoking status, waist circumference) — LDL/non-HDL targets depend on that broader risk picture.",
            "Ask whether statin therapy is appropriate if diet and exercise changes do not bring LDL down within a few months.",
        ],
        "diet": [
            "Cut back on saturated fat: fatty/processed meats, skin-on poultry, butter, full-fat dairy, and fried food.",
            "Avoid trans fats entirely (many packaged baked goods and margarine).",
            "Add soluble fiber daily: oats, beans/lentils, apples, and vegetables — this directly lowers LDL.",
            "Swap in healthy fats: olive oil, nuts, avocado, and fatty fish (salmon, mackerel) 2-3x/week.",
            "Limit added sugar and refined carbs, which drive up triglycerides and lower HDL.",
        ],
        "habits": [
            "Get at least 150 minutes/week of moderate aerobic exercise (brisk walking, cycling, swimming).",
            "Work toward a healthy waist circumference/BMI — even a 5-10% weight reduction meaningfully improves lipids.",
            "Avoid smoking and limit alcohol.",
        ],
    },
    {
        "key": "liver_enzymes_high",
        "trigger": {"alt (sgpt)": "High", "ast (sgot)": "High", "alt": "High", "ast": "High"},
        "title": "Elevated Liver Enzymes (ALT/AST)",
        "steps": [
            "Repeat liver function tests in 4-8 weeks — mildly elevated ALT/AST are common and often resolve once the underlying cause is addressed.",
            "Mention any alcohol intake, supplements, herbal products, or frequent OTC pain relievers (acetaminophen/NSAIDs) to a doctor.",
            "If enzymes stay elevated on repeat testing, ask about a liver ultrasound to screen for fatty liver.",
        ],
        "diet": [
            "Reduce or eliminate alcohol — even moderate drinking measurably raises ALT/AST.",
            "Cut down on fried, fatty, and highly processed foods, and added sugar.",
            "Increase vegetables, whole grains, and lean protein.",
        ],
        "habits": [
            "Aim for regular exercise and gradual weight loss if overweight — the strongest evidence-backed lever for fatty-liver enzyme elevations.",
            "Avoid unnecessary or high-dose over-the-counter medications and unregulated supplements.",
        ],
    },
    {
        "key": "uric_acid_high",
        "trigger": {"uric acid (bua)": "High", "uric acid": "High"},
        "title": "Elevated Uric Acid",
        "steps": [
            "Flag elevated uric acid to a doctor, especially if there is any history of gout, kidney stones, or joint pain/swelling.",
            "Recheck alongside kidney function (creatinine/eGFR) on the next panel.",
        ],
        "diet": [
            "Cut back on purine-rich foods: organ meats, red meat, shellfish, and anchovies/sardines.",
            "Limit beer, other alcohol, and sugary drinks/high-fructose corn syrup.",
            "Increase water intake and low-fat dairy, both associated with lower uric acid.",
        ],
        "habits": [
            "Stay well hydrated day to day.",
            "Aim for gradual, sustained weight changes rather than rapid fasting (which can temporarily raise uric acid).",
        ],
    },
    {
        "key": "glucose_high",
        "trigger": {"hba1c": "High", "glucose (fasting)": "High", "fasting glucose": "High"},
        "title": "Elevated Blood Sugar / HbA1c",
        "steps": [
            "Confirm with a repeat fasting glucose and HbA1c if this is the first elevated reading.",
            "Review blood sugar targets and monitoring cadence with a doctor.",
        ],
        "diet": [
            "Emphasize high-fiber vegetables, legumes, lean protein, and whole grains; cut back on sugary beverages and refined carbs.",
            "Pair carbohydrates with protein or healthy fats to blunt post-meal glucose spikes.",
        ],
        "habits": [
            "Take a 10-15 minute walk after meals and combine regular aerobic activity with resistance training.",
            "Prioritize consistent sleep — poor sleep directly worsens insulin sensitivity.",
        ],
    },
]

MINOR_FINDING_NOTES = {
    "urea / bun": "Slightly low BUN by itself, with normal creatinine/eGFR, is usually not clinically significant — it can simply reflect good hydration or a lower-protein meal before the draw.",
    "urea/bun": "Slightly low BUN by itself, with normal creatinine/eGFR, is usually not clinically significant — it can simply reflect good hydration or a lower-protein meal before the draw.",
    "basophils": "A basophil count slightly below range is a common, usually inconsequential minor variant when the rest of the CBC is normal.",
}


def load_test_descriptions() -> dict:
    global _DESCRIPTIONS_CACHE
    if _DESCRIPTIONS_CACHE is not None:
        return _DESCRIPTIONS_CACHE
    lookup = {}
    try:
        with open(_DESCRIPTIONS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    for key, entry in data.items():
        if key.startswith("_"):
            continue
        for alias in entry.get("match", [key]):
            lookup[alias.strip().lower()] = entry
    _DESCRIPTIONS_CACHE = lookup
    return lookup


def _normalize_test_key(test_name: str) -> tuple[str, str]:
    key = test_name.strip().lower()
    stripped = re.sub(r"\s*\([^)]*\)\s*$", "", key).strip()
    return key, stripped


def find_test_description(test_name: str) -> Optional[dict]:
    lookup = load_test_descriptions()
    key, stripped = _normalize_test_key(test_name)
    if key in lookup:
        return lookup[key]
    if stripped and stripped in lookup:
        return lookup[stripped]
    return None


def load_test_categories() -> dict:
    global _CATEGORIES_CACHE
    if _CATEGORIES_CACHE is not None:
        return _CATEGORIES_CACHE
    try:
        with open(_CATEGORIES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = []
    lookup = {}
    for entry in data:
        for alias in entry.get("match", []):
            lookup[alias.strip().lower()] = entry["category"]
    _CATEGORIES_CACHE = lookup
    return lookup


def categorize_test(test_name: str) -> str:
    lookup = load_test_categories()
    key, stripped = _normalize_test_key(test_name)
    if key in lookup:
        return lookup[key]
    if stripped and stripped in lookup:
        return lookup[stripped]
    if key.startswith("urinalysis"):
        return "Urinalysis"
    return "Other Tests"


def parse_ref_range(ref_range: str) -> Optional[tuple[Optional[float], Optional[float]]]:
    if not ref_range:
        return None
    s = ref_range.strip()
    m = re.match(r"^[<≤]\s*=?\s*([\d.]+)$", s)
    if m:
        return (None, float(m.group(1)))
    m = re.match(r"^[>≥]\s*=?\s*([\d.]+)$", s)
    if m:
        return (float(m.group(1)), None)
    m = re.match(r"^([\d.]+)\s*[-–—]\s*([\d.]+)$", s)
    if m:
        return (float(m.group(1)), float(m.group(2)))
    return None


def status_for(value_numeric: Optional[float], ref_range: str) -> Optional[str]:
    bounds = parse_ref_range(ref_range)
    if bounds is None or value_numeric is None:
        return None
    low, high = bounds
    if low is not None and value_numeric < low:
        return "Low"
    if high is not None and value_numeric > high:
        return "High"
    return "Normal"


def reading_status(r: dict) -> Optional[str]:
    if isinstance(r.get("value_numeric"), (int, float)) and r.get("ref_range"):
        computed = status_for(r["value_numeric"], r["ref_range"])
        if computed is not None:
            return computed
    flag = (r.get("flag") or "").strip()
    if not flag:
        return None
    if flag.lower() == "normal":
        return "Normal"
    if flag.lower() in ("high", "h"):
        return "High"
    if flag.lower() in ("low", "l"):
        return "Low"
    return "Abnormal"


def is_off_range(status: Optional[str]) -> bool:
    return status in ("High", "Low", "Abnormal")


def trend_arrow(numeric_readings: list[dict]) -> str:
    if len(numeric_readings) < 2:
        return "-"
    delta = numeric_readings[-1]["value_numeric"] - numeric_readings[-2]["value_numeric"]
    if delta == 0:
        return "flat"
    return "up" if delta > 0 else "down"


def describe_trend(readings: list[dict]) -> Optional[str]:
    numeric = [r for r in readings if isinstance(r.get("value_numeric"), (int, float))]
    if len(numeric) < 2:
        return None
    first, last = numeric[0], numeric[-1]
    delta = last["value_numeric"] - first["value_numeric"]
    pct = (abs(delta) / abs(first["value_numeric"]) * 100) if first["value_numeric"] else None
    direction = "increased" if delta > 0 else ("decreased" if delta < 0 else "stayed the same")
    if pct is not None and pct < 3 and direction != "stayed the same":
        direction = "stayed roughly stable"
    unit = first.get("unit") or ""
    span = (
        f"across {len(numeric)} readings from {first['date']} to {last['date']}"
        if len(numeric) > 2
        else f"from {first['date']} to {last['date']}"
    )
    u_suffix = f" {unit}" if unit else ""
    return f"{direction.capitalize()} {span} ({first['value_numeric']:g}{u_suffix} -> {last['value_numeric']:g}{u_suffix})."


def data_backed_conclusion(readings: list[dict]) -> Optional[str]:
    statuses = [reading_status(r) for r in readings]
    evaluable = [s for s in statuses if s is not None]
    if not evaluable:
        return None

    latest = statuses[-1] if statuses[-1] is not None else evaluable[-1]
    n = len(evaluable)
    n_high = sum(1 for s in evaluable if s == "High")
    n_low = sum(1 for s in evaluable if s == "Low")
    n_abn = sum(1 for s in evaluable if s == "Abnormal")
    n_offrange = n_high + n_low + n_abn

    numeric = [r for r in readings if isinstance(r.get("value_numeric"), (int, float))]
    trend_word = None
    if len(numeric) >= 2:
        delta = numeric[-1]["value_numeric"] - numeric[0]["value_numeric"]
        pct = (abs(delta) / abs(numeric[0]["value_numeric"]) * 100) if numeric[0]["value_numeric"] else None
        if pct is not None and pct < 3:
            trend_word = "holding steady"
        elif delta > 0:
            trend_word = "trending upward"
        else:
            trend_word = "trending downward"

    if latest == "Normal":
        if n_offrange == 0:
            headline = f"Within the reference range on all {n} reading{'' if n == 1 else 's'} on file"
        else:
            headline = f"Currently within range, though {n_offrange} of {n} readings on file were flagged out of range"
    elif latest in ("High", "Low"):
        count = n_high if latest == "High" else n_low
        headline = f"Currently {latest} — {count} of {n} readings on file have been {latest}"
    else:
        headline = f"Currently flagged abnormal — {n_abn} of {n} readings on file have been abnormal"

    if trend_word and latest != "Normal":
        headline += ", " + trend_word
    elif trend_word and n_offrange > 0:
        headline += "; " + trend_word + " overall"
    elif n == 1:
        headline += " (only one reading on file so far — no trend yet)"

    return headline + "."


def build_overall_conclusion(by_test: dict[str, list[dict]]) -> dict:
    latest_status = {}
    for test_name, readings in by_test.items():
        readings_sorted = sorted(readings, key=lambda r: r["date"] or "")
        latest = readings_sorted[-1]
        status = reading_status(latest)
        key, stripped = _normalize_test_key(test_name)
        latest_status[key] = status
        if stripped and stripped not in latest_status:
            latest_status[stripped] = status

    major_findings = []
    matched_keys = set()
    for finding in FINDING_GUIDANCE:
        hit = False
        for key, want_status in finding["trigger"].items():
            if latest_status.get(key) == want_status:
                hit = True
                matched_keys.add(key)
        if hit:
            major_findings.append(
                {
                    "key": finding["key"],
                    "title": finding["title"],
                    "steps": finding["steps"],
                    "diet": finding["diet"],
                    "habits": finding["habits"],
                }
            )

    minor_notes = []
    for key, note in MINOR_FINDING_NOTES.items():
        if key in matched_keys:
            continue
        if is_off_range(latest_status.get(key)) and note not in minor_notes:
            minor_notes.append(note)

    general_habits = (
        [
            "Keep testing on the same cadence (e.g. every 3-6 months while anything is out of range) so trends — not single readings — drive decisions.",
            "Prioritize consistent sleep, regular movement, and stress management — all three measurably affect lipids, liver enzymes, and blood sugar.",
            "Bring this summary to appointments so a doctor can see the full trend, not just one panel.",
        ]
        if (major_findings or minor_notes)
        else []
    )

    return {
        "major_findings": major_findings,
        "minor_notes": minor_notes,
        "general_habits": general_habits,
        "disclaimer": (
            "This conclusion is generated from the numbers on file and describes general, "
            "evidence-based lifestyle guidance tied to those findings — it is not a medical "
            "diagnosis or a substitute for professional care. Review these results with a "
            "qualified doctor before making changes to diet, exercise, or medication."
        ),
    }


def build_patient_dashboard(patient_name: str, db_rows: list[dict]) -> dict:
    rows = [
        {
            "id": r["id"],
            "date": r["lab_date"],
            "test_name": r["test_name"],
            "value": r["value"],
            "value_numeric": r["value_numeric"],
            "unit": r["unit"] or "",
            "ref_range": r["ref_range"] or "",
            "flag": r["flag"] or "",
            "source_file": r["source_file"] or "",
        }
        for r in db_rows
    ]

    dates_on_file = sorted({r["date"] for r in rows if r["date"]})
    by_test: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_test[r["test_name"]].append(r)

    tests = []
    flagged_tests = []
    by_category_tests: dict[str, list[dict]] = defaultdict(list)

    for test_name, raw_readings in by_test.items():
        readings = sorted(raw_readings, key=lambda r: r["date"] or "")
        history = []
        for r in readings:
            st = reading_status(r) or "-"
            bounds = parse_ref_range(r["ref_range"])
            history.append(
                {
                    "id": r["id"],
                    "date": r["date"],
                    "value": r["value"],
                    "value_numeric": r["value_numeric"],
                    "unit": r["unit"],
                    "ref_range": r["ref_range"],
                    "ref_low": bounds[0] if bounds else None,
                    "ref_high": bounds[1] if bounds else None,
                    "flag": r["flag"],
                    "status": st,
                    "source_file": r["source_file"],
                }
            )
        latest = history[-1]
        numeric = [h for h in history if isinstance(h["value_numeric"], (int, float))]
        ever_off = any(is_off_range(h["status"]) for h in history)
        desc = find_test_description(test_name)
        cat = categorize_test(test_name)

        entry = {
            "test_name": test_name,
            "category": cat,
            "latest": latest,
            "arrow": trend_arrow(numeric),
            "trend": describe_trend(readings),
            "conclusion": data_backed_conclusion(readings),
            "ever_off_range": ever_off,
            "is_flagged": is_off_range(latest["status"]),
            "has_chart": len(numeric) >= 2,
            "description": desc,
            "history": history,
        }
        tests.append(entry)
        by_category_tests[cat].append(entry)
        if entry["is_flagged"]:
            flagged_tests.append(
                {
                    "test_name": test_name,
                    "category": cat,
                    "status": latest["status"],
                    "value": latest["value"],
                    "unit": latest["unit"],
                    "ref_range": latest["ref_range"],
                    "date": latest["date"],
                    "arrow": entry["arrow"],
                }
            )

    tests.sort(key=lambda t: (STATUS_SORT_ORDER.get(t["latest"]["status"], 4), t["test_name"].lower()))
    flagged_tests.sort(key=lambda t: (STATUS_SORT_ORDER.get(t["status"], 4), t["test_name"].lower()))

    ordered_categories = [c for c in CATEGORY_ORDER if c in by_category_tests]
    ordered_categories += sorted(c for c in by_category_tests if c not in CATEGORY_ORDER)

    panels = []
    for cat in ordered_categories:
        panel_tests = sorted(
            by_category_tests[cat],
            key=lambda t: (not t["is_flagged"], not t["ever_off_range"], t["test_name"].lower()),
        )
        panel_dates = sorted({h["date"] for t in panel_tests for h in t["history"] if h["date"]})
        panels.append(
            {
                "category": cat,
                "test_count": len(panel_tests),
                "flagged_count": sum(1 for t in panel_tests if t["is_flagged"]),
                "ever_off_count": sum(1 for t in panel_tests if t["ever_off_range"]),
                "dates": panel_dates,
                "tests": panel_tests,
            }
        )

    return {
        "patient": patient_name,
        "generated_on": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "lab_dates_on_file": dates_on_file,
        "test_count": len(tests),
        "reading_count": len(rows),
        "flagged_count": len(flagged_tests),
        "flagged_tests": flagged_tests,
        "tests": tests,
        "panels": panels,
        "overall_conclusion": build_overall_conclusion(by_test),
    }


def export_xlsx_bytes(db_rows: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Lab Results"
    headers = [
        "Date",
        "Test Name",
        "Value",
        "Value (Numeric)",
        "Unit",
        "Reference Range",
        "Flag",
        "Source File",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    sorted_rows = sorted(db_rows, key=lambda r: (r["lab_date"] or "", (r["test_name"] or "").lower()))
    for r in sorted_rows:
        ws.append(
            [
                r["lab_date"],
                r["test_name"],
                r["value"],
                r["value_numeric"],
                r["unit"],
                r["ref_range"],
                r["flag"],
                r["source_file"],
            ]
        )
    widths = [12, 28, 12, 16, 10, 18, 10, 30]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
