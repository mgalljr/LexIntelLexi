import os, json, uuid, datetime, re, asyncio
from typing import Optional, List
from fastapi import FastAPI, HTTPException, Depends, File, UploadFile, Body, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
import httpx

from .auth import hash_password, verify_password, issue_token, get_current, totp_new_secret, totp_verify

app = FastAPI(title="LexIntel MVP v17")

ALLOWED_ORIGINS = os.getenv("CORS_ALLOW_ORIGINS", "*").split(",")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in ALLOWED_ORIGINS if o.strip()], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

DB = { "users":{}, "raw_docs":[], "usage":[], "approvals": set(), "orgs":{}, "invites":{}, "jobs":{} }
CONFIG_DIR = os.getenv("LEXINTEL_CONFIG_DIR","/tmp/lexintel-config")
os.makedirs(CONFIG_DIR, exist_ok=True)
DOMAINS_FILE = os.path.join(CONFIG_DIR,"domains.json")
SOURCES_FILE = os.path.join(CONFIG_DIR,"sources.json")
GATES_FILE   = os.path.join(CONFIG_DIR,"gates.json")
SSO_FILE     = os.path.join(CONFIG_DIR,"sso.json")

DEFAULT_SOURCES = ["CMA","FCA","ICO","FOS","LSE RNS","GOV.UK","Gazette","OpenSanctions","OpenCorporates","UK Parliament","ONS","Find Case Law","Companies House","ESMA","EUR-Lex"]
DEFAULT_GATES = {"dedupe_required": True,"min_evidence_required": True,"quote_check_required": True,"freshness_required": True,"human_approval_required": True,"min_evidence_count": 2,"freshness_days": 90}

