import sys, io, os, time, hashlib, threading, urllib.parse, base64
from pathlib import Path

import requests
from flask import Flask, jsonify, request, send_from_directory, Response as FlaskResponse

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace", line_buffering=True)

app = Flask(__name__, static_folder=os.path.dirname(os.path.abspath(__file__)), static_url_path="")

@app.after_request
def add_cors(r):
    r.headers["Access-Control-Allow-Origin"]  = "*"
    r.headers["Access-Control-Allow-Headers"] = "Content-Type"
    r.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return r

SITES = {
    "yandere":  {"name": "yande.re",  "base_url": "https://yande.re",           "api_type": "moebooru", "page_limit": 100},
    "danbooru": {"name": "Danbooru",  "base_url": "https://danbooru.donmai.us", "api_type": "danbooru", "page_limit": 200},
    "konachan": {"name": "Konachan",  "base_url": "https://konachan.com",       "api_type": "moebooru", "page_limit": 100},
    "gelbooru": {"name": "Gelbooru",  "base_url": "https://gelbooru.com",       "api_type": "gelbooru", "page_limit": 100},
}

HEADERS = {"User-Agent": "BooruScraper/4.0"}

ALLOWED_PROXY_DOMAINS = (
    "yande.re", "danbooru.donmai.us", "cdn.donmai.us",
    "konachan.com", "konachan.net", "gelbooru.com",
)

download_state = {
    "running": False, "paused": False,
    "done": 0, "failed": 0, "skipped": 0, "bytes": 0,
    "current_file": "", "queue": [], "queue_index": 0, "log": [],
}
state_lock = threading.Lock()


def log(msg: str):
    with state_lock:
        download_state["log"].append(msg)
        if len(download_state["log"]) > 500:
            download_state["log"] = download_state["log"][-500:]

def _abs(base: str, url: str) -> str:
    if not url:
        return ""
    if url.startswith("http"):
        return url
    return base.rstrip("/") + "/" + url.lstrip("/")


def _fetch_moebooru(base, tags, page, limit, auth):
    params = {"tags": tags, "page": page, "limit": limit}
    if auth.get("login") and auth.get("api_key"):
        params.update({"login": auth["login"], "api_key": auth["api_key"]})
    r = requests.get(f"{base}/post.json", params=params, headers=HEADERS, timeout=15)
    if not r.ok:
        return []
    data = r.json()
    posts = data if isinstance(data, list) else []
    for p in posts:
        for key in ("file_url", "jpeg_url", "preview_url", "sample_url"):
            if p.get(key) and not p[key].startswith("http"):
                p[key] = _abs(base, p[key])
    return posts


def _fetch_danbooru(base, tags, page, limit, auth):
    params = {"tags": tags, "page": page, "limit": limit}
    if auth.get("login") and auth.get("api_key"):
        params.update({"login": auth["login"], "api_key": auth["api_key"]})
    r = requests.get(f"{base}/posts.json", params=params, headers=HEADERS, timeout=15)
    if not r.ok:
        return []
    data = r.json()
    return data if isinstance(data, list) else []


def _fetch_gelbooru(base, tags, page, limit, auth):
    params = {"page": "dapi", "s": "post", "q": "index",
              "json": 1, "tags": tags, "pid": page - 1, "limit": limit}
    if auth.get("login") and auth.get("api_key"):
        params.update({"api_key": auth["api_key"], "user_id": auth["login"]})
    r = requests.get(f"{base}/index.php", params=params, headers=HEADERS, timeout=15)
    if not r.ok:
        r = requests.get(f"{base}/", params=params, headers=HEADERS, timeout=15)
    if not r.ok:
        return []
    try:
        data = r.json()
    except Exception:
        return []
    if isinstance(data, list):
        posts = data
    elif isinstance(data, dict):
        posts = data.get("post") or data.get("posts") or []
    else:
        return []
    for p in posts:
        if not p.get("file_url") and p.get("directory") and p.get("image"):
            d, img = p["directory"], p["image"]
            h   = p.get("hash", "")
            ext = img.rsplit(".", 1)[-1] if "." in img else "jpg"
            file_url = _abs(base, f"images/{d}/{img}")
            p["file_url"]    = file_url
            p["preview_url"] = _abs(base, f"thumbnails/{d}/thumbnail_{h}.{ext}")
            p["sample_url"]  = _abs(base, f"samples/{d}/sample_{h}.{ext}") if p.get("sample") else file_url
        else:
            for key in ("file_url", "preview_url", "sample_url"):
                if p.get(key) and not str(p[key]).startswith("http"):
                    p[key] = _abs(base, str(p[key]))
    return posts


