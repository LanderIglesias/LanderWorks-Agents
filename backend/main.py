import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from twilio.request_validator import RequestValidator

from backend.agents.lead_capture_agent.tenant_cors import ScaffoldTenantCORSMiddleware
from backend.agents.pdf_translator_v2.router import router as pdf_translator_v2_router

from .agents.bi_agent.api import router as bi_agent_router
from .agents.dental_agent.agent import respond, route_message
from .agents.dental_agent.config import settings
from .agents.dental_agent.metrics import snapshot
from .agents.dental_agent.notify import send_handoff_email
from .agents.dental_agent.rag import ingest_markdown
from .agents.dental_agent.schemas import ChatIn
from .agents.dental_agent.store import (
    close_handoff,
    get_state,
    list_handoffs,
    mark_message_processed,
)
from .agents.dental_agent.tools import _cfg, _norm_q, validate_config
from .agents.dental_agent.twilio_worker import process_twilio_message

try:
    from .agents.doc_intel_agent.api import router as doc_intel_router
    from .agents.doc_intel_agent.database import init_db as init_doc_intel_db

    DOC_INTEL_AVAILABLE = True
except Exception as e:
    print(f"[DOC_INTEL] No disponible: {e}")
    DOC_INTEL_AVAILABLE = False

try:
    from .agents.tech_debt_agent.api import router as tech_debt_router
    from .agents.tech_debt_agent.api import (
        setup_rate_limiting as _setup_tech_debt_rate_limiting,
    )
    from .agents.tech_debt_agent.fix.api import fix_router as tech_debt_fix_router

    TECH_DEBT_AGENT_AVAILABLE = True
except Exception as e:
    print(f"[TECH_DEBT_AGENT] No disponible: {e}")
    TECH_DEBT_AGENT_AVAILABLE = False

try:
    from .agents.job_matcher.api import router as job_matcher_router

    JOB_MATCHER_AVAILABLE = True
except Exception as e:
    print(f"[JOB_MATCHER] No disponible: {e}")
    JOB_MATCHER_AVAILABLE = False
from .agents.lead_capture_agent.api import router as lead_capture_agent_router
from .agents.rag_pdf_agent.api import router as rag_pdf_router

try:
    from .agents.meeting_intel_agent.api import router as meeting_intel_router

    MEETING_INTEL_AVAILABLE = True
except Exception as e:
    print(f"[MEETING_INTEL] No disponible: {e}")
    MEETING_INTEL_AVAILABLE = False

try:
    from .agents.expense_tracker.api import router as expense_tracker_router
    from .agents.expense_tracker.database import init_db as init_expense_tracker_db

    EXPENSE_TRACKER_AVAILABLE = True
except Exception as e:
    print(f"[EXPENSE_TRACKER] No disponible: {e}")
    EXPENSE_TRACKER_AVAILABLE = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        n = ingest_markdown()
        print(f"[RAG] Ingeridas {n} secciones")
    except Exception as e:
        print("[RAG] fallo de ingesta:", e)

    try:
        errs = validate_config()
        if errs:
            print("[CONFIG] Errores de configuración:")
            for e in errs:
                print(" -", e)
        else:
            print("[CONFIG] clinic_config.yaml OK")
    except Exception as e:
        print("[CONFIG] fallo validando config:", e)

    if DOC_INTEL_AVAILABLE:
        try:
            init_doc_intel_db()
            print("[DOC_INTEL] Base de datos inicializada")
        except Exception as e:
            print(f"[DOC_INTEL] fallo al inicializar BD: {e}")

    if EXPENSE_TRACKER_AVAILABLE:
        try:
            init_expense_tracker_db()
            print("[EXPENSE_TRACKER] Base de datos inicializada")
        except Exception as e:
            print(f"[EXPENSE_TRACKER] fallo al inicializar BD: {e}")

    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(ScaffoldTenantCORSMiddleware)
app.include_router(lead_capture_agent_router)
app.include_router(rag_pdf_router)
app.include_router(pdf_translator_v2_router)
app.include_router(bi_agent_router)
if JOB_MATCHER_AVAILABLE:
    app.include_router(job_matcher_router)
if TECH_DEBT_AGENT_AVAILABLE:
    app.include_router(tech_debt_router)
    app.include_router(tech_debt_fix_router)  # 404 salvo con TECH_DEBT_FIX_ENABLED=1
    _setup_tech_debt_rate_limiting(app)
if MEETING_INTEL_AVAILABLE:
    app.include_router(meeting_intel_router)
if DOC_INTEL_AVAILABLE:
    app.include_router(doc_intel_router)
if EXPENSE_TRACKER_AVAILABLE:
    app.include_router(expense_tracker_router)
    from .agents.expense_tracker.api import mount_static as _mount_expense_tracker_static
    from .agents.expense_tracker.api import (
        setup_rate_limiting as _setup_expense_tracker_rate_limiting,
    )

    _mount_expense_tracker_static(app)
    _setup_expense_tracker_rate_limiting(app)


@app.post("/chat")
def chat(inp: ChatIn):
    print("DEBUG ChatIn:", inp.model_dump())
    reply, sources = respond(inp.user, sender=inp.sender)
    print("DEBUG respond:", reply, sources, type(sources))
    return {"reply": reply, "sources": sources}


def _validate_twilio(request: Request, form: dict) -> bool:
    """
    Valida que el POST viene de Twilio.
    - Si TWILIO_VALIDATE_SIGNATURE=False => no valida (tests/dev).
    - Si True => requiere token + signature válida.
    """
    if not getattr(settings, "TWILIO_VALIDATE_SIGNATURE", True):
        return True

    token = (getattr(settings, "TWILIO_AUTH_TOKEN", "") or "").strip()
    if not token:
        return False  # si quieres obligar en prod: sin token, no aceptes

    sig = request.headers.get("X-Twilio-Signature", "")
    if not sig:
        return False

    url = str(request.url)
    validator = RequestValidator(token)
    return validator.validate(url, form, sig)