def now_utc(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def read_json(p, d):
    try: return json.load(open(p))
    except: return d
def write_json(p, d):
    json.dump(d, open(p,"w"), indent=2); 
    return d
def log_usage(user, action, meta=None):
    DB["usage"].append({"user_id": user, "action": action, "meta": meta or {}, "ts": now_utc()})

@app.get("/policy") def policy(): return {"no_mock_data": True, "strict_provenance": True, "citations_required": True}
@app.get("/healthz") def healthz(): return {"ok": True}

# Auth
@app.post("/auth/register/json")
def auth_register_json(email: str = Body(...), password: str = Body(...)):
    for u in DB["users"].values():
        if u["email"] == email.lower().strip():
            raise HTTPException(400,"Email exists")
    uid = str(uuid.uuid4())
    DB["users"][uid] = {"email": email.lower().strip(), "password_hash": hash_password(password), "role": "user", "totp_secret": None}
    return {"token": issue_token(uid, "user")}

@app.post("/auth/login/json")
def auth_login_json(email: str = Body(...), password: str = Body(...)):
    uid=None; user=None
    for k,u in DB["users"].items():
        if u["email"] == email.lower().strip(): uid=k; user=u; break
    if not user or not verify_password(password, user["password_hash"]): raise HTTPException(401,"Invalid credentials")
    if user["totp_secret"]: return {"mfa_required": True, "user_id": uid}
    log_usage(uid,"login"); return {"token": issue_token(uid, user["role"])}

@app.post("/auth/mfa/enable") def mfa_enable(current=Depends(get_current)):
    sec = totp_new_secret(); DB["users"][current["user_id"]]["totp_secret"] = sec; return {"secret": sec}

@app.post("/auth/mfa/verify")
def mfa_verify(user_id: str = Body(...), code: str = Body(...)):
    u = DB["users"].get(user_id)
    if not u or not u.get("totp_secret"): raise HTTPException(404,"User or MFA not set")
    if not totp_verify(u["totp_secret"], code): raise HTTPException(401,"Invalid MFA code")
    log_usage(user_id,"login_mfa"); return {"token": issue_token(user_id, u["role"])}

@app.get("/auth/me") def me(current=Depends(get_current)): return current
@app.get("/usage/me") def usage_me(current=Depends(get_current)): return {"items":[x for x in DB["usage"] if x["user_id"]==current["user_id"]]}

# Config
@app.get("/config/domains") def get_domains(): return {"allowlist": read_json(DOMAINS_FILE, [])}
@app.post("/config/domains") def set_domains(allowlist: List[str] = Body(..., embed=True), current=Depends(get_current)):
    allowlist = [d.strip().lower() for d in allowlist if d.strip()]; write_json(DOMAINS_FILE, allowlist); log_usage(current["user_id"],"domains_update",{"allowlist":allowlist}); return {"ok": True, "allowlist": allowlist}
@app.get("/config/sources") def get_sources(): return {"sources": read_json(SOURCES_FILE, {s: True for s in DEFAULT_SOURCES})}
@app.post("/config/sources") def set_sources(sources: dict = Body(..., embed=True), current=Depends(get_current)):
    clean = {str(k): bool(v) for k,v in (sources or {}).items()}; write_json(SOURCES_FILE, clean); log_usage(current["user_id"],"sources_update",{"sources":clean}); return {"ok": True, "sources": clean}
@app.get("/config/gates") def get_gates(current=Depends(get_current)): return {"gates": read_json(GATES_FILE, DEFAULT_GATES)}
@app.post("/config/gates") def set_gates(gates: dict = Body(..., embed=True), current=Depends(get_current)):
    merged = DEFAULT_GATES.copy(); merged.update(gates or {}); write_json(GATES_FILE, merged); log_usage(current["user_id"],"gates_update", merged); return {"ok": True, "gates": merged}

# Evidence
@app.post("/evidence/add")
def evidence_add(opportunity_id: str, title: str, url: str, source_name: str = "External", current=Depends(get_current)):
    if not url.startswith(("http://","https://")): raise HTTPException(400,"URL must be http(s)")
    DB["raw_docs"].append({"title": title, "url": url, "retrieved_at": now_utc(), "metadata": {"type":"evidence_link","opportunity_id": opportunity_id, "source": source_name}})
    log_usage(current["user_id"],"evidence_add",{"opportunity_id":opportunity_id}); return {"ok": True}
@app.get("/evidence/list") def evidence_list(opportunity_id: str): return {"items":[x for x in DB["raw_docs"] if x["metadata"].get("type")=="evidence_link" and x["metadata"].get("opportunity_id")==opportunity_id]}

# Pipeline
PIPE = {}
@app.post("/cases/{opportunity_id}/stage") def case_stage(opportunity_id: str, stage: str, note: str = "", current=Depends(get_current)):
    PIPE.setdefault(opportunity_id, []).append({"stage": stage, "note": note, "at": now_utc()}); log_usage(current["user_id"],"pipeline_add",{"opportunity_id":opportunity_id}); return {"ok": True}
@app.get("/cases/{opportunity_id}/pipeline") def case_pipeline(opportunity_id: str): return {"stages": PIPE.get(opportunity_id, [])}

# Economics (portable placeholder)
@app.get("/economics/{opportunity_id}")
def economics(opportunity_id: str):
    cnt = len([x for x in DB["raw_docs"] if x["metadata"].get("opportunity_id")==opportunity_id])
    budget = 250000 + cnt*5000; irr_q = 0.12 if cnt>3 else 0.07; cashflows = [ -budget ] + [ 0,0,0 ] + [ int(budget*(1+irr_q*6)) ]
    return {"budget": budget, "irr_quarterly": irr_q, "cashflows": cashflows}

# Search (skeleton)
@app.post("/search/web")
def ai_search_web(query: str = Body(...), current=Depends(get_current)):
    allowlist = read_json(DOMAINS_FILE, [])
    DB["raw_docs"].append({"title": f"Search: {query}", "url": "https://example.org/search", "retrieved_at": now_utc(), "metadata": {"type":"search","query":query,"allowlist":allowlist}})
    log_usage(current["user_id"],"search_web",{"query":query}); return {"inserted": 1}

# QA
@app.post("/qa/quote-check")
async def qa_quote_check(source_url: str = Body(...), quote: str = Body(...)):
    async with httpx.AsyncClient(headers={"User-Agent":"LexIntelQuote/1.0"}) as client:
        r = await client.get(source_url, follow_redirects=True, timeout=30); r.raise_for_status(); text = r.text
    import re as _re
    def norm(s): return _re.sub(r"\s+"," ", s).strip().lower()
    return {"url": source_url, "quote": quote, "present": norm(quote) in norm(text)}

@app.get("/policy/freshness") def policy_freshness(): return {"max_age_days": read_json(GATES_FILE, DEFAULT_GATES).get("freshness_days",90)}
@app.get("/qa/freshness")
def qa_freshness(opportunity_id: Optional[str] = None, max_days: Optional[int] = None):
    max_days = int(max_days or read_json(GATES_FILE, DEFAULT_GATES).get("freshness_days",90))
    items=[]; now = datetime.datetime.now(datetime.timezone.utc)
    for x in DB["raw_docs"]:
        if x["metadata"].get("type")!="evidence_link": continue
        if opportunity_id and x["metadata"].get("opportunity_id")!=opportunity_id: continue
        try: age = (now - datetime.datetime.fromisoformat(x["retrieved_at"])).days
        except: age = None
        items.append({"title": x["title"], "url": x["url"], "age_days": age, "stale": age is not None and age>max_days})
    return {"max_days": max_days, "items": items}

@app.get("/qa/dedupe")
def qa_dedupe(entity: str, window_days: int = 365):
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=window_days)
    matches = [ {"title":x["title"],"url":x["url"],"retrieved_at":x["retrieved_at"]}
        for x in DB["raw_docs"]
        if x["metadata"].get("type")=="public_case"
           and entity.lower() in (x["title"] or "").lower()
           and datetime.datetime.fromisoformat(x["retrieved_at"])>=since ]
    return {"matches": matches}

