import re
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import auth, config
from app.analysis import build_patient_dashboard, export_xlsx_bytes
from app.db import get_db, init_db, upsert_lab_rows
from app.parser import extract_image, extract_pdf, parse_json_import, parse_xlsx_database

STATIC_DIR = Path(__file__).resolve().parent / "static"
STAGING_DIR = config.DATA_DIR / "staging"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(title="LabTracker", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


# --- Pydantic Schemas ---


class LoginPayload(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordPayload(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class CreateUserPayload(BaseModel):
    username: str = Field(min_length=2, max_length=48, pattern=r"^[a-zA-Z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=256)
    is_admin: bool = False


class UpdateUserPayload(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    is_active: Optional[bool] = None
    is_admin: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=8, max_length=256)


class LabRowInput(BaseModel):
    date: Optional[str] = None
    test_name: str = Field(min_length=1, max_length=250)
    value: str = Field(min_length=1, max_length=2000)
    value_numeric: Optional[float] = None
    unit: str = ""
    ref_range: str = ""
    flag: str = ""


class CommitLabsPayload(BaseModel):
    lab_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_file: str = ""
    lab_order_id: str = ""
    staging_id: Optional[str] = None
    rows: list[LabRowInput] = Field(min_length=1)


# --- Health ---


@app.get("/api/health")
def health():
    import shutil
    return {
        "status": "ok",
        "extraction_tools": {
            "pdftotext": bool(shutil.which("pdftotext")),
            "pdftoppm": bool(shutil.which("pdftoppm")),
            "tesseract": bool(shutil.which("tesseract")),
            "qpdf": bool(shutil.which("qpdf")),
        },
    }


# --- Auth ---


@app.get("/api/auth/me")
def auth_me(request: Request):
    user = auth.get_session_user(request)
    if not user:
        return {"authenticated": False, "allow_registration": config.ALLOW_REGISTRATION}
    return {
        "authenticated": True,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "is_admin": bool(user["is_admin"]),
        },
        "csrf_token": user["csrf_token"],
    }


@app.post("/api/auth/login")
def auth_login(payload: LoginPayload, request: Request, response: Response):
    client_ip = request.client.host if request.client else "unknown"
    auth.check_login_rate_limit(client_ip)

    username = payload.username.strip().lower()
    with get_db() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ? AND is_active = 1",
            (username,),
        ).fetchone()
        if not user or not auth.verify_password(payload.password, user["password_hash"]):
            auth.record_failed_login(client_ip)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password.",
            )
        auth.clear_failed_logins(client_ip)
        raw_token, csrf_token = auth.create_session(conn, user["id"])

    auth.set_session_cookie(response, raw_token)
    return {
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "is_admin": bool(user["is_admin"]),
        },
        "csrf_token": csrf_token,
    }


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    raw_token = request.cookies.get(config.SESSION_COOKIE_NAME)
    if raw_token:
        digest = auth._token_digest(raw_token)
        with get_db() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
            conn.commit()
    auth.clear_session_cookie(response)
    return {"ok": True}


@app.post("/api/auth/change-password")
def change_password(payload: ChangePasswordPayload, user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not row or not auth.verify_password(payload.current_password, row["password_hash"]):
            raise HTTPException(status_code=400, detail="Current password is incorrect.")
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (auth.hash_password(payload.new_password), user["id"]),
        )
        conn.commit()
    return {"ok": True}


# --- Admin Users ---


@app.get("/api/admin/users")
def list_users(_admin: dict = Depends(auth.require_admin)):
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.display_name, u.is_admin, u.is_active, u.created_at,
                   COUNT(l.id) AS reading_count
            FROM users u
            LEFT JOIN lab_results l ON l.user_id = u.id
            GROUP BY u.id
            ORDER BY u.id ASC
            """
        ).fetchall()
    return {
        "users": [
            {
                "id": r["id"],
                "username": r["username"],
                "display_name": r["display_name"],
                "is_admin": bool(r["is_admin"]),
                "is_active": bool(r["is_active"]),
                "created_at": r["created_at"],
                "reading_count": r["reading_count"],
            }
            for r in rows
        ]
    }


@app.post("/api/admin/users", status_code=201)
def create_user(payload: CreateUserPayload, _admin: dict = Depends(auth.require_admin)):
    username = payload.username.strip().lower()
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        existing = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Username already exists.")
        cur = conn.execute(
            """
            INSERT INTO users (username, display_name, password_hash, is_admin, is_active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (
                username,
                payload.display_name.strip(),
                auth.hash_password(payload.password),
                1 if payload.is_admin else 0,
                now,
            ),
        )
        conn.commit()
        user_id = cur.lastrowid
    return {
        "id": user_id,
        "username": username,
        "display_name": payload.display_name.strip(),
        "is_admin": payload.is_admin,
        "is_active": True,
    }


