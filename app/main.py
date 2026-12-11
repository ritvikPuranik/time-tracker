from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from app import repository
from app.auth import (
    COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_token,
    verify_password,
    verify_session_token,
)
from app.config import Settings, get_settings
from app.schemas import (
    AuthStatusOut,
    LoginRequest,
    ManualEntryRequest,
    NoteOut,
    NoteUpdateRequest,
    PeriodType,
    ProjectOut,
    StartTimerRequest,
    StopTimerRequest,
    SummaryOut,
    TimeEntryOut,
    UpdateEntryRequest,
)

STATIC_DIR = Path(__file__).parent / "static"

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect width="128" height="128" rx="28" fill="#e8631a"/>
  <circle cx="64" cy="68" r="36" fill="none" stroke="#f4f1eb" stroke-width="9"/>
  <path d="M52 24h24" stroke="#f4f1eb" stroke-width="9" stroke-linecap="round"/>
  <path d="M64 46v22l15 10" fill="none" stroke="#f4f1eb" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    app = FastAPI(title="Time Tracker")

    def _is_authenticated(request: Request) -> bool:
        if not cfg.app_password:
            return True
        token = request.cookies.get(COOKIE_NAME)
        if verify_session_token(token, cfg.app_password):
            return True
        header_pass = request.headers.get("X-Passcode")
        if header_pass and verify_password(header_pass, cfg.app_password):
            return True
        return False

    def require_auth(request: Request) -> None:
        if not _is_authenticated(request):
            raise HTTPException(status_code=401, detail="Passcode required")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/icon.svg", include_in_schema=False)
    def icon():
        return Response(content=ICON_SVG, media_type="image/svg+xml")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return JSONResponse(
            content={
                "name": "Time Tracker",
                "short_name": "Time",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#ece8e1",
                "theme_color": "#e8631a",
                "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
            },
            media_type="application/manifest+json",
        )

    @app.get("/api/health")
    def health():
        return {"status": "ok", "db_configured": bool(cfg.database_url)}

    @app.get("/api/auth/status", response_model=AuthStatusOut)
    def auth_status(request: Request):
        return {
            "auth_required": bool(cfg.app_password),
            "authenticated": _is_authenticated(request),
        }

    @app.post("/api/auth/login", response_model=AuthStatusOut)
    def login(payload: LoginRequest, response: Response):
        if cfg.app_password and not verify_password(payload.password, cfg.app_password):
            raise HTTPException(status_code=401, detail="Incorrect passcode")
        if cfg.app_password:
            token = create_session_token(cfg.app_password)
            response.set_cookie(
                key=COOKIE_NAME,
                value=token,
                max_age=SESSION_TTL_SECONDS,
                httponly=True,
                samesite="lax",
                secure=cfg.cookie_secure,
                path="/",
            )
        return {"auth_required": bool(cfg.app_password), "authenticated": True}

    @app.post("/api/auth/logout", response_model=AuthStatusOut)
    def logout(response: Response):
        response.delete_cookie(key=COOKIE_NAME, path="/")
        return {"auth_required": bool(cfg.app_password), "authenticated": not bool(cfg.app_password)}

    @app.get("/api/projects", response_model=list[ProjectOut], dependencies=[Depends(require_auth)])
    def get_projects():
        return repository.list_projects(cfg)

    @app.get("/api/timer/active", response_model=TimeEntryOut | None, dependencies=[Depends(require_auth)])
    def get_active_timer():
        return repository.get_active_timer(cfg)

    @app.post("/api/timer/start", response_model=TimeEntryOut, dependencies=[Depends(require_auth)])
    def start_timer(payload: StartTimerRequest):
        try:
            return repository.start_timer(
                project_slug=payload.project,
                description=payload.description,
                stop_active=payload.stop_active,
                settings=cfg,
            )
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except repository.ConflictError as exc:
            raise HTTPException(
                status_code=409,
                detail={"message": str(exc), "active_entry": exc.active_entry},
            ) from exc

    @app.post("/api/timer/pause", response_model=TimeEntryOut, dependencies=[Depends(require_auth)])
    def pause_timer():
        try:
            return repository.pause_timer(cfg)
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/timer/resume", response_model=TimeEntryOut, dependencies=[Depends(require_auth)])
    def resume_timer():
        try:
            return repository.resume_timer(cfg)
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/timer/stop", response_model=TimeEntryOut, dependencies=[Depends(require_auth)])
    def stop_timer(payload: StopTimerRequest | None = None):
        desc = payload.description if payload is not None else None
        try:
            return repository.stop_timer(description=desc, settings=cfg)
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/timer/active", response_model=TimeEntryOut, dependencies=[Depends(require_auth)])
    def discard_timer():
        try:
            return repository.discard_timer(cfg)
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/entries", response_model=list[TimeEntryOut], dependencies=[Depends(require_auth)])
    def list_entries(
        period: PeriodType = Query(default="today"),
        project: str | None = Query(default=None),
        search: str | None = Query(default=None),
        start_utc: datetime | None = Query(default=None),
        end_utc: datetime | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=1000),
    ):
        return repository.list_entries(
            period=period,
            project_slug=project,
            search=search,
            start_utc=start_utc,
            end_utc=end_utc,
            limit=limit,
            settings=cfg,
        )

    @app.post("/api/entries/manual", response_model=TimeEntryOut, dependencies=[Depends(require_auth)])
    def create_manual_entry(payload: ManualEntryRequest):
        try:
            return repository.create_manual_entry(
                project_slug=payload.project,
                duration_minutes=payload.duration_minutes,
                description=payload.description,
                ended_at=payload.ended_at,
                settings=cfg,
            )
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.patch("/api/entries/{entry_id}", response_model=TimeEntryOut, dependencies=[Depends(require_auth)])
    def update_entry(entry_id: int, payload: UpdateEntryRequest):
        try:
            return repository.update_entry(
                entry_id=entry_id,
                project_slug=payload.project,
                description=payload.description,
                duration_seconds=payload.duration_seconds,
                settings=cfg,
            )
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except repository.ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/entries/{entry_id}", status_code=204, dependencies=[Depends(require_auth)])
    def delete_entry(entry_id: int):
        try:
            repository.delete_entry(entry_id, settings=cfg)
        except repository.NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(status_code=204)

    @app.get("/api/summary", response_model=SummaryOut, dependencies=[Depends(require_auth)])
    def get_summary(
        period: PeriodType = Query(default="today"),
        start_utc: datetime | None = Query(default=None),
        end_utc: datetime | None = Query(default=None),
    ):
        return repository.get_summary(
            period=period,
            start_utc=start_utc,
            end_utc=end_utc,
            settings=cfg,
        )

    @app.get("/api/notes", response_model=list[NoteOut], dependencies=[Depends(require_auth)])
    def list_notes(
        before: date,
        start: date | None = None,
        limit: int = Query(default=14, ge=1, le=60),
    ):
        return repository.list_notes(before, start=start, limit=limit, settings=cfg)

    @app.get("/api/notes/{note_date}", response_model=NoteOut, dependencies=[Depends(require_auth)])
    def get_note(note_date: date):
        return repository.get_note(note_date, settings=cfg)

    @app.put("/api/notes/{note_date}", response_model=NoteOut, dependencies=[Depends(require_auth)])
    def save_note(note_date: date, payload: NoteUpdateRequest):
        return repository.save_note(note_date, payload.content, settings=cfg)

    return app


app = create_app()