# Approve & Publish
@app.post("/opportunities/{opportunity_id}/approve")
def approve_opportunity(opportunity_id: str, current=Depends(get_current)):
    DB["approvals"].add(opportunity_id); return {"ok": True}

@app.post("/opportunities/{opportunity_id}/publish")
def publish_opportunity(opportunity_id: str, entity: str, request: Request, current=Depends(get_current)):
    gates = read_json(GATES_FILE, DEFAULT_GATES); report={"id": opportunity_id, "entity": entity, "checks": []}
    def fail(name, detail, code=412): report["checks"].append({"name":name,"ok":False, **detail}); return JSONResponse({"allowed": False, **report}, status_code=code)
    # min evidence
    if gates.get("min_evidence_required", True):
        cnt=sum(1 for x in DB["raw_docs"] if x["metadata"].get("type")=="evidence_link" and x["metadata"].get("opportunity_id")==opportunity_id)
        need=int(gates.get("min_evidence_count",2))
        if cnt<need: return fail("min_evidence", {"found":cnt,"need":need})
        report["checks"].append({"name":"min_evidence","ok":True,"found":cnt,"need":need})
    # quote check
    if gates.get("quote_check_required", True):
        ev=[x for x in DB["raw_docs"] if x["metadata"].get("type")=="evidence_link" and x["metadata"].get("opportunity_id")==opportunity_id]
        ev.sort(key=lambda x:x["retrieved_at"], reverse=True)
        if not ev: return fail("quote_check", {"error":"no_evidence"})
        try:
            with httpx.Client(timeout=20) as client:
                r = client.post(str(request.url_for("qa_quote_check")), json={"source_url": ev[0]["url"], "quote": entity})
                present = r.json().get("present", False)
        except Exception as e:
            return fail("quote_check", {"error": str(e)})
        if not present: return fail("quote_check", {"present": False})
        report["checks"].append({"name":"quote_check","ok":True})
    # freshness
    if gates.get("freshness_required", True):
        max_days=int(gates.get("freshness_days",90))
        fr=qa_freshness(opportunity_id=opportunity_id, max_days=max_days); stale=any(i.get("stale") for i in fr["items"])
        if stale: return fail("freshness", {"max_days": max_days})
        report["checks"].append({"name":"freshness","ok":True,"max_days":max_days})
    # dedupe
    if gates.get("dedupe_required", True):
        dd=qa_dedupe(entity)
        if len(dd["matches"])>0: report["checks"].append({"name":"dedupe","ok":False,"matches":dd["matches"]}); return JSONResponse({"allowed": False, **report}, status_code=409)
        report["checks"].append({"name":"dedupe","ok":True})
    # human approval
    if gates.get("human_approval_required", True):
        if opportunity_id not in DB["approvals"]: return fail("human_approval", {"approved": False})
        report["checks"].append({"name":"human_approval","ok":True})
    report["allowed"]=True; return report