@app.patch("/api/admin/users/{user_id}")
def update_user(user_id: int, payload: UpdateUserPayload, admin: dict = Depends(auth.require_admin)):
    if user_id == admin["id"] and payload.is_active is False:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account.")
    if user_id == admin["id"] and payload.is_admin is False:
        raise HTTPException(status_code=400, detail="You cannot remove your own admin role.")

    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")
        if payload.display_name is not None:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (payload.display_name.strip(), user_id))
        if payload.is_active is not None:
            conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if payload.is_active else 0, user_id))
            if not payload.is_active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        if payload.is_admin is not None:
            conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (1 if payload.is_admin else 0, user_id))
        if payload.password is not None:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (auth.hash_password(payload.password), user_id),
            )
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()
    return {"ok": True}


@app.delete("/api/admin/users/{user_id}")
def delete_user(user_id: int, admin: dict = Depends(auth.require_admin)):
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")
    with get_db() as conn:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="User not found.")
    return {"ok": True}


# --- Dashboard & Lab Results ---


@app.get("/api/dashboard")
def get_dashboard(user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM lab_results WHERE user_id = ? ORDER BY lab_date ASC, test_name ASC",
            (user["id"],),
        ).fetchall()
    return build_patient_dashboard(user["display_name"], [dict(r) for r in rows])


def _safe_filename(name: str) -> str:
    base = Path(name or "upload").name
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base)[:120] or "upload"


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}