@app.post("/webhook/twilio")
async def twilio_webhook(request: Request, background_tasks: BackgroundTasks):
    form = await request.form()

    # Idempotencia: Twilio puede reintentar el mismo inbound.
    message_sid = str(form.get("MessageSid", "")).strip()
    if message_sid and not mark_message_processed(message_sid):
        return Response(status_code=200)

    # (opcional pero recomendado)
    if not _validate_twilio(request, dict(form)):
        return Response(status_code=403)

    background_tasks.add_task(
        process_twilio_message,
        dict(form),
    )

    return Response(status_code=200)


@app.get("/admin/metrics")
def metrics():
    return snapshot()


@app.get("/", include_in_schema=False)
def root():
    return HTMLResponse('<h3>Dental Agent</h3><p><a href="/docs">/docs</a></p>')


@app.get("/admin/handoffs")
def admin_handoffs(status: str = "open", limit: int = 20):
    return {"handoffs": list_handoffs(limit=limit, status=status)}


@app.post("/admin/handoffs/{handoff_id}/close")
def admin_close_handoff(handoff_id: int):
    ok = close_handoff(handoff_id)
    return {"ok": ok, "id": handoff_id}


@app.post("/admin/reindex")
def reindex():
    md_path = Path(__file__).resolve().parent / "data" / "dental_faq.md"
    n = ingest_markdown(str(md_path))
    return {"ok": True, "chunks": n, "source": str(md_path)}


@app.get("/admin/config")
def show_config():
    c = _cfg().copy()
    c["address"] = c.get("address", "")
    return {"address": c.get("address"), "map_url": c.get("map_url")}


def _flatten_routes(routes, prefix: str = ""):
    """`app.routes` ya no expone directamente las rutas de los routers
    montados vía `include_router()` -- FastAPI las envuelve en un objeto
    `_IncludedRouter` (`fastapi/routing.py`) sin atributo `.path` propio,
    así que `getattr(r, "path", "")` las devolvía todas vacías. Esto
    dejaba `/admin/routes` reportando solo las rutas declaradas
    directamente en `app` (`/chat`, `/admin/...`, etc.) y NINGUNA de
    bi_agent, rag_pdf_agent, pdf_translator_v2, meeting_intel_agent,
    tech_debt_agent, job_matcher, doc_intel_agent ni expense_tracker --
    un hallazgo real, no teórico: se detectó porque el Hub Personal de
    Agentes usa este endpoint para confirmar qué agentes están
    realmente disponibles, y todos aparecían como ausentes aunque
    respondían bien de verdad. Se recurre a `.original_router.routes`
    para los envoltorios sin `.path`.

    El prefijo del propio `include_router(..., prefix=...)` vive en
    `.include_context.prefix`, NO ya aplicado a las rutas anidadas --
    hallazgo real de la revisión de código: la primera versión de este
    fix asumía que sí, y solo no se notó porque ninguna llamada actual a
    `include_router` en este archivo usa `prefix=`. Se acumula
    explícitamente aquí para que un `include_router` futuro con
    `prefix=` no produzca rutas fantasma (que 404 de verdad) en la
    respuesta. Sin riesgo de recursión infinita: FastAPI ya rechaza en
    `include_router` un router que se incluya a sí mismo
    (`assert not router._contains_router(self)`)."""
    for r in routes:
        path = getattr(r, "path", None)
        if path is not None:
            yield {
                "path": prefix + path,
                "methods": sorted(list(getattr(r, "methods", []) or [])),
            }
            continue
        original_router = getattr(r, "original_router", None)
        nested_prefix = prefix + getattr(getattr(r, "include_context", None), "prefix", "")
        nested_routes = getattr(
            original_router if original_router is not None else r, "routes", None
        )
        if nested_routes:
            yield from _flatten_routes(nested_routes, nested_prefix)


@app.get("/admin/routes")
def admin_routes():
    return sorted(_flatten_routes(app.routes), key=lambda x: x["path"])


@app.post("/admin/test-email")
def admin_test_email():
    subject = "[TEST] Dental Agent – Email OK"
    body = (
        "Este es un email de prueba del Dental Agent.\n\n"
        "Si estás leyendo esto, el envío SMTP funciona correctamente."
    )

    ok = send_handoff_email(subject, body)

    return {"ok": ok}


@app.post("/admin/reset/{sender_id}")
def admin_reset(sender_id: str, x_admin_token: str = Header(default="")):
    if x_admin_token != (getattr(settings, "ADMIN_TOKEN", "") or ""):
        return Response("Forbidden", status_code=403)
    from .agents.dental_agent.store import reset_state

    reset_state(sender_id)
    return {"ok": True, "sender": sender_id}


@app.get("/admin/debug-route")
def debug_route(q: str):
    sender = "debug"
    st = get_state(sender)  # importa get_state arriba si no lo tienes
    decision = route_message(sender, q, st)

    return JSONResponse(
        {
            "raw": q,
            "norm": _norm_q(q) if "_norm_q" in globals() else None,
            "decision": {
                "name": decision.name,
                "reason": decision.reason,
                "faq_keys": getattr(decision, "faq_keys", None),
            },
            "render_commit": os.getenv("RENDER_GIT_COMMIT"),
        }
    )


@app.get("/scaffold-agent/health")
def scaffold_health():
    return {"ok": True}
