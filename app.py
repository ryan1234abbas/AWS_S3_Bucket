"""
LocalCloud v2 - AWS S3-Inspired Local Storage Dashboard
Features: File Preview · Global Search · Presigned URLs · AI Auto-Tagging

Run with: python3 app_v2.py
Then open: http://localhost:8080

Requires: ANTHROPIC_API_KEY env var for AI tagging (optional - everything else works without it)
"""

import os, json, time, shutil, hashlib, mimetypes, secrets, base64, threading
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
from datetime import datetime, timedelta

STORAGE_ROOT = Path("./localcloud-storage")
STORAGE_ROOT.mkdir(exist_ok=True)
METADATA_FILE = STORAGE_ROOT / ".metadata.json"

# ── Presigned link store (in-memory, like S3 presigned URLs) ─────────────────
PRESIGNED = {}  # token -> {bucket, name, expires}

def load_metadata():
    if METADATA_FILE.exists():
        with open(METADATA_FILE) as f:
            return json.load(f)
    return {"events": [], "tags": {}, "buckets_meta": {}}

def save_metadata(meta):
    with open(METADATA_FILE, "w") as f:
        json.dump(meta, f, indent=2)

def log_event(meta, action, detail):
    meta["events"].insert(0, {"time": time.strftime("%H:%M:%S"), "action": action, "detail": detail})
    meta["events"] = meta["events"][:80]

def get_state():
    meta = load_metadata()
    state = {"buckets": {}, "events": meta.get("events", []), "tags": meta.get("tags", {})}
    if STORAGE_ROOT.exists():
        for bdir in sorted(STORAGE_ROOT.iterdir()):
            if bdir.is_dir() and not bdir.name.startswith("."):
                objects = []
                for f in sorted(bdir.iterdir()):
                    if f.is_file() and not f.name.startswith("."):
                        st = f.stat()
                        key = f"{bdir.name}/{f.name}"
                        objects.append({
                            "name": f.name,
                            "size": st.st_size,
                            "etag": hashlib.md5(f.read_bytes()).hexdigest()[:12],
                            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                            "tags": meta.get("tags", {}).get(key, [])
                        })
                state["buckets"][bdir.name] = objects
    return state

# ── AI Tagging via Anthropic API ─────────────────────────────────────────────
def ai_tag_file(bucket, fname, fpath):
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        return ["untagged"]
    
    import urllib.request as ur
    ext = fname.split(".")[-1].lower()
    
    # Build prompt based on file type
    image_exts = {"png","jpg","jpeg","gif","webp","svg"}
    text_exts = {"txt","md","py","js","ts","json","csv","html","css","sh","yaml","yml","xml","log"}
    
    try:
        if ext in image_exts:
            # Send image to Claude vision
            img_data = base64.b64encode(fpath.read_bytes()).decode()
            media_map = {"png":"image/png","jpg":"image/jpeg","jpeg":"image/jpeg","gif":"image/gif","webp":"image/webp","svg":"image/svg+xml"}
            media_type = media_map.get(ext, "image/png")
            messages = [{"role":"user","content":[
                {"type":"image","source":{"type":"base64","media_type":media_type,"data":img_data}},
                {"type":"text","text":"List 3-6 short descriptive tags for this image. Reply ONLY with a JSON array of lowercase strings, like [\"tag1\",\"tag2\"]. No explanation."}
            ]}]
        elif ext in text_exts:
            content = fpath.read_text(errors="ignore")[:2000]
            messages = [{"role":"user","content":f"List 3-6 short descriptive tags for this file (filename: {fname}).\n\nContent preview:\n{content}\n\nReply ONLY with a JSON array of lowercase strings like [\"tag1\",\"tag2\"]. No explanation."}]
        else:
            return [ext, "binary", "file"]

        payload = json.dumps({"model":"claude-sonnet-4-20250514","max_tokens":100,"messages":messages}).encode()
        req = ur.Request("https://api.anthropic.com/v1/messages",
            data=payload,
            headers={"Content-Type":"application/json","x-api-key":api_key,"anthropic-version":"2023-06-01"},
            method="POST")
        resp = ur.urlopen(req, timeout=15)
        data = json.loads(resp.read())
        text = data["content"][0]["text"].strip()
        tags = json.loads(text)
        return [str(t).lower()[:30] for t in tags if t][:6]
    except Exception as e:
        return [ext or "file"]

# ── HTML ──────────────────────────────────────────────────────────────────────
HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1.0"/>
<title>LocalCloud v2</title>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&family=Syne:wght@400;600;800&display=swap" rel="stylesheet"/>
<style>
:root{--bg:#08090d;--surface:#0f1117;--surface2:#161820;--border:#1e2130;--accent:#00d4ff;--accent2:#7c3aed;--green:#00ff9d;--yellow:#ffd60a;--red:#ff4d6d;--text:#e8eaf0;--muted:#5a6080;--fd:'Syne',sans-serif;--fm:'JetBrains Mono',monospace}
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--bg);color:var(--text);font-family:var(--fm);min-height:100vh;overflow-x:hidden}
body::before{content:'';position:fixed;inset:0;background-image:linear-gradient(rgba(0,212,255,0.03) 1px,transparent 1px),linear-gradient(90deg,rgba(0,212,255,0.03) 1px,transparent 1px);background-size:40px 40px;pointer-events:none;z-index:0}
.app{position:relative;z-index:1;display:flex;flex-direction:column;min-height:100vh}

/* Header */
header{display:flex;align-items:center;justify-content:space-between;padding:16px 28px;border-bottom:1px solid var(--border);background:rgba(8,9,13,0.92);backdrop-filter:blur(12px);position:sticky;top:0;z-index:200;gap:16px}
.logo{display:flex;align-items:center;gap:10px;font-family:var(--fd);font-weight:800;font-size:1.3rem;letter-spacing:-.5px;white-space:nowrap}
.logo-icon{width:34px;height:34px;background:linear-gradient(135deg,var(--accent),var(--accent2));border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:17px}
.logo span{color:var(--accent)}