@app.post("/api/labs/parse")
async def parse_uploaded_file(
    file: UploadFile = File(...),
    password: Optional[str] = Form(default=None),
    force_ocr: bool = Form(default=False),
    user: dict = Depends(auth.require_user),
):
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(content) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds maximum allowed size.")

    filename = _safe_filename(file.filename or "lab_report")
    ext = Path(filename).suffix.lower()

    try:
        if ext == ".pdf":
            parsed = extract_pdf(content, password=password or None, force_ocr=force_ocr)
        elif ext in IMAGE_EXTENSIONS:
            parsed = extract_image(content)
        elif ext in (".xlsx", ".xlsm"):
            parsed = parse_xlsx_database(content)
            parsed["file_type"] = "xlsx"
        elif ext == ".json":
            parsed = parse_json_import(content)
            parsed["file_type"] = "json"
        else:
            raise HTTPException(
                status_code=400,
                detail="Unsupported file type. Upload a .pdf, image (.png/.jpg/.webp/.tiff), lab-tracker .xlsx, or .json file.",
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Deterministic duplicate Lab Order ID check
    duplicate_upload = None
    order_id = parsed.get("lab_order_id")
    if order_id:
        with get_db() as conn:
            dup = conn.execute(
                """
                SELECT filename, lab_date, uploaded_at FROM uploads
                WHERE user_id = ? AND lab_order_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (user["id"], order_id),
            ).fetchone()
            if dup:
                duplicate_upload = dict(dup)

    # Stage original file so committing archives it cleanly under /data/uploads/<user_id>/<date>/
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    staging_id = f"{user['id']}_{secrets.token_hex(12)}{ext}"
    (STAGING_DIR / staging_id).write_bytes(content)

    parsed["filename"] = filename
    parsed["staging_id"] = staging_id
    parsed["duplicate_upload"] = duplicate_upload
    return parsed


@app.post("/api/labs/commit")
def commit_labs(payload: CommitLabsPayload, user: dict = Depends(auth.require_user)):
    try:
        datetime.strptime(payload.lab_date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="lab_date must be YYYY-MM-DD.")

    source_file = payload.source_file.strip() or "Manual Entry"
    rows_dicts = [r.model_dump() for r in payload.rows]

    with get_db() as conn:
        added, updated = upsert_lab_rows(
            conn=conn,
            user_id=user["id"],
            lab_date=payload.lab_date,
            rows=rows_dicts,
            source_file=source_file,
        )

        # Archive staged original file if present
        if payload.staging_id and payload.staging_id.startswith(f"{user['id']}_"):
            staged = (STAGING_DIR / Path(payload.staging_id).name).resolve()
            if staged.exists() and staged.parent == STAGING_DIR.resolve():
                dest_dir = config.UPLOADS_DIR / str(user["id"]) / payload.lab_date
                dest_dir.mkdir(parents=True, exist_ok=True)
                safe_name = _safe_filename(source_file)
                dest_path = dest_dir / f"{secrets.token_hex(4)}_{safe_name}"
                dest_path.write_bytes(staged.read_bytes())
                staged.unlink(missing_ok=True)

                conn.execute(
                    """
                    INSERT INTO uploads (user_id, filename, stored_path, lab_date, file_type, lab_order_id, rows_imported, uploaded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user["id"],
                        safe_name,
                        str(dest_path.relative_to(config.DATA_DIR)),
                        payload.lab_date,
                        Path(safe_name).suffix.lower().lstrip(".") or "file",
                        payload.lab_order_id.strip(),
                        added + updated,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                conn.commit()

    return {"ok": True, "added": added, "updated": updated, "lab_date": payload.lab_date}


@app.delete("/api/labs/result/{result_id}")
def delete_lab_result(result_id: int, user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        cur = conn.execute(
            "DELETE FROM lab_results WHERE id = ? AND user_id = ?",
            (result_id, user["id"]),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Reading not found.")
    return {"ok": True}


@app.delete("/api/labs/date/{lab_date}")
def delete_lab_date(lab_date: str, user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        cur = conn.execute(
            "DELETE FROM lab_results WHERE lab_date = ? AND user_id = ?",
            (lab_date, user["id"]),
        )
        conn.commit()
    return {"ok": True, "deleted": cur.rowcount}


# --- Archived Uploads ---


@app.get("/api/uploads")
def list_uploads(user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, filename, lab_date, file_type, rows_imported, uploaded_at
            FROM uploads
            WHERE user_id = ?
            ORDER BY lab_date DESC, id DESC
            """,
            (user["id"],),
        ).fetchall()
    return {"uploads": [dict(r) for r in rows]}


@app.get("/api/uploads/{upload_id}/download")
def download_upload(upload_id: int, user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        row = conn.execute(
            "SELECT filename, stored_path FROM uploads WHERE id = ? AND user_id = ?",
            (upload_id, user["id"]),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Upload not found.")
    full_path = (config.DATA_DIR / row["stored_path"]).resolve()
    if not str(full_path).startswith(str(config.UPLOADS_DIR.resolve())) or not full_path.exists():
        raise HTTPException(status_code=404, detail="Archived file missing on disk.")
    return FileResponse(path=str(full_path), filename=row["filename"])


# --- Exports (compatible with lab-tracker skill) ---


@app.get("/api/export/xlsx")
def export_xlsx(user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM lab_results WHERE user_id = ? ORDER BY lab_date ASC, test_name ASC",
            (user["id"],),
        ).fetchall()
    data = export_xlsx_bytes([dict(r) for r in rows])
    safe_patient = re.sub(r"[^A-Za-z0-9_-]+", "_", user["display_name"]).strip("_") or "Patient"
    return StreamingResponse(
        iter([data]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe_patient}_Lab_Database.xlsx"'},
    )


@app.get("/api/export/json")
def export_json(user: dict = Depends(auth.require_user)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM lab_results WHERE user_id = ? ORDER BY lab_date ASC, test_name ASC",
            (user["id"],),
        ).fetchall()
    summary = build_patient_dashboard(user["display_name"], [dict(r) for r in rows])
    safe_patient = re.sub(r"[^A-Za-z0-9_-]+", "_", user["display_name"]).strip("_") or "Patient"
    return JSONResponse(
        content=summary,
        headers={"Content-Disposition": f'attachment; filename="{safe_patient}_Lab_Summary.json"'},
    )


# --- Static SPA ---

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found.")
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not built.")
    return FileResponse(str(index_path))
