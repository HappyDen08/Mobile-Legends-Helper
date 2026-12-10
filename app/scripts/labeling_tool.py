"""
FastAPI labeling tool for draft-slot crops.

Run:
    uvicorn labeling_tool:app --reload --port 8765
Then open http://localhost:8765/

What it does
------------
1. Scans Draft_Example/*.jpg, runs the anchor pipeline on each,
   and produces a queue of (screenshot, role, slot_index, bbox) crops.
2. Skips crops already labeled in any training/draft_slots/<hero>/
   directory under the filename `real_<screen_id>_<role><i>.png`.
3. Serves a single page that shows one crop at a time, with EffNet
   top-5 suggestions as quick-pick buttons + a free-text autocomplete.
4. Saves the picked label to training/draft_slots/<hero>/real_<...>.png
   and advances to the next crop. Skip = mark as "empty / unused".
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PIL import Image
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response

from app.services.cv import anchors as anc
from app.services.cv.effnet_matcher import effnet_matcher

ROOT = Path(__file__).parents[2]
SRC = ROOT / "Draft_Example"
TRAIN = ROOT / "training" / "draft_slots"
STATE_PATH = ROOT / "labeling_state.json"
PORTRAIT_TOP_DROP = 0.18
PORTRAIT_BOT_DROP = 0.22

app = FastAPI(title="MLBB Draft Labeling")

# ── In-memory queue ──────────────────────────────────────────────────────────
_queue: list[dict] = []      # [{screen_id, role, idx, bbox, image_path}]
_cache: dict[str, np.ndarray] = {}  # screen_id -> prepared canvas
_hero_names: list[str] = []
_skipped: set[str] = set()   # keys "<screen_id>:<role>:<idx>" marked empty


def _slot_key(screen_id: str, role: str, idx: int) -> str:
    return f"{screen_id}:{role}:{idx}"


def _existing_real_keys() -> set[str]:
    """Crops already labeled — match by filename convention."""
    out: set[str] = set()
    for hero_dir in TRAIN.iterdir():
        if not hero_dir.is_dir():
            continue
        for f in hero_dir.iterdir():
            if not f.name.startswith("real_") or not f.suffix.lower() == ".png":
                continue
            # real_<screen_id>_<role><idx>.png  (role = allies|enemies|bans, idx 2-digit)
            # Older convention used pluralised role names — match both.
            stem = f.stem  # real_xxx_allies_03
            parts = stem.split("_")
            if len(parts) < 4:
                continue
            screen_id = parts[1]
            role_word = parts[2]
            try:
                idx = int(parts[3])
            except ValueError:
                continue
            role = {"allies": "A", "enemies": "E", "bans": "B"}.get(role_word, role_word[:1].upper())
            out.add(_slot_key(screen_id, role, idx))
    return out


def _load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text())
    return {"skipped": []}


def _save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2))


def _portrait_subcrop(img: np.ndarray, b: anc.Bbox) -> np.ndarray:
    dt = int(b.h * PORTRAIT_TOP_DROP)
    db = int(b.h * PORTRAIT_BOT_DROP)
    return img[b.y + dt: b.y2 - db, b.x:b.x2]


def _build_queue() -> None:
    """Run anchor pipeline on every screenshot, populate queue with
    crops that aren't already labeled or skipped. Newest screenshots
    surface first so freshly added shots get labelled before old
    leftover slots."""
    global _queue, _cache
    _queue = []
    _cache = {}
    already = _existing_real_keys()
    state = _load_state()
    skipped_persisted = set(state.get("skipped", []))
    _skipped.update(skipped_persisted)

    # Walk newest-first by mtime — keeps newly-dropped screenshots at the
    # head of the queue, which is what the user expects after adding a
    # batch of new shots to fix model gaps.
    paths = sorted(SRC.glob("*.jpg"), key=lambda p: -p.stat().st_mtime)
    for path in paths:
        screen_id = path.stem
        bgr = cv2.imread(str(path))
        if bgr is None:
            continue
        canvas = anc.prepare(bgr)
        _cache[screen_id] = canvas

        ally_rows = anc.find_ally_rows(canvas)
        enemy_rows = anc.find_enemy_rows(canvas, ally_rows) if ally_rows else []
        ban_slots = anc.find_ban_slots(canvas)

        for role_word, role, boxes in (
            ("allies", "A", ally_rows),
            ("enemies", "E", enemy_rows),
            ("bans", "B", ban_slots),
        ):
            for i, b in enumerate(boxes, 1):
                key = _slot_key(screen_id, role, i)
                if key in already or key in _skipped:
                    continue
                _queue.append({
                    "screen_id": screen_id,
                    "role_word": role_word,
                    "role": role,
                    "idx": i,
                    "bbox": (b.x, b.y, b.w, b.h),
                })


def _get_crop_png(item: dict) -> bytes:
    canvas = _cache[item["screen_id"]]
    x, y, w, h = item["bbox"]
    b = anc.Bbox(x, y, w, h)
    if item["role"] in ("A", "E"):
        patch = _portrait_subcrop(canvas, b)
    else:
        patch = canvas[b.y:b.y2, b.x:b.x2]
    pil = Image.fromarray(cv2.cvtColor(patch, cv2.COLOR_BGR2RGB))
    buf = io.BytesIO()
    pil.save(buf, format="PNG")
    return buf.getvalue()


# ── Routes ───────────────────────────────────────────────────────────────────

@app.on_event("startup")
def startup() -> None:
    effnet_matcher.load()
    global _hero_names
    _hero_names = sorted(effnet_matcher._names)
    _build_queue()
    print(f"[labeling] queue size: {len(_queue)}, heroes: {len(_hero_names)}")


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(INDEX_HTML)


@app.get("/api/next")
def api_next():
    if not _queue:
        return {"done": True, "remaining": 0}
    item = _queue[0]
    canvas = _cache[item["screen_id"]]
    x, y, w, h = item["bbox"]
    b = anc.Bbox(x, y, w, h)
    if item["role"] in ("A", "E"):
        patch = _portrait_subcrop(canvas, b)
    else:
        patch = canvas[b.y:b.y2, b.x:b.x2]
    pil = Image.fromarray(cv2.cvtColor(patch, cv2.COLOR_BGR2RGB))
    top5 = effnet_matcher.topk(pil, k=5)
    return {
        "done": False,
        "remaining": len(_queue),
        "screen_id": item["screen_id"],
        "role": item["role"],
        "role_word": item["role_word"],
        "idx": item["idx"],
        "bbox": item["bbox"],
        "suggestions": [{"name": n, "score": float(s)} for n, s in top5],
        "all_heroes": _hero_names,
    }


@app.get("/api/crop")
def api_crop():
    if not _queue:
        raise HTTPException(404, "queue empty")
    png = _get_crop_png(_queue[0])
    return Response(content=png, media_type="image/png")


@app.post("/api/label")
def api_label(payload: dict):
    if not _queue:
        raise HTTPException(404, "queue empty")
    name: Optional[str] = payload.get("name")
    action: str = payload.get("action", "label")
    item = _queue.pop(0)
    key = _slot_key(item["screen_id"], item["role"], item["idx"])

    if action == "skip":
        _skipped.add(key)
        state = _load_state()
        state.setdefault("skipped", []).append(key)
        _save_state(state)
        return {"ok": True, "action": "skipped", "remaining": len(_queue)}

    if not name:
        raise HTTPException(400, "name required when labeling")
    if name not in _hero_names:
        raise HTTPException(400, f"unknown hero: {name}")

    target_dir = TRAIN / name
    target_dir.mkdir(parents=True, exist_ok=True)
    fname = f"real_{item['screen_id']}_{item['role_word']}_{item['idx']:02d}.png"
    (target_dir / fname).write_bytes(_get_crop_png(item))

    return {
        "ok": True,
        "action": "labeled",
        "name": name,
        "file": str(target_dir / fname),
        "remaining": len(_queue),
    }


@app.post("/api/rebuild")
def api_rebuild():
    _build_queue()
    return {"queue": len(_queue)}


# ── Embedded HTML/JS UI ─────────────────────────────────────────────────────
INDEX_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>MLBB Labeling</title>
<style>
 body{font-family:system-ui,sans-serif;margin:0;background:#1e1f23;color:#e8e8e8}
 .wrap{max-width:760px;margin:0 auto;padding:24px}
 h1{font-size:18px;margin:0 0 12px;display:flex;justify-content:space-between}
 .crop{display:block;margin:0 auto 16px;max-width:100%;border:2px solid #444;background:#000;
       image-rendering:pixelated;min-height:200px}
 .meta{color:#aaa;font-size:12px;margin-bottom:8px}
 .suggestions{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
 button.sug{background:#2d3140;color:#e8e8e8;border:1px solid #3a4055;padding:8px 12px;
            border-radius:6px;cursor:pointer;font-size:14px}
 button.sug:hover{background:#3a4055}
 button.sug.top{background:#3a5d3a;border-color:#4d7a4d}
 button.sug small{color:#9bd49b;margin-left:6px}
 .search{display:flex;gap:8px;margin-bottom:12px}
 input{flex:1;background:#2d3140;color:#e8e8e8;border:1px solid #3a4055;
       padding:8px 10px;border-radius:6px;font-size:14px}
 datalist{background:#2d3140}
 .actions{display:flex;gap:8px;margin-bottom:16px}
 button.action{background:#444;color:#e8e8e8;border:none;padding:10px 16px;
               border-radius:6px;cursor:pointer;font-size:14px}
 button.action.skip{background:#754}
 button.action.submit{background:#385}
 .done{text-align:center;padding:60px;color:#9bd49b;font-size:18px}
 .hint{color:#888;font-size:12px;margin-top:8px}
</style></head>
<body><div class="wrap">
 <h1><span>MLBB Labeling</span><span id="remaining">…</span></h1>
 <div id="content">
  <div class="meta" id="meta"></div>
  <img id="crop" class="crop" alt="crop"/>
  <div class="suggestions" id="suggestions"></div>
  <form class="search" id="form">
   <input id="name" list="heroes" autocomplete="off" placeholder="Type hero name…" required>
   <datalist id="heroes"></datalist>
   <button class="action submit" type="submit">Save (Enter)</button>
  </form>
  <div class="actions">
   <button class="action skip" id="skip">Skip / empty (S)</button>
  </div>
  <div class="hint">Keys: 1–5 pick suggestion · Enter submit text · S skip</div>
 </div>
</div>
<script>
let cur = null;
async function load(){
  const r = await fetch('/api/next'); const d = await r.json();
  document.getElementById('remaining').textContent = `${d.remaining||0} left`;
  if(d.done){
    document.getElementById('content').innerHTML =
      `<div class="done">✓ All slots processed. ${d.remaining} remaining.</div>`;
    return;
  }
  cur = d;
  document.getElementById('meta').textContent =
    `${d.screen_id} · ${d.role}${d.idx} (${d.role_word})`;
  document.getElementById('crop').src = '/api/crop?t=' + Date.now();
  const sug = document.getElementById('suggestions'); sug.innerHTML='';
  d.suggestions.forEach((s,i)=>{
    const b = document.createElement('button');
    b.type='button'; b.className='sug'+(i===0?' top':'');
    b.innerHTML=`<b>${i+1}</b>&nbsp;${s.name}<small>${s.score.toFixed(2)}</small>`;
    b.onclick=()=>submit(s.name);
    sug.appendChild(b);
  });
  const dl = document.getElementById('heroes'); dl.innerHTML='';
  d.all_heroes.forEach(n=>{
    const o = document.createElement('option'); o.value=n; dl.appendChild(o);
  });
  document.getElementById('name').value=''; document.getElementById('name').focus();
}
async function submit(name){
  await fetch('/api/label',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name})});
  load();
}
document.getElementById('form').onsubmit=e=>{
  e.preventDefault();
  const v = document.getElementById('name').value.trim();
  if(v) submit(v);
};
document.getElementById('skip').onclick=async()=>{
  await fetch('/api/label',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'skip'})});
  load();
};
document.addEventListener('keydown',e=>{
  if(!cur) return;
  if(e.target.tagName==='INPUT') return;
  if(e.key>='1'&&e.key<='5'){
    const i=parseInt(e.key)-1;
    if(cur.suggestions[i]) submit(cur.suggestions[i].name);
  } else if(e.key.toLowerCase()==='s'){
    document.getElementById('skip').click();
  }
});
load();
</script></body></html>
"""