def _fetch_szurubooru(base, tags, page, limit, auth):
    headers = {**HEADERS, "Accept": "application/json"}
    if auth.get("login") and auth.get("api_key"):
        creds = base64.b64encode(f"{auth['login']}:{auth['api_key']}".encode()).decode()
        headers["Authorization"] = f"Basic {creds}"
    offset = (page - 1) * limit
    params = {"query": tags, "offset": offset, "limit": limit}
    r = requests.get(f"{base}/api/posts", params=params, headers=headers, timeout=15)
    if not r.ok:
        return []
    return [
        {
            "id":          p.get("id"),
            "file_url":    _abs(base, p.get("contentUrl", "")),
            "preview_url": _abs(base, p.get("thumbnailUrl", "")),
            "sample_url":  _abs(base, p.get("contentUrl", "")),
            "tags":        " ".join((t.get("names") or [""])[0] for t in p.get("tags", [])),
            "rating":      p.get("safety", "safe"),
            "width":       p.get("canvasWidth", 0),
            "height":      p.get("canvasHeight", 0),
            "file_size":   p.get("fileSize", 0),
            "md5":         p.get("checksumMD5", "") or p.get("checksum", ""),
        }
        for p in r.json().get("results", [])
    ]


def _fetch_shimmie2(base, tags, page, limit):
    import xml.etree.ElementTree as ET

    endpoints = [
        f"{base}/api/danbooru/find_posts",
        f"{base}/index.php",
    ]
    params_list = [
        {"tags": tags, "page": page, "limit": limit},
        {"q": "/api/danbooru/find_posts", "tags": tags, "page": page, "limit": limit},
    ]

    for endpoint, params in zip(endpoints, params_list):
        try:
            r = requests.get(endpoint, params=params, headers=HEADERS, timeout=15)
            if not r.ok:
                continue
            if b"<!DOCTYPE" in r.content[:50] or b"<html" in r.content[:50].lower():
                continue
            root  = ET.fromstring(r.content)
            items = root.findall("tag") or root.findall("post")
            if items:
                return [
                    {
                        "id":          item.get("id"),
                        "file_url":    _abs(base, item.get("file_url", "")),
                        "preview_url": _abs(base, item.get("preview_url", "")),
                        "sample_url":  _abs(base, item.get("sample_url") or item.get("file_url") or ""),
                        "tags":        item.get("tags", ""),
                        "rating":      item.get("rating", "s"),
                        "width":       int(item.get("width") or 0),
                        "height":      int(item.get("height") or 0),
                        "md5":         item.get("md5", ""),
                    }
                    for item in items
                ]
        except ET.ParseError:
            continue
        except Exception:
            continue
    return []


def fetch_posts_page(site_key: str, tags: str, page: int, auth: dict = None) -> list:
    site  = SITES[site_key]
    base  = site["base_url"]
    limit = site["page_limit"]
    api   = site["api_type"]
    auth  = auth or {}
    try:
        if api == "moebooru":   return _fetch_moebooru(base, tags, page, limit, auth)
        if api == "danbooru":   return _fetch_danbooru(base, tags, page, limit, auth)
        if api == "gelbooru":   return _fetch_gelbooru(base, tags, page, limit, auth)
        if api == "szurubooru": return _fetch_szurubooru(base, tags, page, limit, auth)
        if api == "shimmie2":   return _fetch_shimmie2(base, tags, page, limit)
        return []
    except Exception as e:
        log(f"[ERROR] fetch page {page} ({site_key}): {e}")
        return []

def best_url(post: dict, api_type: str) -> tuple:
    if api_type == "moebooru":
        url = post.get("file_url") or post.get("jpeg_url", "")
    else:
        url = post.get("file_url", "")
    url = url or ""
    if not url:
        return "", ""
    ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
    return url, ext


