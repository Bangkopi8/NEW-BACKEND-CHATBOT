import os
from typing import List, Optional
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from openai import OpenAI

# --- Config ---
MODEL_NAME = os.getenv("MODEL", "gpt-4o-mini")
MAX_QA = int(os.getenv("MAX_QA_BEFORE_CONTACT", "10"))
CONTACT_URL = "https://planville.de/kontakt"

# --- Load System Prompt ---
import pathlib
_prompt_file = pathlib.Path(__file__).parent / "prompts" / "system_prompt_de_en.md"
try:
    SYSTEM_PROMPT_PLANVILLE = _prompt_file.read_text(encoding="utf-8")
except Exception:
    SYSTEM_PROMPT_PLANVILLE = "SYSTEM: Planville Assistant"

# --- Optional RAG helpers (best effort) ---
def _safe_query_index(q: str) -> List[str]:
    try:
        from rag_engine import query_index  # type: ignore
        docs = query_index(q)
        if isinstance(docs, list):
            return [str(d) for d in docs]
    except Exception:
        pass
    return []

def _safe_scrape_fallback(q: str) -> List[str]:
    try:
        from rag_engine import get_scraped_context  # type: ignore
        docs = get_scraped_context(q)
        if isinstance(docs, list):
            return [str(d) for d in docs]
    except Exception:
        pass
    return []

# --- Header helper ---
def _build_header_line(lang: Optional[str] = None, qa_turn: Optional[int] = None,
                       product: Optional[str] = None, owner: Optional[str] = None,
                       zip_code: Optional[str] = None, property_type: Optional[str] = None,
                       roof: Optional[str] = None, area: Optional[str] = None,
                       consumption: Optional[str] = None, timeline: Optional[str] = None,
                       orientation: Optional[str] = None, shading: Optional[str] = None) -> str:
    parts = []
    if lang in ("de", "en"):
        parts.append(f"[LANG={lang}]")
    if isinstance(qa_turn, int):
        parts.append(f"[QA_TURN={qa_turn}]")
    if product: parts.append(f"[PRODUCT={product}]")
    if owner: parts.append(f"[OWNER={owner}]")
    if zip_code: parts.append(f"[ZIP={zip_code}]")
    if property_type: parts.append(f"[PROPERTY={property_type}]")
    if roof or area:
        r = roof if roof else "unknown"
        a = f";AREA={area}" if area else ""
        parts.append(f"[ROOF={r}{a}]")
    if consumption: parts.append(f"[CONSUMPTION={consumption}]")
    if timeline: parts.append(f"[TIMELINE={timeline}]")
    if orientation: parts.append(f"[ORIENTATION={orientation}]")
    if shading: parts.append(f"[SHADING={shading}]")
    return " ".join(parts)

# --- Schemas ---
class ChatRequest(BaseModel):
    message: str
    lang: Optional[str] = "de"   # 'de' or 'en'
    # qa_turn may also be sent; we'll parse it from the raw body for safety

app = FastAPI()

# CORS (allow FE origin)
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_ORIGIN] if FRONTEND_ORIGIN != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))


class LeadPayload(BaseModel):
    slots: dict
    contact: dict
    meta: dict | None = None

@app.post("/lead/submit")
async def lead_submit(payload: LeadPayload):
    # Best-effort logging; here you'd forward to CRM if desired
    try:
        name = payload.contact.get("name")
        email = payload.contact.get("email")
        consent = bool(payload.contact.get("consent"))
        # Minimal validation
        if not name or not email or not consent:
            return {"ok": False, "error": "Missing name/email/consent"}
    except Exception:
        return {"ok": False, "error": "Invalid payload format"}
    return {"ok": True}

@app.get("/healthz")
def healthz():
    return {"ok": True, "model": MODEL_NAME, "max_turns": MAX_QA}

@app.post("/chat")
async def chat(req: Request, body: ChatRequest):
    # parse qa_turn if provided
    qa_turn = None
    try:
        raw = await req.body()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        qa_turn = data.get("qa_turn")
    except Exception:
        qa_turn = None

    # RAG context (best effort)
    context_docs = _safe_query_index(body.message)
    if not context_docs:
        context_docs = _safe_scrape_fallback(body.message)
    context_text = "\n".join(context_docs) if context_docs else ""

    # Build messages
    header_line = _build_header_line(body.lang, qa_turn)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT_PLANVILLE},
        {"role": "system", "content": header_line} if header_line else None,
        {"role": "system", "content": f"CONTEXT (trusted):\n{context_text}"} if context_text else None,
        {"role": "user", "content": body.message}
    ]
    messages = [m for m in messages if m]

    # Call OpenAI
    completion = client.chat.completions.create(
        model=MODEL_NAME,
        temperature=0,
        messages=messages
    )
    reply = completion.choices[0].message.content.strip()

    if not reply:
        reply = ("Dazu habe ich keine gesicherte Information. "
                 "Ich kann dich gerne mit unserem Team verbinden: https://planville.de/kontakt.")

    return {"reply": reply}