/* Global search */
.global-search{flex:1;max-width:480px;position:relative}
.global-search input{width:100%;background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:9px 14px 9px 36px;color:var(--text);font-family:var(--fm);font-size:.8rem;outline:none;transition:border-color .15s}
.global-search input:focus{border-color:var(--accent)}
.global-search input::placeholder{color:var(--muted)}
.search-icon{position:absolute;left:11px;top:50%;transform:translateY(-50%);color:var(--muted);font-size:14px;pointer-events:none}
.search-results{position:absolute;top:calc(100% + 6px);left:0;right:0;background:var(--surface);border:1px solid var(--border);border-radius:10px;box-shadow:0 12px 40px rgba(0,0,0,.5);z-index:300;max-height:360px;overflow-y:auto;display:none}
.search-results.visible{display:block}
.search-result-item{display:flex;align-items:center;gap:10px;padding:11px 16px;cursor:pointer;transition:background .1s;border-bottom:1px solid var(--border)}
.search-result-item:last-child{border-bottom:none}
.search-result-item:hover{background:rgba(0,212,255,.05)}
.sr-icon{font-size:18px;flex-shrink:0}
.sr-info{flex:1;min-width:0}
.sr-name{font-size:.82rem;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sr-path{font-size:.68rem;color:var(--muted)}
.sr-tag{font-size:.65rem;background:rgba(124,58,237,.15);color:#a78bfa;border:1px solid rgba(124,58,237,.25);border-radius:3px;padding:1px 6px}

.status-bar{display:flex;gap:16px;align-items:center;font-size:.7rem;color:var(--muted);white-space:nowrap}
.status-dot{width:7px;height:7px;border-radius:50%;background:var(--green);box-shadow:0 0 8px var(--green);animation:pulse 2s infinite;display:inline-block;margin-right:5px}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.4}}

/* Layout */
.main{display:flex;flex:1}
.sidebar{width:255px;min-width:255px;border-right:1px solid var(--border);padding:20px 14px;display:flex;flex-direction:column;gap:6px;background:var(--surface)}
.sidebar-label{font-size:.62rem;text-transform:uppercase;letter-spacing:2px;color:var(--muted);padding:4px 12px 8px}
.content{flex:1;padding:26px 30px;overflow-y:auto}

/* Bucket items */
.bucket-item{display:flex;align-items:center;gap:9px;padding:9px 11px;border-radius:8px;cursor:pointer;transition:all .15s;font-size:.8rem;border:1px solid transparent}
.bucket-item:hover{background:var(--surface2);border-color:var(--border)}
.bucket-item.active{background:rgba(0,212,255,.08);border-color:rgba(0,212,255,.25);color:var(--accent)}
.bucket-count{margin-left:auto;background:var(--surface2);border:1px solid var(--border);border-radius:4px;padding:1px 6px;font-size:.62rem;color:var(--muted)}
.bucket-item.active .bucket-count{background:rgba(0,212,255,.12);border-color:rgba(0,212,255,.3);color:var(--accent)}
.new-bucket-form{display:flex;gap:5px;margin-top:10px;padding:0 2px}
.new-bucket-form input{flex:1;background:var(--surface2);border:1px solid var(--border);border-radius:6px;padding:7px 9px;color:var(--text);font-family:var(--fm);font-size:.75rem;outline:none;transition:border-color .15s}
.new-bucket-form input:focus{border-color:var(--accent)}
.new-bucket-form input::placeholder{color:var(--muted)}