def normalize_rating(raw) -> str:
    r = (raw or "s").lower().strip()
    if r in ("s", "safe", "g", "general"):              return "s"
    if r in ("q", "questionable", "sensitive", "sketchy"): return "q"
    if r in ("e", "explicit", "unsafe"):                return "e"
    return "s"


def sizeof_fmt(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024.0:
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} TB"


def build_filename(post: dict, template: str) -> str:
    pid = post.get("id")
    if not template:
        return str(pid) if pid is not None else "unknown"

    def sanitize(s: str) -> str:
        for ch in '/\\:<>"|?*':
            s = s.replace(ch, "_")
        return (s or "")[:64]

    def first_tag(raw) -> str:
        parts = (str(raw) if raw else "").strip().split()
        return parts[0] if parts else ""

    def all_tags(raw) -> str:
        parts = (str(raw) if raw else "").strip().split()
        return sanitize("_".join(parts)) if parts else ""

    tokens = {
        "id":         str(pid) if pid is not None else "unknown",
        "rating":     normalize_rating(post.get("rating")),
        "width":      str(post.get("image_width") or post.get("width") or 0),
        "height":     str(post.get("image_height") or post.get("height") or 0),
        "md5":        post.get("md5") or "",
        "artist":     sanitize(first_tag(post.get("tag_string_artist") or post.get("author") or "")),
        "artists":    all_tags(post.get("tag_string_artist") or post.get("author") or ""),
        "character":  sanitize(first_tag(post.get("tag_string_character") or "")),
        "characters": all_tags(post.get("tag_string_character") or ""),
        "series":     sanitize(first_tag(post.get("tag_string_copyright") or "")),
        "all_series": all_tags(post.get("tag_string_copyright") or ""),
        "tags":       all_tags(post.get("tag_string") or post.get("tags") or ""),
    }
    try:
        result = template.format(**tokens)
    except (KeyError, ValueError):
        return str(pid) if pid is not None else "unknown"
    result = result.strip("_- ")
    return result or (str(pid) if pid is not None else "unknown")


