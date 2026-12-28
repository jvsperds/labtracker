import io
import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-1234567890")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "adminpass123")
    monkeypatch.setenv("ADMIN_DISPLAY_NAME", "Jasper")
    monkeypatch.setenv("SEED_DEMO_DATA", "true")

    # Reload config & db paths for isolated temp dir
    import importlib
    from app import config, db, main

    importlib.reload(config)
    importlib.reload(db)
    importlib.reload(main)

    with TestClient(main.app) as c:
        yield c


def _login(client: TestClient, username: str, password: str) -> str:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["csrf_token"]


def test_health_and_unauthenticated_guard(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/dashboard").status_code == 401
    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is False


def test_login_dashboard_and_csrf_protection(client):
    csrf = _login(client, "admin", "adminpass123")

    dash = client.get("/api/dashboard")
    assert dash.status_code == 200
    data = dash.json()
    assert data["patient"] == "Jasper"
    assert data["test_count"] >= 15
    assert data["flagged_count"] >= 1
    assert len(data["panels"]) >= 4
    assert len(data["overall_conclusion"]["major_findings"]) >= 1

    # Mutation without CSRF header must be rejected
    bad = client.post(
        "/api/labs/commit",
        json={"lab_date": "2026-10-01", "rows": [{"test_name": "HbA1c", "value": "5.2", "value_numeric": 5.2}]},
    )
    assert bad.status_code == 403

    # Mutation with valid CSRF succeeds
    ok = client.post(
        "/api/labs/commit",
        headers={"X-CSRF-Token": csrf},
        json={
            "lab_date": "2026-10-01",
            "source_file": "Manual Test",
            "rows": [
                {
                    "test_name": "HbA1c",
                    "value": "5.2",
                    "value_numeric": 5.2,
                    "unit": "%",
                    "ref_range": "<5.7",
                    "flag": "Normal",
                }
            ],
        },
    )
    assert ok.status_code == 200
    assert ok.json()["added"] == 1


def test_user_registration_and_data_isolation(client):
    admin_csrf = _login(client, "admin", "adminpass123")

    # Admin creates a second registered user
    res = client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": admin_csrf},
        json={
            "username": "mom",
            "display_name": "Mom",
            "password": "mompassword123",
            "is_admin": False,
        },
    )
    assert res.status_code == 201

    # Logout admin and sign in as mom
    client.post("/api/auth/logout")
    mom_csrf = _login(client, "mom", "mompassword123")

    # Mom sees zero of admin's seeded data
    dash = client.get("/api/dashboard").json()
    assert dash["patient"] == "Mom"
    assert dash["test_count"] == 0

    # Mom cannot access admin endpoints
    assert client.get("/api/admin/users").status_code == 403

    # Mom uploads a lab-tracker compatible .xlsx workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Test Name", "Value", "Value (Numeric)", "Unit", "Reference Range", "Flag", "Source File"])
    ws.append(["2026-06-01", "Total Cholesterol", "215", 215, "mg/dL", "<200", "High", "panel.pdf"])
    ws.append(["2026-09-01", "Total Cholesterol", "192", 192, "mg/dL", "<200", "Normal", "panel2.pdf"])
    buf = io.BytesIO()
    wb.save(buf)

    parsed = client.post(
        "/api/labs/parse",
        headers={"X-CSRF-Token": mom_csrf},
        files={"file": ("Mom_Lab_Database.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert parsed.status_code == 200, parsed.text
    pjson = parsed.json()
    assert len(pjson["rows"]) == 2

    commit = client.post(
        "/api/labs/commit",
        headers={"X-CSRF-Token": mom_csrf},
        json={
            "lab_date": pjson["detected_date"],
            "source_file": pjson["filename"],
            "staging_id": pjson["staging_id"],
            "rows": pjson["rows"],
        },
    )
    assert commit.status_code == 200
    assert commit.json()["added"] == 2

    dash2 = client.get("/api/dashboard").json()
    assert dash2["test_count"] == 1
    assert dash2["flagged_count"] == 0
    assert dash2["tests"][0]["ever_off_range"] is True
    assert dash2["tests"][0]["arrow"] == "down"

    # Exports work
    assert client.get("/api/export/xlsx").status_code == 200
    assert client.get("/api/export/json").status_code == 200

    # Long qualitative radiology/ECG impressions (>120 chars) must commit cleanly
    long_impression = "Normal sinus rhythm; no acute ST-T wave changes; " * 4
    res_long = client.post(
        "/api/labs/commit",
        headers={"X-CSRF-Token": mom_csrf},
        json={
            "lab_date": "2026-09-01",
            "source_file": "ecg.pdf",
            "rows": [
                {
                    "test_name": "ECG",
                    "value": long_impression.strip(),
                    "value_numeric": None,
                    "unit": "",
                    "ref_range": "",
                    "flag": "Normal",
                }
            ],
        },
    )
    assert res_long.status_code == 200, res_long.text


def test_pdf_text_heuristic_parser():
    from app.parser import parse_lab_text

    sample = """
    DIAGNOSTIC LABORATORY REPORT
    LAB ID: D7250822014
    Collection Date: 2026-08-15
    Test Name                 Result   Unit     Reference Range     SI Result   SI Unit   SI Ref
    FBS                       98       mg/dL    70-99               5.44        mmol/L    3.89-5.50
    Cholesterol, Total        218 H    mg/dL    <200                5.64 H      mmol/L    <5.18
    LDL-C                     135 H    mg/dL    <100                3.49 H      mmol/L    <2.59
    HDL-C                     54       mg/dL    >40                 1.40        mmol/L    >1.04
    SGPT                      46 H     U/L      10-40               0.77 H      ukat/L    0.17-0.67
    Serum Creatinine          0.92     mg/dL    0.70-1.30           81.3        umol/L    61.9-114.9
    BUA                       7.5 H    mg/dL    3.5-7.2

    COMPLETE BLOOD COUNT
    RBC                       5.1      x10^12/L 4.5-5.9
    WBC                       6.4      x10^9/L  4.5-11.0

    URINALYSIS
    Color                     Yellow
    Appearance                Clear
    Glucose                   Negative          Negative
    RBC                       0-2      /HPF     0-2
    WBC                       1-3      /HPF     0-5
    """
    parsed = parse_lab_text(sample)
    assert parsed["detected_date"] == "2026-08-15"
    assert parsed["lab_order_id"] == "D7250822014"
    by_name = {r["test_name"]: r for r in parsed["rows"]}

    # Canonical names + Conventional units preferred over SI
    assert by_name["Glucose (Fasting)"]["value_numeric"] == 98.0
    assert by_name["Glucose (Fasting)"]["unit"] == "mg/dL"
    assert by_name["Total Cholesterol"]["value_numeric"] == 218.0
    assert by_name["Total Cholesterol"]["flag"] == "High"
    assert by_name["LDL Cholesterol"]["value_numeric"] == 135.0
    assert by_name["HDL Cholesterol"]["flag"] == "Normal"
    assert by_name["ALT (SGPT)"]["category"] == "Liver Function"
    assert by_name["Creatinine"]["value_numeric"] == 0.92
    assert by_name["Uric Acid (BUA)"]["flag"] == "High"

    # Blood vs. Urine disambiguation + qualitative results
    assert "RBC Count (Blood)" in by_name
    assert "WBC Count (Blood)" in by_name
    assert by_name["Urinalysis - Color"]["value"] == "Yellow"
    assert by_name["Urinalysis - Glucose"]["value"] == "Negative"
    assert by_name["Urinalysis - RBC Count (Urine)"]["value"] == "0-2"
    assert by_name["Urinalysis - RBC Count (Urine)"]["value_numeric"] is None


def test_tsv_ocr_layout_reconstruction():
    from app.parser import parse_lab_text, reconstruct_layout_from_tsv

    # Simulated Tesseract TSV word bounding boxes for two aligned table rows
    tsv = {
        "text": [
            "Total", "Cholesterol", "218", "H", "mg/dL", "<200",
            "ALT", "(SGPT)", "46", "H", "U/L", "10-40",
        ],
        "left": [40, 110, 420, 470, 540, 660, 40, 95, 420, 460, 540, 660],
        "top": [100, 102, 101, 100, 101, 100, 145, 146, 145, 145, 146, 145],
        "width": [60, 120, 40, 18, 68, 55, 45, 75, 28, 18, 42, 65],
        "height": [20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20],
        "conf": [96, 95, 97, 94, 93, 95, 96, 94, 98, 95, 92, 96],
    }
    layout_text, avg_conf = reconstruct_layout_from_tsv(tsv)
    assert avg_conf > 90
    parsed = parse_lab_text(layout_text)
    by_name = {r["test_name"]: r for r in parsed["rows"]}
    assert by_name["Total Cholesterol"]["value_numeric"] == 218.0
    assert by_name["Total Cholesterol"]["flag"] == "High"
    assert by_name["ALT (SGPT)"]["value_numeric"] == 46.0
    assert by_name["ALT (SGPT)"]["flag"] == "High"