/* Buttons */
.btn{padding:7px 13px;border-radius:6px;border:none;cursor:pointer;font-family:var(--fm);font-size:.76rem;font-weight:600;transition:all .15s;white-space:nowrap}
.btn-primary{background:var(--accent);color:#000}
.btn-primary:hover{background:#22deff;box-shadow:0 0 16px rgba(0,212,255,.4)}
.btn-sm{padding:5px 9px;font-size:.7rem}
.btn-danger{background:rgba(255,77,109,.12);color:var(--red);border:1px solid rgba(255,77,109,.25)}
.btn-danger:hover{background:rgba(255,77,109,.22)}
.btn-ghost{background:var(--surface2);color:var(--text);border:1px solid var(--border)}
.btn-ghost:hover{border-color:var(--accent);color:var(--accent)}
.btn-purple{background:rgba(124,58,237,.15);color:#a78bfa;border:1px solid rgba(124,58,237,.3)}
.btn-purple:hover{background:rgba(124,58,237,.25)}

/* Content header */
.content-header{display:flex;align-items:flex-start;justify-content:space-between;margin-bottom:22px;gap:12px}
.content-title{font-family:var(--fd);font-size:1.5rem;font-weight:800;letter-spacing:-.5px;line-height:1.2}
.content-subtitle{color:var(--muted);font-size:.75rem;margin-top:4px}
.header-actions{display:flex;gap:7px;flex-wrap:wrap}

/* Stats */
.stats-row{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:22px}
.stat-card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px 16px;transition:border-color .2s}
.stat-card:hover{border-color:rgba(0,212,255,.3)}
.stat-label{font-size:.62rem;text-transform:uppercase;letter-spacing:1.5px;color:var(--muted);margin-bottom:6px}
.stat-value{font-size:1.5rem;font-weight:700;font-family:var(--fd)}
.blue{color:var(--accent)}.green{color:var(--green)}.purple{color:#a78bfa}.yellow{color:var(--yellow)}

/* Upload zone */
.upload-zone{border:2px dashed var(--border);border-radius:12px;padding:28px;text-align:center;cursor:pointer;transition:all .2s;margin-bottom:22px;background:rgba(0,212,255,.02)}
.upload-zone:hover,.upload-zone.drag-over{border-color:var(--accent);background:rgba(0,212,255,.06);box-shadow:0 0 24px rgba(0,212,255,.08)}
.upload-zone-icon{font-size:1.8rem;margin-bottom:8px}
.upload-zone-text{color:var(--muted);font-size:.8rem}
.upload-zone-text strong{color:var(--accent)}
#file-input{display:none}

/* Upload progress */
.upload-progress{display:none;margin-bottom:16px;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:11px 14px}
.upload-progress.visible{display:block}
.progress-label{font-size:.73rem;color:var(--muted);margin-bottom:7px}
.progress-bar-track{height:4px;background:var(--surface2);border-radius:2px;overflow:hidden}
.progress-bar-fill{height:100%;background:linear-gradient(90deg,var(--accent),var(--accent2));border-radius:2px;transition:width .3s;width:0%}

/* Table */
.table-wrap{background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow:hidden;margin-bottom:22px}
.table-header{display:flex;align-items:center;justify-content:space-between;padding:12px 18px;border-bottom:1px solid var(--border);font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--muted)}
table{width:100%;border-collapse:collapse}
thead tr{border-bottom:1px solid var(--border)}
th{padding:10px 18px;text-align:left;font-size:.65rem;text-transform:uppercase;letter-spacing:1.5px;color:var(--muted);font-weight:600}
td{padding:12px 18px;font-size:.78rem;border-bottom:1px solid rgba(30,33,48,.5);vertical-align:middle}
tr:last-child td{border-bottom:none}
tbody tr{transition:background .12s;cursor:default}
tbody tr:hover{background:rgba(0,212,255,.03)}
.file-name{display:flex;align-items:center;gap:9px;font-weight:600}
.file-ext{display:inline-block;background:rgba(124,58,237,.12);color:#a78bfa;border:1px solid rgba(124,58,237,.2);border-radius:4px;padding:1px 5px;font-size:.62rem;font-weight:700;text-transform:uppercase}
.size-badge{color:var(--muted);font-size:.72rem}
.hash-code{color:var(--muted);font-size:.68rem;font-family:var(--fm)}
.actions{display:flex;gap:5px;justify-content:flex-end}

/* Tags */
.tag{display:inline-block;background:rgba(0,212,255,.08);color:var(--accent);border:1px solid rgba(0,212,255,.2);border-radius:4px;padding:1px 7px;font-size:.62rem;margin:1px;cursor:pointer;transition:background .1s}
.tag:hover{background:rgba(0,212,255,.16)}
.tag-ai{background:rgba(124,58,237,.1);color:#a78bfa;border-color:rgba(124,58,237,.25)}
.tag-loading{color:var(--muted);border-color:var(--border);background:transparent;animation:blink 1s infinite}
@keyframes blink{0%,100%{opacity:1}50%{opacity:.3}}

/* Event log */
.event-log{background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow:hidden;margin-bottom:22px}
.event-log-header{padding:12px 18px;border-bottom:1px solid var(--border);font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--muted);display:flex;align-items:center;gap:8px}
.event-entry{display:flex;align-items:center;gap:10px;padding:8px 18px;border-bottom:1px solid rgba(30,33,48,.4);font-size:.73rem}
.event-entry:last-child{border-bottom:none}
.event-time{color:var(--muted);width:52px;flex-shrink:0}
.event-action{padding:2px 7px;border-radius:4px;font-size:.62rem;font-weight:700;text-transform:uppercase;letter-spacing:.5px;flex-shrink:0;width:66px;text-align:center}
.action-PUT{background:rgba(0,255,157,.1);color:var(--green);border:1px solid rgba(0,255,157,.2)}
.action-DELETE{background:rgba(255,77,109,.1);color:var(--red);border:1px solid rgba(255,77,109,.2)}
.action-CREATE{background:rgba(0,212,255,.1);color:var(--accent);border:1px solid rgba(0,212,255,.2)}
.action-GET{background:rgba(124,58,237,.1);color:#a78bfa;border:1px solid rgba(124,58,237,.2)}
.action-DROP{background:rgba(255,77,109,.1);color:var(--red);border:1px solid rgba(255,77,109,.2)}
.action-LINK{background:rgba(255,214,10,.1);color:var(--yellow);border:1px solid rgba(255,214,10,.2)}
.action-TAG{background:rgba(124,58,237,.1);color:#a78bfa;border:1px solid rgba(124,58,237,.2)}
.event-detail{color:var(--text);opacity:.75;flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

/* Toast */
#toast{position:fixed;bottom:26px;right:26px;background:var(--surface2);border:1px solid var(--border);border-radius:10px;padding:13px 18px;font-size:.78rem;z-index:999;display:none;align-items:center;gap:10px;box-shadow:0 8px 32px rgba(0,0,0,.4);max-width:340px}
#toast.show{display:flex}
#toast.success{border-color:rgba(0,255,157,.3)}
#toast.error{border-color:rgba(255,77,109,.3)}
#toast.info{border-color:rgba(0,212,255,.3)}
@keyframes slideUp{from{transform:translateY(12px);opacity:0}to{transform:translateY(0);opacity:1}}

/* ── Preview Modal ── */
.modal-overlay{position:fixed;inset:0;background:rgba(0,0,0,.75);z-index:500;display:none;align-items:center;justify-content:center;backdrop-filter:blur(4px)}
.modal-overlay.visible{display:flex}
.modal{background:var(--surface);border:1px solid var(--border);border-radius:14px;max-width:860px;width:90%;max-height:88vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 24px 80px rgba(0,0,0,.6)}
.modal-header{display:flex;align-items:center;justify-content:space-between;padding:16px 22px;border-bottom:1px solid var(--border);gap:12px}
.modal-title{font-family:var(--fd);font-weight:700;font-size:1rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.modal-body{flex:1;overflow:auto;padding:22px;display:flex;flex-direction:column;align-items:center;gap:16px}
.preview-image{max-width:100%;max-height:60vh;border-radius:8px;object-fit:contain}
.preview-text{width:100%;background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:16px;font-family:var(--fm);font-size:.78rem;color:var(--text);white-space:pre-wrap;word-break:break-all;max-height:60vh;overflow-y:auto;line-height:1.6}
.preview-pdf{width:100%;height:60vh;border:none;border-radius:8px}
.preview-video{max-width:100%;max-height:60vh;border-radius:8px}
.preview-audio{width:100%}
.preview-unsupported{color:var(--muted);text-align:center;padding:40px;font-size:.85rem}
.modal-tags{display:flex;flex-wrap:wrap;gap:4px;justify-content:center}

/* ── Presigned link modal ── */
.link-box{background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:14px 16px;font-size:.78rem;word-break:break-all;color:var(--accent);font-family:var(--fm);cursor:pointer;transition:border-color .15s}
.link-box:hover{border-color:var(--accent)}
.link-meta{font-size:.72rem;color:var(--muted);text-align:center}

/* Empty state */
.empty-state{text-align:center;padding:50px 20px;color:var(--muted)}
.empty-state-icon{font-size:2.5rem;margin-bottom:14px;opacity:.3}
.select-bucket-prompt{display:flex;flex-direction:column;align-items:center;justify-content:center;flex:1;color:var(--muted);text-align:center;padding:60px;gap:14px}
.select-bucket-prompt .icon{font-size:3.5rem;opacity:.2}
.select-bucket-prompt p{font-size:.83rem;max-width:280px;line-height:1.6}

/* Filter bar */
.filter-bar{display:flex;gap:8px;margin-bottom:14px;align-items:center;flex-wrap:wrap}
.filter-bar input{background:var(--surface2);border:1px solid var(--border);border-radius:6px;padding:7px 11px;color:var(--text);font-family:var(--fm);font-size:.76rem;outline:none;width:200px;transition:border-color .15s}
.filter-bar input:focus{border-color:var(--accent)}
.filter-tag-btn{background:var(--surface2);border:1px solid var(--border);border-radius:6px;padding:5px 10px;color:var(--muted);font-family:var(--fm);font-size:.7rem;cursor:pointer;transition:all .15s}
.filter-tag-btn.active{background:rgba(0,212,255,.1);border-color:rgba(0,212,255,.3);color:var(--accent)}
</style>
</head>
<body>
<div class="app">

<header>
  <div class="logo"><div class="logo-icon">☁</div>Local<span>Cloud</span> <span style="font-size:.65rem;color:var(--muted);font-family:var(--fm);margin-left:4px">v2</span></div>

  <!-- Global Search -->
  <div class="global-search">
    <span class="search-icon">🔍</span>
    <input id="global-search-input" type="text" placeholder="Search files, tags across all buckets..." autocomplete="off" oninput="globalSearch(this.value)" onfocus="globalSearch(this.value)" onblur="setTimeout(()=>hideSearch(),200)"/>
    <div class="search-results" id="search-results"></div>
  </div>

  <div class="status-bar">
    <span><span class="status-dot"></span>online</span>
    <span id="ai-status" style="color:var(--muted)">AI: checking…</span>
  </div>
</header>

<div class="main">
  <aside class="sidebar">
    <div class="sidebar-label">📦 Buckets</div>
    <div id="bucket-list"></div>
    <div class="new-bucket-form" style="margin-top:10px">
      <input id="bucket-input" type="text" placeholder="new-bucket-name" maxlength="40"/>
      <button class="btn btn-primary btn-sm" onclick="createBucket()">＋</button>
    </div>
  </aside>

  <main class="content" id="main-content">
    <div class="select-bucket-prompt">
      <div class="icon">🗄</div>
      <p>Select a bucket from the sidebar or create one to get started.</p>
    </div>
  </main>
</div>
</div>

<!-- Toast -->
<div id="toast"></div>
<!-- File input -->
<input type="file" id="file-input" multiple onchange="handleFileSelect(event)"/>

<!-- Preview Modal -->
<div class="modal-overlay" id="preview-modal" onclick="if(event.target===this)closeModal()">
  <div class="modal">
    <div class="modal-header">
      <div class="modal-title" id="modal-title">Preview</div>
      <div style="display:flex;gap:8px">
        <button class="btn btn-ghost btn-sm" id="modal-download-btn">⬇ Download</button>
        <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
      </div>
    </div>
    <div class="modal-body" id="modal-body"></div>
  </div>
</div>

<!-- Presigned Link Modal -->
<div class="modal-overlay" id="link-modal" onclick="if(event.target===this)closeLinkModal()">
  <div class="modal" style="max-width:520px">
    <div class="modal-header">
      <div class="modal-title">🔗 Presigned URL</div>
      <button class="btn btn-ghost btn-sm" onclick="closeLinkModal()">✕</button>
    </div>
    <div class="modal-body" style="padding:22px;gap:14px">
      <div style="font-size:.8rem;color:var(--muted);text-align:center">Like AWS S3 presigned URLs — share a file without exposing your bucket. Expires automatically.</div>
      <div class="link-box" id="link-box" onclick="copyLink()">Click Generate to create a link</div>
      <div class="link-meta" id="link-meta"></div>
      <div style="display:flex;gap:8px;justify-content:center;flex-wrap:wrap">
        <button class="btn btn-ghost btn-sm" onclick="generateLink(1)">1 hour</button>
        <button class="btn btn-ghost btn-sm" onclick="generateLink(24)">24 hours</button>
        <button class="btn btn-ghost btn-sm" onclick="generateLink(168)">7 days</button>
        <button class="btn btn-primary btn-sm" onclick="copyLink()">📋 Copy</button>
      </div>
    </div>
  </div>
</div>

<script>
let currentBucket = null;
let meta = {buckets:{}, events:[], tags:{}};
let linkTarget = null; // {bucket, name}
let filterQuery = '';
let activeTagFilter = null;

const $ = id => document.getElementById(id);

// ── API ──────────────────────────────────────────────────────────────────────
async function api(method, path, body, isFile) {
  const opts = {method, headers:{}};
  if (body && !isFile) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  else if (body) { opts.body = body; }
  const r = await fetch('/api' + path, opts);
  return r.json();
}

// ── Refresh ──────────────────────────────────────────────────────────────────
async function refresh() {
  const data = await api('GET', '/state');
  meta = data;
  renderSidebar();
  if (currentBucket) renderBucket(currentBucket);
  // Check AI status
  const aiSt = $('ai-status');
  if (data.ai_enabled) aiSt.textContent = '✨ AI: enabled';
  else { aiSt.textContent = 'AI: no key'; aiSt.style.color = 'var(--muted)'; }
}

// ── Global Search ─────────────────────────────────────────────────────────────
function globalSearch(q) {
  const box = $('search-results');
  q = q.trim().toLowerCase();
  if (!q) { box.classList.remove('visible'); return; }
  
  const results = [];
  for (const [bucket, objects] of Object.entries(meta.buckets || {})) {
    for (const obj of objects) {
      const key = `${bucket}/${obj.name}`;
      const tags = obj.tags || [];
      const matchName = obj.name.toLowerCase().includes(q);
      const matchTag = tags.some(t => t.toLowerCase().includes(q));
      const matchBucket = bucket.toLowerCase().includes(q);
      if (matchName || matchTag || matchBucket) {
        results.push({bucket, obj, tags, matchTag: matchTag && !matchName});
      }
    }
  }
  
  if (!results.length) {
    box.innerHTML = `<div style="padding:18px;color:var(--muted);text-align:center;font-size:.78rem">No results for "${q}"</div>`;
    box.classList.add('visible');
    return;
  }
  
  box.innerHTML = results.slice(0,12).map(({bucket, obj, tags, matchTag}) => `
    <div class="search-result-item" onclick="selectBucketAndFile('${bucket}','${obj.name}')">
      <span class="sr-icon">${fileIcon(obj.name)}</span>
      <div class="sr-info">
        <div class="sr-name">${obj.name}</div>
        <div class="sr-path">${bucket} · ${fmtSize(obj.size)}</div>
      </div>
      ${tags.slice(0,3).map(t=>`<span class="sr-tag">${t}</span>`).join('')}
    </div>`).join('');
  box.classList.add('visible');
}
function hideSearch() { $('search-results').classList.remove('visible'); }
function selectBucketAndFile(bucket, name) {
  hideSearch(); $('global-search-input').value = '';
  selectBucket(bucket);
  setTimeout(() => previewFile(bucket, name), 300);
}

// ── Sidebar ──────────────────────────────────────────────────────────────────
function renderSidebar() {
  const list = $('bucket-list');
  const buckets = Object.keys(meta.buckets || {});
  if (!buckets.length) { list.innerHTML = `<div style="color:var(--muted);font-size:.73rem;padding:8px 12px;opacity:.6">No buckets yet</div>`; return; }
  list.innerHTML = buckets.map(b => {
    const count = (meta.buckets[b]||[]).length;
    return `<div class="bucket-item ${b===currentBucket?'active':''}" onclick="selectBucket('${b}')">
      <span>🪣</span>
      <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${b}</span>
      <span class="bucket-count">${count}</span>
    </div>`;
  }).join('');
}

// ── Bucket operations ─────────────────────────────────────────────────────────
async function createBucket() {
  const name = $('bucket-input').value.trim().toLowerCase().replace(/[^a-z0-9-]/g,'-');
  if (!name) return;
  const r = await api('POST', '/buckets', {name});
  if (r.ok) { toast('✅ Bucket "'+name+'" created','success'); $('bucket-input').value=''; await refresh(); selectBucket(name); }
  else toast('❌ '+r.error,'error');
}
async function deleteBucket(name) {
  if (!confirm(`Delete bucket "${name}" and all its objects?`)) return;
  const r = await api('DELETE', '/buckets/'+name);
  if (r.ok) { toast('🗑 Bucket deleted','success'); if(currentBucket===name){currentBucket=null;showPrompt();} await refresh(); }
  else toast('❌ '+r.error,'error');
}
function selectBucket(name) { currentBucket=name; filterQuery=''; activeTagFilter=null; renderSidebar(); renderBucket(name); }

// ── Bucket view ───────────────────────────────────────────────────────────────
function renderBucket(name) {
  const allObjects = meta.buckets[name] || [];
  
  // Collect all tags in this bucket for filter buttons
  const allTags = [...new Set(allObjects.flatMap(o => o.tags||[]))];
  
  // Apply filters
  let objects = allObjects;
  if (filterQuery) objects = objects.filter(o => o.name.toLowerCase().includes(filterQuery.toLowerCase()) || (o.tags||[]).some(t=>t.includes(filterQuery.toLowerCase())));
  if (activeTagFilter) objects = objects.filter(o => (o.tags||[]).includes(activeTagFilter));
  
  const totalSize = allObjects.reduce((s,o)=>s+o.size,0);
  
  $('main-content').innerHTML = `
    <div class="content-header">
      <div>
        <div class="content-title">🪣 ${name}</div>
        <div class="content-subtitle">arn:localcloud:s3:::${name} · ${allObjects.length} objects · ${fmtSize(totalSize)}</div>
      </div>
      <div class="header-actions">
        <button class="btn btn-ghost btn-sm" onclick="document.getElementById('file-input').click()">⬆ Upload</button>
        <button class="btn btn-danger btn-sm" onclick="deleteBucket('${name}')">🗑 Delete</button>
      </div>
    </div>

    <div class="stats-row">
      <div class="stat-card"><div class="stat-label">Objects</div><div class="stat-value blue">${allObjects.length}</div></div>
      <div class="stat-card"><div class="stat-label">Total Size</div><div class="stat-value green">${fmtSize(totalSize)}</div></div>
      <div class="stat-card"><div class="stat-label">AI Tags</div><div class="stat-value purple">${allTags.length}</div></div>
      <div class="stat-card"><div class="stat-label">Availability</div><div class="stat-value yellow">99.9%</div></div>
    </div>

    <div class="upload-zone" id="upload-zone"
      ondragover="event.preventDefault();this.classList.add('drag-over')"
      ondragleave="this.classList.remove('drag-over')"
      ondrop="handleDrop(event)"
      onclick="document.getElementById('file-input').click()">
      <div class="upload-zone-icon">☁️</div>
      <div class="upload-zone-text">Drag & drop or <strong>click to browse</strong> · Files are <strong>AI-tagged automatically</strong></div>
    </div>
    <div class="upload-progress" id="upload-progress">
      <div class="progress-label" id="progress-label">Uploading...</div>
      <div class="progress-bar-track"><div class="progress-bar-fill" id="progress-fill"></div></div>
    </div>

    <!-- Filter bar -->
    <div class="filter-bar">
      <input type="text" placeholder="Filter files…" value="${filterQuery}" oninput="setFilter(this.value)" />
      ${allTags.map(t=>`<button class="filter-tag-btn ${t===activeTagFilter?'active':''}" onclick="setTagFilter('${t}')">#${t}</button>`).join('')}
      ${activeTagFilter||filterQuery?`<button class="btn btn-ghost btn-sm" onclick="clearFilters()">✕ Clear</button>`:''}
    </div>

    <div class="table-wrap">
      <div class="table-header">
        <span>Objects ${filterQuery||activeTagFilter?`(${objects.length} of ${allObjects.length})`:`(${allObjects.length})`}</span>
        <span style="font-size:.68rem">${fmtSize(totalSize)}</span>
      </div>
      ${objects.length === 0 ? `<div class="empty-state"><div class="empty-state-icon">📭</div><div style="font-size:.82rem">No files match your filter.</div></div>` : `
      <table>
        <thead><tr>
          <th>Object Key</th><th>Tags</th><th>Size</th><th>ETag</th><th>Modified</th><th style="text-align:right">Actions</th>
        </tr></thead>
        <tbody>
          ${objects.map(o => `<tr>
            <td><div class="file-name"><span style="font-size:18px">${fileIcon(o.name)}</span>${o.name} <span class="file-ext">${o.name.split('.').pop()}</span></div></td>
            <td>${renderTags(name, o.name, o.tags)}</td>
            <td><span class="size-badge">${fmtSize(o.size)}</span></td>
            <td><span class="hash-code">${o.etag}</span></td>
            <td style="color:var(--muted);font-size:.72rem">${o.modified}</td>
            <td><div class="actions">
              <button class="btn btn-ghost btn-sm" title="Preview" onclick="previewFile('${name}','${o.name}')">👁</button>
              <button class="btn btn-purple btn-sm" title="Presigned Link" onclick="openLinkModal('${name}','${o.name}')">🔗</button>
              <button class="btn btn-ghost btn-sm" title="Download" onclick="downloadObject('${name}','${o.name}')">⬇</button>
              <button class="btn btn-danger btn-sm" title="Delete" onclick="deleteObject('${name}','${o.name}')">✕</button>
            </div></td>
          </tr>`).join('')}
        </tbody>
      </table>`}
    </div>

    <div class="event-log">
      <div class="event-log-header">⚡ Event Log <span style="margin-left:auto;opacity:.5">${(meta.events||[]).length} events</span></div>
      ${(meta.events||[]).slice(0,12).map(e=>`<div class="event-entry">
        <span class="event-time">${e.time}</span>
        <span class="event-action action-${e.action}">${e.action}</span>
        <span class="event-detail">${e.detail}</span>
      </div>`).join('')||'<div style="padding:18px;color:var(--muted);font-size:.78rem;text-align:center">No events yet</div>'}
    </div>
  `;
}

function renderTags(bucket, name, tags) {
  if (!tags || tags.length === 0) return `<span class="tag tag-loading">analyzing…</span>`;
  return tags.map(t => `<span class="tag tag-ai" onclick="setTagFilter('${t}')" title="Filter by this tag">${t}</span>`).join('');
}

function setFilter(q) { filterQuery = q; renderBucket(currentBucket); }
function setTagFilter(t) { activeTagFilter = activeTagFilter===t ? null : t; renderBucket(currentBucket); }
function clearFilters() { filterQuery=''; activeTagFilter=null; renderBucket(currentBucket); }
function showPrompt() { $('main-content').innerHTML=`<div class="select-bucket-prompt"><div class="icon">🗄</div><p>Select a bucket from the sidebar or create one to get started.</p></div>`; }

// ── Upload ────────────────────────────────────────────────────────────────────
function handleDrop(e) { e.preventDefault(); $('upload-zone').classList.remove('drag-over'); uploadFiles(Array.from(e.dataTransfer.files)); }
function handleFileSelect(e) { uploadFiles(Array.from(e.target.files)); e.target.value=''; }

async function uploadFiles(files) {
  if (!currentBucket) { toast('❌ Select a bucket first','error'); return; }
  for (let i=0; i<files.length; i++) {
    const file = files[i];
    showProgress(`Uploading ${file.name}… (${i+1}/${files.length})`, (i/files.length)*100);
    const fd = new FormData(); fd.append('file', file);
    try {
      const r = await fetch(`/api/buckets/${currentBucket}/objects`, {method:'POST', body:fd});
      const data = await r.json();
      if (!data.ok) toast('❌ Upload failed: '+data.error,'error');
    } catch(e) { toast('❌ Upload error','error'); }
  }
  showProgress('Done!', 100);
  setTimeout(hideProgress, 600);
  toast(`✅ ${files.length} file(s) uploaded — AI tagging in background…`, 'success');
  await refresh();
  // Poll for tags
  setTimeout(refresh, 3000);
  setTimeout(refresh, 7000);
}
function showProgress(label, pct) { const p=$('upload-progress'); if(!p)return; p.classList.add('visible'); $('progress-label').textContent=label; $('progress-fill').style.width=pct+'%'; }
function hideProgress() { const p=$('upload-progress'); if(p)p.classList.remove('visible'); }

// ── Preview ───────────────────────────────────────────────────────────────────
async function previewFile(bucket, name) {
  const ext = name.split('.').pop().toLowerCase();
  const url = `/api/buckets/${bucket}/objects/${encodeURIComponent(name)}/download`;
  
  $('modal-title').textContent = name;
  $('modal-download-btn').onclick = () => downloadObject(bucket, name);
  
  const obj = (meta.buckets[bucket]||[]).find(o=>o.name===name);
  const tags = obj?.tags||[];
  
  const imageExts = ['png','jpg','jpeg','gif','webp','svg','bmp'];
  const textExts = ['txt','md','py','js','ts','json','csv','html','css','sh','yaml','yml','xml','log','env','gitignore','toml','ini','cfg','conf','sql','r','java','c','cpp','h','go','rs','swift'];
  const videoExts = ['mp4','webm','mov','ogg'];
  const audioExts = ['mp3','wav','ogg','m4a','flac'];
  
  let bodyHTML = '';
  
  if (ext === 'pdf') {
    bodyHTML = `<iframe class="preview-pdf" src="${url}"></iframe>`;
  } else if (imageExts.includes(ext)) {
    bodyHTML = `<img class="preview-image" src="${url}" alt="${name}"/>`;
  } else if (videoExts.includes(ext)) {
    bodyHTML = `<video class="preview-video" controls src="${url}"></video>`;
  } else if (audioExts.includes(ext)) {
    bodyHTML = `<audio class="preview-audio" controls src="${url}"></audio>`;
  } else if (textExts.includes(ext)) {
    bodyHTML = `<div style="width:100%;text-align:center;color:var(--muted);font-size:.75rem">Loading…</div>`;
  } else {
    bodyHTML = `<div class="preview-unsupported">🗂<br><br>No preview available for .${ext} files.<br><br><button class="btn btn-primary" onclick="downloadObject('${bucket}','${name}')">⬇ Download to view</button></div>`;
  }
  
  if (tags.length) {
    bodyHTML += `<div class="modal-tags">${tags.map(t=>`<span class="tag tag-ai">${t}</span>`).join('')}</div>`;
  }
  
  $('modal-body').innerHTML = bodyHTML;
  $('preview-modal').classList.add('visible');
  document.body.style.overflow = 'hidden';
  
  // Load text files
  if (textExts.includes(ext)) {
    try {
      const r = await fetch(url);
      const text = await r.text();
      const preview = text.slice(0, 8000);
      $('modal-body').innerHTML = `<pre class="preview-text">${escapeHtml(preview)}${text.length>8000?'\n\n… (truncated)':''}</pre>` + (tags.length?`<div class="modal-tags">${tags.map(t=>`<span class="tag tag-ai">${t}</span>`).join('')}</div>`:'');
    } catch(e) {
      $('modal-body').innerHTML = `<div class="preview-unsupported">Could not load file content.</div>`;
    }
  }
  
  // Log GET
  await api('POST', `/buckets/${bucket}/log`, {action:'GET', detail:`${bucket}/${name} (preview)`});
}
function closeModal() { $('preview-modal').classList.remove('visible'); document.body.style.overflow=''; }
function escapeHtml(t) { return t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

// ── Presigned Links ──────────────────────────────────────────────────────────
function openLinkModal(bucket, name) {
  linkTarget = {bucket, name};
  $('link-box').textContent = 'Click a duration below to generate link…';
  $('link-meta').textContent = '';
  $('link-modal').classList.add('visible');
  document.body.style.overflow = 'hidden';
}
function closeLinkModal() { $('link-modal').classList.remove('visible'); document.body.style.overflow=''; }

async function generateLink(hours) {
  if (!linkTarget) return;
  const r = await api('POST', '/presign', {bucket: linkTarget.bucket, name: linkTarget.name, hours});
  if (r.ok) {
    const link = `${window.location.origin}/share/${r.token}`;
    $('link-box').textContent = link;
    $('link-meta').textContent = `Expires in ${hours} hour${hours>1?'s':''} · Click link to copy`;
    toast('🔗 Link generated — click to copy','info');
  } else toast('❌ '+r.error,'error');
}

async function copyLink() {
  const text = $('link-box').textContent;
  if (text.startsWith('Click')) return;
  try { await navigator.clipboard.writeText(text); toast('📋 Link copied!','success'); }
  catch(e) { toast('Select and copy the link manually','info'); }
}

// ── Object operations ─────────────────────────────────────────────────────────
function downloadObject(bucket, name) {
  window.open(`/api/buckets/${bucket}/objects/${encodeURIComponent(name)}/download`,'_blank');
  toast('⬇ Downloading '+name,'success');
}
async function deleteObject(bucket, name) {
  if (!confirm(`Delete "${name}"?`)) return;
  const r = await api('DELETE', `/buckets/${bucket}/objects/${encodeURIComponent(name)}`);
  if (r.ok) { toast('🗑 Deleted','success'); await refresh(); }
  else toast('❌ '+r.error,'error');
}

// ── Utils ─────────────────────────────────────────────────────────────────────
function fmtSize(b) { if(!b)return'0 B'; const k=1024,s=['B','KB','MB','GB']; const i=Math.floor(Math.log(b)/Math.log(k)); return(b/Math.pow(k,i)).toFixed(1)+' '+s[i]; }
function fileIcon(n) { const e=n.split('.').pop().toLowerCase(); const m={pdf:'📄',png:'🖼',jpg:'🖼',jpeg:'🖼',gif:'🖼',svg:'🖼',webp:'🖼',mp4:'🎬',mov:'🎬',mp3:'🎵',wav:'🎵',zip:'📦',tar:'📦',gz:'📦',json:'📋',csv:'📊',py:'🐍',js:'📜',ts:'📜',html:'🌐',css:'🎨',md:'📝',txt:'📝',exe:'⚙️',sh:'⚙️',ipynb:'📓',pkl:'🤖',h5:'🤖',pt:'🤖',model:'🤖'}; return m[e]||'📁'; }
function toast(msg, type='success') { const t=$('toast'); t.textContent=msg; t.className='show '+type; clearTimeout(t._timer); t._timer=setTimeout(()=>{t.className=''},3200); }

// ── Init ──────────────────────────────────────────────────────────────────────
$('bucket-input').addEventListener('keydown', e => { if(e.key==='Enter') createBucket(); });
document.addEventListener('keydown', e => { if(e.key==='Escape'){closeModal();closeLinkModal();} });
refresh();
setInterval(refresh, 6000);
</script>
</body>
</html>"""

# ── HTTP Handler ──────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass

    def send_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", ""):
            body = HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", len(body))
            self.end_headers()
            self.wfile.write(body); return

        if path == "/api/state":
            state = get_state()
            state["ai_enabled"] = bool(os.environ.get("ANTHROPIC_API_KEY"))
            self.send_json(state); return

        parts = path.split("/")

        # Presigned share link: /share/{token}
        if len(parts) == 3 and parts[1] == "share":
            token = parts[2]
            entry = PRESIGNED.get(token)
            if not entry:
                self.send_response(404); self.end_headers()
                self.wfile.write(b"Link not found or expired"); return
            if datetime.now() > entry["expires"]:
                del PRESIGNED[token]
                self.send_response(410); self.end_headers()
                self.wfile.write(b"Link expired"); return
            fpath = STORAGE_ROOT / entry["bucket"] / entry["name"]
            if not fpath.exists():
                self.send_response(404); self.end_headers()
                self.wfile.write(b"File not found"); return
            data = fpath.read_bytes()
            mime, _ = mimetypes.guess_type(entry["name"])
            mime = mime or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Disposition", f'attachment; filename="{entry["name"]}"')
            self.send_header("Content-Length", len(data))
            self.end_headers()
            self.wfile.write(data)
            meta = load_metadata()
            log_event(meta, "LINK", f"presigned download: {entry['bucket']}/{entry['name']}")
            save_metadata(meta); return

        # Download: /api/buckets/{bucket}/objects/{name}/download
        if len(parts) >= 7 and parts[1]=="api" and parts[2]=="buckets" and parts[4]=="objects" and parts[6]=="download":
            bucket, name = parts[3], unquote(parts[5])
            fpath = STORAGE_ROOT / bucket / name
            if not fpath.exists(): self.send_json({"error":"Not found"},404); return
            data = fpath.read_bytes()
            mime, _ = mimetypes.guess_type(name)
            mime = mime or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", len(data))
            self.end_headers()
            self.wfile.write(data)
            m = load_metadata()
            log_event(m, "GET", f"{bucket}/{name}")
            save_metadata(m); return

        self.send_json({"error":"Not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", 0))
        body_raw = self.rfile.read(length) if length else b""
        parts = path.split("/")

        # Create bucket
        if path == "/api/buckets":
            try:
                data = json.loads(body_raw)
                name = data.get("name","").strip().lower()
                if not name or not all(c.isalnum() or c=='-' for c in name):
                    self.send_json({"error":"Invalid bucket name"}); return
                bdir = STORAGE_ROOT / name
                if bdir.exists(): self.send_json({"error":"Bucket already exists"}); return
                bdir.mkdir()
                m = load_metadata(); log_event(m,"CREATE",f"bucket/{name}"); save_metadata(m)
                self.send_json({"ok":True})
            except Exception as e: self.send_json({"error":str(e)})
            return

        # Generate presigned link: /api/presign
        if path == "/api/presign":
            try:
                data = json.loads(body_raw)
                bucket, name, hours = data["bucket"], data["name"], int(data.get("hours",1))
                fpath = STORAGE_ROOT / bucket / name
                if not fpath.exists(): self.send_json({"error":"File not found"}); return
                token = secrets.token_urlsafe(24)
                expires = datetime.now() + timedelta(hours=hours)
                PRESIGNED[token] = {"bucket":bucket,"name":name,"expires":expires}
                m = load_metadata(); log_event(m,"LINK",f"presigned URL created: {bucket}/{name} ({hours}h)"); save_metadata(m)
                self.send_json({"ok":True,"token":token,"expires":expires.isoformat()})
            except Exception as e: self.send_json({"error":str(e)})
            return

        # Log event (from frontend): /api/buckets/{bucket}/log
        if len(parts)==5 and parts[1]=="api" and parts[2]=="buckets" and parts[4]=="log":
            try:
                data = json.loads(body_raw)
                m = load_metadata(); log_event(m, data.get("action","GET"), data.get("detail","")); save_metadata(m)
                self.send_json({"ok":True})
            except: self.send_json({"ok":True})
            return

        # Upload object: /api/buckets/{bucket}/objects
        if len(parts)==5 and parts[1]=="api" and parts[2]=="buckets" and parts[4]=="objects":
            bucket = parts[3]
            bdir = STORAGE_ROOT / bucket
            if not bdir.exists(): self.send_json({"error":"Bucket not found"},404); return

            ctype = self.headers.get("Content-Type","")
            if "multipart/form-data" not in ctype: self.send_json({"error":"Expected multipart"}); return

            boundary = ctype.split("boundary=")[-1].encode()
            parts_data = body_raw.split(b"--" + boundary)
            saved_files = []
            for part in parts_data[1:]:
                if part.strip() in (b"",b"--",b"--\r\n"): continue
                if b"\r\n\r\n" not in part: continue
                header_raw, _, file_data = part.partition(b"\r\n\r\n")
                if file_data.endswith(b"\r\n"): file_data = file_data[:-2]
                hdr = header_raw.decode(errors="ignore")
                if 'filename="' not in hdr: continue
                fname = Path(hdr.split('filename="')[1].split('"')[0]).name
                if not fname: continue
                fpath = bdir / fname
                fpath.write_bytes(file_data)
                m = load_metadata()
                log_event(m,"PUT",f"{bucket}/{fname} ({len(file_data):,} bytes)")
                # Init tags as empty so UI shows "analyzing"
                key = f"{bucket}/{fname}"
                m.setdefault("tags",{})[key] = []
                save_metadata(m)
                saved_files.append((fname, fpath))

            # AI tag in background thread
            def tag_all():
                for fname, fpath in saved_files:
                    key = f"{bucket}/{fname}"
                    tags = ai_tag_file(bucket, fname, fpath)
                    m = load_metadata()
                    m.setdefault("tags",{})[key] = tags
                    log_event(m,"TAG",f"{bucket}/{fname} → {', '.join(tags)}")
                    save_metadata(m)
            threading.Thread(target=tag_all, daemon=True).start()

            self.send_json({"ok":True,"saved":len(saved_files)})
            return

        self.send_json({"error":"Not found"},404)

    def do_DELETE(self):
        path = urlparse(self.path).path
        parts = path.split("/")

        # Delete bucket
        if len(parts)==4 and parts[1]=="api" and parts[2]=="buckets":
            bucket = parts[3]
            bdir = STORAGE_ROOT / bucket
            if not bdir.exists(): self.send_json({"error":"Bucket not found"},404); return
            shutil.rmtree(bdir)
            # Remove tags for this bucket
            m = load_metadata()
            m["tags"] = {k:v for k,v in m.get("tags",{}).items() if not k.startswith(bucket+"/")}
            log_event(m,"DROP",f"bucket/{bucket}"); save_metadata(m)
            self.send_json({"ok":True}); return

        # Delete object
        if len(parts)==6 and parts[1]=="api" and parts[2]=="buckets" and parts[4]=="objects":
            bucket, name = parts[3], unquote(parts[5])
            fpath = STORAGE_ROOT / bucket / name
            if not fpath.exists(): self.send_json({"error":"Object not found"},404); return
            fpath.unlink()
            m = load_metadata()
            m.get("tags",{}).pop(f"{bucket}/{name}", None)
            log_event(m,"DELETE",f"{bucket}/{name}"); save_metadata(m)
            self.send_json({"ok":True}); return

        self.send_json({"error":"Not found"},404)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin","*")
        self.send_header("Access-Control-Allow-Methods","GET,POST,DELETE,OPTIONS")
        self.end_headers()


if __name__ == "__main__":
    PORT = 8080
    has_ai = bool(os.environ.get("ANTHROPIC_API_KEY"))
    print(f"""
╔══════════════════════════════════════════════════════════╗
║          LocalCloud v2 — Storage Dashboard               ║
║       File Preview · Search · Presigned URLs · AI        ║
╠══════════════════════════════════════════════════════════╣
║  🌐  http://localhost:{PORT}                               ║
║  📁  Storage: ./localcloud-storage/                      ║
║  ✨  AI Tagging: {"✅ enabled (ANTHROPIC_API_KEY found)" if has_ai else "⚠️  set ANTHROPIC_API_KEY to enable"}
╚══════════════════════════════════════════════════════════╝

  New in v2:
  👁  File preview  — images, PDFs, text, video, audio in-browser
  🔍  Global search — search filenames + AI tags across all buckets
  🔗  Presigned URLs — shareable expiring links (like S3 presigned)
  ✨  AI auto-tagging — Claude analyzes every file you upload

  Press Ctrl+C to stop
""")
    server = HTTPServer(("", PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 LocalCloud stopped.")