def file_hash(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def post_to_dict(p: dict, api_type: str) -> dict:
    url, ext = best_url(p, api_type)
    if api_type == "danbooru":
        preview_url = p.get("preview_file_url") or url
        sample_url  = p.get("large_file_url") or url
    else:
        preview_url = p.get("preview_url") or p.get("sample_url") or url
        sample_url  = p.get("sample_url") or url
    return {
        "id":          p.get("id"),
        "preview_url": preview_url,
        "file_url":    url,
        "sample_url":  sample_url,
        "ext":         ext,
        "width":       p.get("image_width") or p.get("width"),
        "height":      p.get("image_height") or p.get("height"),
        "file_size":   p.get("file_size"),
        "rating":      normalize_rating(p.get("rating")),
        "tags":        p.get("tag_string") or p.get("tags", ""),
        "md5":         p.get("md5", ""),
    }


def _passes_filters(p, rating_order, min_rating, max_rating, blacklist, min_width, min_height):
    r = normalize_rating(p.get("rating"))
    if rating_order.get(r, 0) < rating_order.get(min_rating, 0): return False
    if rating_order.get(r, 0) > rating_order.get(max_rating, 2): return False
    if blacklist:
        pt = set((p.get("tag_string") or p.get("tags", "")).split())
        if pt & blacklist: return False
    w = p.get("image_width")  or p.get("width")  or 0
    h = p.get("image_height") or p.get("height") or 0
    if min_width  and w and w < min_width:  return False
    if min_height and h and h < min_height: return False
    return True

def download_worker(site_key, tags, output_dir,
                    limit, min_rating, max_rating,
                    skip_existing, delay,
                    download_videos, sort_by_rating,
                    retries, blacklist,
                    min_width, min_height,
                    auth, filename_template,
                    dedup, known_hashes):

    site         = SITES[site_key]
    api_type     = site["api_type"]
    out          = Path(output_dir)
    rating_order = {"s": 0, "q": 1, "e": 2}
    rating_names = {"s": "safe", "q": "questionable", "e": "explicit"}

    out.mkdir(parents=True, exist_ok=True)
    log(f"Starting: {site['name']} | tags: {tags}")
    log(f"Output: {out.resolve()}")
    if blacklist:         log(f"Blacklist: {', '.join(blacklist)}")
    if min_width:         log(f"Min res: {min_width}x{min_height}")
    if filename_template: log(f"Template: {filename_template}")
    if dedup:             log(f"Dedup: on ({len(known_hashes)} known)")
    if auth.get("login"): log(f"Auth: {auth['login']}")

    page, downloaded, total_bytes = 1, 0, 0

    while True:
        with state_lock:
            if not download_state["running"]:
                log("Stopped.")
                break

        while True:
            with state_lock:
                paused  = download_state["paused"]
                running = download_state["running"]
            if not running or not paused:
                break
            time.sleep(0.3)

        with state_lock:
            if not download_state["running"]:
                break

        log(f"Fetching page {page}...")
        posts = fetch_posts_page(site_key, tags, page, auth=auth)
        if not posts:
            log("No more posts.")
            break

        for post in posts:
            with state_lock:
                if not download_state["running"]:
                    break

            while True:
                with state_lock:
                    p = download_state["paused"]
                    r = download_state["running"]
                if not r or not p:
                    break
                time.sleep(0.3)

            with state_lock:
                if not download_state["running"]:
                    break

            post_id = post.get("id", "?")
            rating  = normalize_rating(post.get("rating"))

            if not _passes_filters(post, rating_order, min_rating, max_rating,
                                   blacklist, min_width, min_height):
                with state_lock: download_state["skipped"] += 1
                continue

            url, ext = best_url(post, api_type)
            if not url:
                with state_lock: download_state["skipped"] += 1
                continue

            if ext in (".webm", ".mp4", ".swf") and not download_videos:
                with state_lock: download_state["skipped"] += 1
                continue

            dest_dir = out / rating_names.get(rating, "safe") if sort_by_rating else out
            dest_dir.mkdir(parents=True, exist_ok=True)

            stem     = build_filename(post, filename_template)
            filename = dest_dir / f"{stem}{ext}"

            if skip_existing and filename.exists():
                with state_lock:
                    download_state["skipped"] += 1
                    download_state["done"]    += 1
                continue

            if dedup and post.get("md5") and post["md5"] in known_hashes:
                with state_lock: download_state["skipped"] += 1
                continue

            with state_lock:
                download_state["current_file"] = f"{stem}{ext}"

            success = False
            for attempt in range(1, retries + 1):
                try:
                    r = requests.get(url, headers={**HEADERS, "Referer": url},
                                     timeout=60, stream=True)
                    if r.ok:
                        with open(filename, "wb") as f:
                            for chunk in r.iter_content(65536):
                                f.write(chunk)
                        file_size    = filename.stat().st_size
                        total_bytes += file_size
                        downloaded  += 1
                        if dedup:
                            known_hashes.add(post.get("md5") or file_hash(filename))
                        log(f"  ✓ [{post_id}] {ext[1:].upper()} {sizeof_fmt(file_size)}")
                        with state_lock:
                            download_state["done"]  += 1
                            download_state["bytes"]  = total_bytes
                        success = True
                        break
                    log(f"  ✗ [{post_id}] HTTP {r.status_code} (attempt {attempt}/{retries})")
                except Exception as e:
                    log(f"  ✗ [{post_id}] {e} (attempt {attempt}/{retries})")
                if attempt < retries:
                    time.sleep(2 ** attempt)

            if not success:
                log(f"  ✗ [{post_id}] gave up after {retries} attempts")
                with state_lock: download_state["failed"] += 1
                if filename.exists():
                    filename.unlink()

            if limit > 0 and downloaded >= limit:
                break
            time.sleep(delay)

        if limit > 0 and downloaded >= limit:
            log(f"Limit of {limit} reached.")
            break
        if len(posts) < site["page_limit"]:
            log("Last page. Done!")
            break
        page += 1
        time.sleep(delay)

    with state_lock:
        download_state["current_file"] = ""
    log(f"Summary: {downloaded} downloaded, {sizeof_fmt(total_bytes)}")

def queue_runner(jobs: list, s: dict):
    known_hashes = set()
    for i, job in enumerate(jobs):
        with state_lock:
            if not download_state["running"]:
                log("Queue stopped.")
                break
            download_state["queue_index"] = i

        sk      = job["site"]
        tags    = job["tags"]
        if sk == "custom" and SITES.get("custom", {}).get("base_url"):
            folder_name = urllib.parse.urlparse(SITES["custom"]["base_url"]).netloc or "custom"
        else:
            folder_name = sk
        out_dir = str(Path(s["output_dir"]) / folder_name / tags.replace(" ", "_"))
        log(f"\n[Queue {i+1}/{len(jobs)}] {sk} — {tags}")

        download_worker(
            site_key=sk, tags=tags, output_dir=out_dir,
            limit=s["limit"], min_rating=s["min_rating"], max_rating=s["max_rating"],
            skip_existing=s["skip_existing"], delay=s["delay"],
            download_videos=s["download_videos"], sort_by_rating=s["sort_by_rating"],
            retries=s["retries"], blacklist=s["blacklist"],
            min_width=s["min_width"], min_height=s["min_height"],
            auth=s["auth"], filename_template=s["filename_template"],
            dedup=s["dedup"], known_hashes=known_hashes,
        )

    with state_lock:
        download_state["running"]      = False
        download_state["current_file"] = ""
    log("All jobs finished.")

@app.route("/")
def index():
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), "index.html")