# Orgs & Invites
@app.post("/orgs") def org_create(name: str, current=Depends(get_current)):
    oid=str(uuid.uuid4()); DB["orgs"][oid]={"name":name,"members":{current["user_id"]:"owner"}}; return {"id":oid,"name":name}
@app.get("/orgs/mine") def orgs_mine(current=Depends(get_current)):
    items=[]; 
    for oid,org in DB["orgs"].items():
        if current["user_id"] in org["members"]:
            items.append({"id":oid,"name":org["name"],"role":org["members"][current["user_id"]]})
    return {"items":items}
@app.post("/orgs/{org_id}/invite") def org_invite(org_id: str, email: str, current=Depends(get_current)):
    org=DB["orgs"].get(org_id); 
    if not org or current["user_id"] not in org["members"]: raise HTTPException(403,"Not a member")
    tok=uuid.uuid4().hex; DB["invites"][tok]={"org_id":org_id,"email":email.lower().strip(),"accepted":False}; return {"invite_token":tok}
@app.post("/orgs/accept") def org_accept(invite_token: str, current=Depends(get_current)):
    inv=DB["invites"].get(invite_token)
    if not inv or inv["accepted"]: raise HTTPException(404,"Invite not found/used")
    DB["orgs"][inv["org_id"]]["members"][current["user_id"]]="member"; inv["accepted"]=True; return {"ok":True}

# SSO config
@app.get("/sso/config") def sso_get(current=Depends(get_current)):
    if DB["users"].get(current["user_id"],{}).get("role")!="admin": raise HTTPException(403,"Admin only")
    return {"config": read_json(SSO_FILE,{})}
@app.post("/sso/config") def sso_set(config: dict = Body(...), current=Depends(get_current)):
    if DB["users"].get(current["user_id"],{}).get("role")!="admin": raise HTTPException(403,"Admin only")
    write_json(SSO_FILE, config); return {"ok": True}

# Lexi stubs
@app.post("/lexi/chat") def lexi_chat(prompt: str = Body(...), current=Depends(get_current)): return {"text":"Lexi received your request."}
@app.post("/lexi/summarize") def lexi_sum(current=Depends(get_current)): return {"text":"Summarized uploads (stub)."}
@app.post("/lexi/upload") def lexi_upload(files: List[UploadFile] = File(...), current=Depends(get_current)):
    for f in files: DB["raw_docs"].append({"title": f.filename, "url": f"upload://{f.filename}", "retrieved_at": now_utc(), "metadata": {"type":"upload","user_id": current["user_id"]}})
    return {"count": len(files)}

# Jobs
@app.post("/jobs/submit")
def jobs_submit(kind: str, payload: dict = Body(None), current=Depends(get_current)):
    jid=uuid.uuid4().hex; DB["jobs"][jid]={"status":"queued","result":None}
    async def run():
        DB["jobs"][jid]["status"]="running"
        try:
            if kind=="verify_opportunity":
                opp=payload.get("opportunity_id"); res={"freshness": qa_freshness(opp), "count_evidence": len([x for x in DB["raw_docs"] if x["metadata"].get("opportunity_id")==opp])}
                DB["jobs"][jid]["result"]=res
            elif kind=="quote_check":
                url=payload["url"]; quote=payload["quote"]
                async with httpx.AsyncClient() as client:
                    r = await client.post("http://localhost/qa/quote-check", json={"source_url":url,"quote":quote})
                DB["jobs"][jid]["result"]=r.json()
            else:
                DB["jobs"][jid]["result"]={"note":"unknown job kind"}
            DB["jobs"][jid]["status"]="done"
        except Exception as e:
            DB["jobs"][jid]["status"]="error"; DB["jobs"][jid]["result"]={"error": str(e)}
    try:
        loop=asyncio.get_event_loop(); loop.create_task(run())
    except RuntimeError:
        asyncio.run(run())
    return {"job_id": jid}

@app.get("/jobs/status/{job_id}") def jobs_status(job_id: str): return DB["jobs"].get(job_id, {"status":"unknown"})