@app.route("/api/sites")
def get_sites():
    return jsonify({k: v["name"] for k, v in SITES.items()})


@app.route("/api/preview")
def preview():
    site_key    = request.args.get("site", "yandere")
    tags        = request.args.get("tags", "")
    page        = int(request.args.get("page", 1))
    per_page    = min(int(request.args.get("per_page", 24)), 100)
    min_rating  = request.args.get("min_rating", "s")
    max_rating  = request.args.get("max_rating", "e")
    blacklist   = set(request.args.get("blacklist", "").split()) - {""}
    min_width   = int(request.args.get("min_width",  0) or 0)
    min_height  = int(request.args.get("min_height", 0) or 0)
    custom_url  = request.args.get("custom_url", "").strip().rstrip("/")
    custom_type = request.args.get("custom_type", "moebooru")
    auth = {
        "login":   request.args.get("auth_login", "").strip(),
        "api_key": request.args.get("auth_api_key", "").strip(),
    }

    if site_key == "custom" and custom_url:
        SITES["custom"] = {"name": custom_url, "base_url": custom_url,
                           "api_type": custom_type, "page_limit": 100}
    elif site_key not in SITES:
        return jsonify({"error": "unknown site"}), 400

    rating_order = {"s": 0, "q": 1, "e": 2}
    api_type     = SITES[site_key]["api_type"]
    page_limit   = SITES[site_key]["page_limit"]
    result, has_more = [], False

    SITES[site_key]["page_limit"] = per_page

    while len(result) < per_page:
        raw = fetch_posts_page(site_key, tags, page, auth=auth)
        if not raw:
            break
        for p in raw:
            if not _passes_filters(p, rating_order, min_rating, max_rating,
                                   blacklist, min_width, min_height):
                continue
            result.append(post_to_dict(p, api_type))
            if len(result) == per_page:
                has_more = True
                break
        break

    SITES[site_key]["page_limit"] = page_limit

    return jsonify({
        "posts":    result,
        "page":     page,
        "per_page": per_page,
        "has_more": len(raw) >= per_page if raw else False,
    })


@app.route("/api/start", methods=["POST"])
def start_download():
    global download_state
    with state_lock:
        if download_state["running"]:
            return jsonify({"error": "already running"}), 400

    data        = request.json
    custom_url  = data.get("custom_url", "").strip().rstrip("/")
    custom_type = data.get("custom_type", "moebooru")
    if custom_url:
        SITES["custom"] = {"name": custom_url, "base_url": custom_url,
                           "api_type": custom_type, "page_limit": 100}

    raw_queue = data.get("queue")
    if raw_queue:
        jobs = raw_queue
    else:
        sk   = data.get("site", "yandere")
        tags = data.get("tags", "")
        if sk not in SITES:
            return jsonify({"error": "unknown site"}), 400
        if not tags.strip():
            return jsonify({"error": "tags required"}), 400
        jobs = [{"site": sk, "tags": tags}]

    shared = {
        "output_dir":        data.get("output_dir", "./booru_downloads"),
        "limit":             int(data.get("limit", 0)),
        "min_rating":        data.get("min_rating", "s"),
        "max_rating":        data.get("max_rating", "e"),
        "skip_existing":     data.get("skip_existing", True),
        "delay":             float(data.get("delay", 1.0)),
        "download_videos":   data.get("download_videos", False),
        "sort_by_rating":    data.get("sort_by_rating", False),
        "retries":           max(1, min(10, int(data.get("retries", 3)))),
        "blacklist":         set(t.strip() for t in data.get("blacklist", "").split() if t.strip()),
        "min_width":         int(data.get("min_width", 0) or 0),
        "min_height":        int(data.get("min_height", 0) or 0),
        "auth":              {"login": data.get("auth_login", "").strip(),
                              "api_key": data.get("auth_api_key", "").strip()},
        "filename_template": data.get("filename_template", "").strip(),
        "dedup":             data.get("dedup", False),
    }

    with state_lock:
        download_state = {
            "running": True, "paused": False,
            "done": 0, "failed": 0, "skipped": 0, "bytes": 0,
            "current_file": "",
            "queue": [f"{j['site']}:{j['tags']}" for j in jobs],
            "queue_index": 0, "log": [],
        }

    threading.Thread(target=queue_runner, args=(jobs, shared), daemon=True).start()
    return jsonify({"ok": True, "jobs": len(jobs)})


@app.route("/api/pause", methods=["POST"])
def pause_download():
    with state_lock:
        download_state["paused"] = not download_state["paused"]
        paused = download_state["paused"]
    return jsonify({"paused": paused})


@app.route("/api/stop", methods=["POST"])
def stop_download():
    with state_lock:
        download_state["running"] = False
        download_state["paused"]  = False
    return jsonify({"ok": True})


@app.route("/api/status")
def status():
    with state_lock:
        s = dict(download_state)
        s["queue_total"] = len(s.get("queue", []))
    return jsonify(s)


@app.route("/api/autocomplete")
def autocomplete():
    base     = request.args.get("base", "").rstrip("/")
    term     = request.args.get("term", "")
    api_type = request.args.get("api_type", "moebooru")
    auth     = {
        "login":   request.args.get("auth_login", "").strip(),
        "api_key": request.args.get("auth_api_key", "").strip(),
    }
    if not base or not term:
        return jsonify([])

    try:
        if api_type == "szurubooru":
            headers = {**HEADERS, "Accept": "application/json"}
            if auth.get("login") and auth.get("api_key"):
                creds = base64.b64encode(f"{auth['login']}:{auth['api_key']}".encode()).decode()
                headers["Authorization"] = f"Basic {creds}"
            r = requests.get(f"{base}/api/tags",
                             params={"query": f"{term}*", "limit": 10},
                             headers=headers, timeout=10)
            if r.ok:
                return jsonify([
                    {"name": (t.get("names") or [""])[0], "count": t.get("usages", 0)}
                    for t in r.json().get("results", [])
                    if (t.get("names") or [""])[0]
                ])

        elif api_type == "shimmie2":
            import xml.etree.ElementTree as ET
            for endpoint, params in [
                (f"{base}/api/danbooru/find_tags", {"s": term}),
                (f"{base}/index.php", {"q": "/api/danbooru/find_tags", "s": term}),
            ]:
                r = requests.get(endpoint, params=params, headers=HEADERS, timeout=10)
                if not r.ok or b"<html" in r.content[:50].lower():
                    continue
                try:
                    root = ET.fromstring(r.content)
                    tags = [
                        {"name": t.get("name") or t.get("tag", ""), "count": int(t.get("count") or 0)}
                        for t in (root.findall("tag") or root.findall("item"))
                        if t.get("name") or t.get("tag")
                    ]
                    if tags:
                        return jsonify(tags)
                except ET.ParseError:
                    continue

        elif api_type == "gelbooru":
            import xml.etree.ElementTree as ET
            attempts = [
                (f"{base}/index.php", {"page": "autocomplete2", "term": term, "type": "tag_query", "limit": 10}, "json"),
                (f"{base}/index.php", {"page": "dapi", "s": "tag", "q": "index", "name_pattern": f"{term}%", "limit": 10}, "xml"),
                (f"{base}/autocomplete.php", {"q": term}, "json"),
            ]
            for url, params, fmt in attempts:
                try:
                    r = requests.get(url, params=params, headers=HEADERS, timeout=10)
                    if not r.ok: continue
                    if b"<!DOCTYPE" in r.content[:50] or b"<html" in r.content[:100].lower(): continue
                    if fmt == "xml":
                        root = ET.fromstring(r.content)
                        tags = [{"name": t.get("name", ""), "count": int(t.get("count") or 0)}
                                for t in root.findall("tag") if t.get("name")]
                        if tags: return jsonify(tags)
                    else:
                        data = r.json()
                        if isinstance(data, list) and data:
                            tags = [{"name": t.get("value") or t.get("label") or t.get("name") or t.get("tag", ""),
                                     "count": int(t.get("post_count") or t.get("count") or 0)}
                                    for t in data if t.get("value") or t.get("label") or t.get("name") or t.get("tag")]
                            if tags: return jsonify(tags)
                        if isinstance(data, dict):
                            items = data.get("tag") or data.get("tags") or []
                            tags = [{"name": t.get("name", ""), "count": int(t.get("count") or t.get("post_count") or 0)}
                                    for t in items if t.get("name")]
                            if tags: return jsonify(tags)
                except Exception:
                    continue

    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify([])


@app.route("/api/detect")
def detect_site():
    base = request.args.get("url", "").strip().rstrip("/")
    if not base:
        return jsonify({"error": "no url"}), 400

    result = {"url": base, "api_type": None, "confirmed": False, "notes": []}

    probes = [
        ("szurubooru", f"{base}/api/info", {}, "json", lambda r: "postCount" in r.json()),
        ("danbooru",   f"{base}/posts.json", {"limit": 1}, "json", lambda r: isinstance(r.json(), list)),
        ("moebooru",   f"{base}/post.json", {"limit": 1}, "json", lambda r: isinstance(r.json(), list)),
        ("gelbooru",   f"{base}/index.php", {"page":"dapi","s":"post","q":"index","json":1,"limit":1}, "json",
             lambda r: isinstance(r.json(), (dict, list))),
        ("shimmie2",   f"{base}/api/danbooru/find_posts", {"limit": 1}, "xml",
             lambda r: b"<" in r.content[:10] and b"<html" not in r.content[:50].lower()),
    ]

    for api_type, url, params, fmt, check in probes:
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=8)
            if r.ok and check(r):
                result["api_type"]  = api_type
                result["confirmed"] = True
                result["notes"].append(f"matched {api_type} at {url}")
                break
        except Exception as e:
            result["notes"].append(f"{api_type} probe failed: {e}")

    if not result["confirmed"]:
        result["notes"].append("could not detect API type")

    return jsonify(result)


@app.route("/api/proxy")
def proxy():
    raw_qs = request.query_string.decode("utf-8")
    url = next((urllib.parse.unquote(p[4:]) for p in raw_qs.split("&") if p.startswith("url=")), "")
    if not url:
        return jsonify({"error": "no url"}), 400

    custom_site   = SITES.get("custom", {}).get("base_url", "")
    custom_domain = urllib.parse.urlparse(custom_site).netloc if custom_site else ""
    req_custom    = next((urllib.parse.unquote(p[11:]) for p in raw_qs.split("&") if p.startswith("custom_url=")), "")
    req_domain    = urllib.parse.urlparse(req_custom).netloc if req_custom else ""
    allowed       = ALLOWED_PROXY_DOMAINS + tuple(filter(None, [custom_domain, req_domain]))

    if not any(d in url for d in allowed):
        return jsonify({"error": "domain not allowed"}), 403

    try:
        req      = requests.Request("GET", url, headers={**HEADERS, "Referer": url})
        prepared = req.prepare()
        prepared.url = url
        with requests.Session() as sess:
            r = sess.send(prepared, timeout=30, stream=True)

        content_type = r.headers.get("Content-Type", "application/octet-stream")

        if any(t in content_type for t in ("video", "octet-stream")):
            def generate():
                for chunk in r.iter_content(65536):
                    yield chunk
            return FlaskResponse(generate(), status=r.status_code, headers={
                "Content-Type":   content_type,
                "Cache-Control":  "public, max-age=3600",
                "Content-Length": r.headers.get("Content-Length", ""),
                "Accept-Ranges":  "bytes",
            })

        return (r.content, r.status_code, {
            "Content-Type":  content_type,
            "Cache-Control": "public, max-age=3600",
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    print("booru.dl server starting on http://localhost:5000")
    app.run(debug=False, port=5000, threaded=True)