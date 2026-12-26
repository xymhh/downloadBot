import os, re, time, json, hashlib, secrets, threading, subprocess
import urllib.request, urllib.parse, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie

ENV_PATH = "/app/.env"
PW_PATH = "/app/admin_password.hash"
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
DOWNLOAD_DIR = "/downloads"
TGAPI_DIR = "/var/lib/telegram-bot-api"
TGAPI_PORT = 8081
MAX_OFFICIAL = 50 * 1024 * 1024
MAX_LOCAL = 2 * 1024 * 1024 * 1024
CFG = {"BOT_TOKEN": "", "CHANNEL_ID": "", "OWNER_ID": "", "API_ID": "", "API_HASH": ""}
GEN = 0
SESSIONS = set()
LOCK = threading.Lock()
TGAPI_PROC = None
TGAPI_ERROR = ""

def log(*a): print(*a, flush=True)

def load_env():
    if os.path.exists(ENV_PATH):
        for ln in open(ENV_PATH).read().splitlines():
            if "=" in ln and not ln.startswith("#"):
                k, v = ln.split("=", 1)
                if k.strip() in CFG: CFG[k.strip()] = v.strip()
    for k in CFG:
        if not CFG[k]: CFG[k] = os.environ.get(k, "").strip()

def save_env():
    lines = open(ENV_PATH).read().splitlines() if os.path.exists(ENV_PATH) else []
    out, seen = [], set()
    for ln in lines:
        k = ln.split("=", 1)[0].strip() if "=" in ln else ""
        if k in CFG:
            out.append(f"{k}={CFG[k]}"); seen.add(k)
        elif ln.strip():
            out.append(ln)
    for k in CFG:
        if k not in seen: out.append(f"{k}={CFG[k]}")
    open(ENV_PATH, "w").write("\n".join(out) + "\n")
    try: os.chmod(ENV_PATH, 0o600)
    except Exception: pass

def local_configured():
    return bool(CFG["API_ID"] and CFG["API_HASH"])

def local_running():
    return TGAPI_PROC is not None and TGAPI_PROC.poll() is None

def max_bytes():
    return MAX_LOCAL if local_running() else MAX_OFFICIAL

def api_base():
    if local_running():
        return f"http://127.0.0.1:{TGAPI_PORT}/bot{CFG['BOT_TOKEN']}"
    return f"https://api.telegram.org/bot{CFG['BOT_TOKEN']}"

def tg(method, data=None, timeout=60, base=None):
    req = urllib.request.Request(f"{base or api_base()}/{method}",
        data=urllib.parse.urlencode(data or {}).encode() if data is not None else None)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())

def official_base():
    return f"https://api.telegram.org/bot{CFG['BOT_TOKEN']}"

def local_base():
    return f"http://127.0.0.1:{TGAPI_PORT}/bot{CFG['BOT_TOKEN']}"

def stop_local_api(logout=False):
    global TGAPI_PROC
    if logout and CFG["BOT_TOKEN"] and local_running():
        try: tg("logOut", {}, timeout=20, base=local_base()); log("已从本地 Bot API logOut")
        except Exception as e: log("本地 logOut 失败（忽略）", e)
    if TGAPI_PROC is not None:
        if TGAPI_PROC.poll() is None:
            TGAPI_PROC.terminate()
            try: TGAPI_PROC.wait(timeout=10)
            except Exception: TGAPI_PROC.kill()
        TGAPI_PROC = None

def start_local_api():
    """按当前配置启动/停止本地 telegram-bot-api。返回状态说明。"""
    global TGAPI_PROC, TGAPI_ERROR
    TGAPI_ERROR = ""
    if not local_configured():
        stop_local_api(logout=True)
        log("未填 API_ID/API_HASH，走官方 Bot API（50MB）")
        return "走官方 API（50MB）"
    if not CFG["API_ID"].isdigit():
        TGAPI_ERROR = "API_ID 必须是数字"
        return TGAPI_ERROR
    stop_local_api()
    os.makedirs(TGAPI_DIR, exist_ok=True)
    try:
        TGAPI_PROC = subprocess.Popen(
            ["telegram-bot-api", f"--api-id={CFG['API_ID']}", f"--api-hash={CFG['API_HASH']}",
             "--local", f"--http-port={TGAPI_PORT}", "--http-ip-address=127.0.0.1",
             f"--dir={TGAPI_DIR}", "-v", "1"],
            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    except Exception as e:
        TGAPI_ERROR = f"本地 Bot API 启动失败：{e}"
        log(TGAPI_ERROR)
        return TGAPI_ERROR
    # 等端口起来
    for _ in range(60):
        if TGAPI_PROC.poll() is not None:
            TGAPI_ERROR = "本地 Bot API 进程退出，检查 API_ID/API_HASH 是否正确"
            log(TGAPI_ERROR)
            return TGAPI_ERROR
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{TGAPI_PORT}/", timeout=2)
            break
        except urllib.error.HTTPError:
            break  # 有 HTTP 响应 = 已监听
        except Exception:
            time.sleep(0.5)
    else:
        TGAPI_ERROR = "本地 Bot API 启动超时"
        return TGAPI_ERROR
    log("本地 Bot API 已启动 :8081（上限 2GB）")
    # 机器人若还在官方云端，先 logOut 才能在本地登录
    if CFG["BOT_TOKEN"]:
        try:
            tg("getMe", timeout=15, base=local_base())
        except Exception:
            try:
                tg("logOut", {}, timeout=20, base=official_base())
                log("已从官方 Bot API logOut，切到本地")
            except Exception as e:
                log("官方 logOut 失败（可能已在本地）", e)
            for _ in range(10):
                try:
                    tg("getMe", timeout=15, base=local_base()); break
                except Exception:
                    time.sleep(1)
            else:
                TGAPI_ERROR = "本地 Bot API 已启动，但机器人登录失败，检查 token / API_ID / API_HASH"
                log(TGAPI_ERROR)
                return TGAPI_ERROR
    return "本地 Bot API 已启动（上限 2GB）"

def send_text(chat_id, text):
    try: tg("sendMessage", {"chat_id": chat_id, "text": text})
    except Exception as e: log("sendMessage fail", e)

def http_get(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.geturl()

def resolve_douyin(text):
    m = re.search(r"https?://[^\s]*douyin\.com[^\s]*", text)
    if not m: return None, None
    url = m.group(0).rstrip("，。)")
    try: _, final = http_get(url)
    except Exception: final = url
    vid = None
    mm = re.search(r"/video/(\d+)", final) or re.search(r"modal_id=(\d+)", final)
    if mm: vid = mm.group(1)
    if not vid:
        html, _ = http_get(final)
        mm = re.search(rb'"aweme_id"\s*:\s*"(\d+)"', html) or re.search(rb"/video/(\d+)", html)
        if mm: vid = mm.group(1).decode()
    if not vid: raise RuntimeError("解析不到视频 ID")
    html, _ = http_get(f"https://www.iesdouyin.com/share/video/{vid}/")
    text_html = html.decode("utf-8", "ignore").replace("\\u002F", "/")
    pm = re.search(r'"play_addr"\s*:\s*\{[^}]*"url_list"\s*:\s*\["([^"]+)"', text_html)
    if not pm: raise RuntimeError("分享页没找到视频地址")
    play = pm.group(1).replace("playwm", "play")
    dm = re.search(r'"desc"\s*:\s*"([^"]*)"', text_html)
    title = dm.group(1) if dm and dm.group(1) else "抖音视频"
    return title, play

def download_to_file(url):
    limit = max_bytes()
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    path = os.path.join(DOWNLOAD_DIR, f"{int(time.time())}-{secrets.token_hex(4)}.mp4")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.douyin.com/"})
    total = 0
    try:
        with urllib.request.urlopen(req, timeout=300) as r, open(path, "wb") as f:
            length = int(r.headers.get("Content-Length") or 0)
            if length > limit:
                raise RuntimeError(f"视频 {length//1024//1024}MB 超过上限 {limit//1024//1024}MB"
                                   + ("" if local_running() else "（填 API_ID/API_HASH 走本地 API 可发 2GB）"))
            while True:
                chunk = r.read(1024 * 1024)
                if not chunk: break
                total += len(chunk)
                if total > limit:
                    raise RuntimeError(f"视频超过上限 {limit//1024//1024}MB")
                f.write(chunk)
    except Exception:
        try: os.remove(path)
        except Exception: pass
        raise
    return path, total

YT_RE = re.compile(r"https?://[^\s]*(?:youtube\.com|youtu\.be)[^\s]*", re.I)

def download_youtube(text):
    """yt-dlp 下载 YouTube（最高1080p mp4），返回 (标题, 路径, 大小)。"""
    m = YT_RE.search(text)
    if not m: return None, None, None
    url = m.group(0).rstrip("，。)")
    limit = max_bytes()
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    stem = f"{int(time.time())}-{secrets.token_hex(4)}"
    out = os.path.join(DOWNLOAD_DIR, stem + ".%(ext)s")
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "--js-runtimes", "node",
           "-f", "bv*[ext=mp4][height<=1080][protocol=https]+ba[ext=m4a][protocol=https]/bv*[height<=1080][protocol=https]+ba[protocol=https]/b[height<=1080][protocol=https]/b",
           "--merge-output-format", "mp4",
           "--max-filesize", str(limit),
           "--socket-timeout", "30", "--retries", "3",
           "--print", "%(title)s", "--print", "after_move:%(filepath)s",
           "-o", out, url]
    log("yt-dlp", url)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    except subprocess.TimeoutExpired:
        raise RuntimeError("YouTube 下载超时（1小时）")
    lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
    path = lines[-1] if lines else ""
    if r.returncode != 0 or not path or not os.path.exists(path):
        # 清理残片
        for f in os.listdir(DOWNLOAD_DIR):
            if f.startswith(stem):
                try: os.remove(os.path.join(DOWNLOAD_DIR, f))
                except Exception: pass
        err = [ln for ln in (r.stderr or "").splitlines() if "ERROR" in ln] or (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError("YouTube 下载失败：" + (err[-1][:300] if err else f"exit {r.returncode}"))
    title = lines[0] if len(lines) > 1 else "YouTube视频"
    size = os.path.getsize(path)
    if size > limit:
        os.remove(path)
        raise RuntimeError(f"视频 {size//1024//1024}MB 超过上限 {limit//1024//1024}MB")
    return title, path, size

def send_video(chat_id, path, caption):
    if local_running():
        # 本地 Bot API --local 模式直接传文件路径，上限 2GB
        return tg("sendVideo", {"chat_id": chat_id, "caption": caption[:1000],
                                "video": "file://" + path}, timeout=1800)
    data = open(path, "rb").read()
    boundary = "----douyinbot"
    parts = []
    for name, value in [("chat_id", str(chat_id)), ("caption", caption[:1000])]:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"video\"; filename=\"video.mp4\"\r\nContent-Type: video/mp4\r\n\r\n".encode())
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{api_base()}/sendVideo", data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())

def handle(msg):
    chat = msg.get("chat", {})
    chat_id = chat.get("id")
    if chat.get("type") in ("channel", "supergroup", "group"):
        log(f"收到频道/群消息 chat_id={chat_id} title={chat.get('title')}")
        return
    uid = str(msg.get("from", {}).get("id", ""))
    text = msg.get("text") or ""
    if not CFG["OWNER_ID"]:
        if text.strip().startswith("/start"):
            with LOCK:
                CFG["OWNER_ID"] = uid; save_env()
            send_text(chat_id, f"已绑定你为 owner（{uid}）。把抖音或 YouTube 链接发给我，我存到频道。")
        return
    if uid != CFG["OWNER_ID"]: return
    if text.strip().startswith("/start"):
        send_text(chat_id, "把抖音或 YouTube 链接发给我，我下载存到频道。"); return
    is_yt = bool(YT_RE.search(text))
    if "douyin.com" not in text and not is_yt:
        send_text(chat_id, "发抖音或 YouTube 链接给我就行。"); return
    if not CFG["CHANNEL_ID"]:
        send_text(chat_id, "还没填 CHANNEL_ID，去 WebUI 设置页填。"); return
    # YouTube 下载可能很久，放线程里不堵轮询
    if is_yt:
        threading.Thread(target=handle_youtube, args=(chat_id, text), daemon=True).start()
        return
    path = None
    try:
        send_text(chat_id, "解析中…")
        title, play = resolve_douyin(text)
        path, size = download_to_file(play)
        link = re.search(r"https?://[^\s]*douyin\.com[^\s]*", text).group(0)
        send_video(CFG["CHANNEL_ID"], path, f"{title}\n{link}")
        os.remove(path); path = None
        send_text(chat_id, f"已存频道：{title}（{size//1024//1024}MB）")
    except Exception as e:
        extra = f"\n文件保留在 {path}" if path and os.path.exists(path) else ""
        send_text(chat_id, f"失败：{e}{extra}")

def handle_youtube(chat_id, text):
    path = None
    try:
        send_text(chat_id, "YouTube 下载中…（最高1080p，大视频要等一会）")
        title, path, size = download_youtube(text)
        link = YT_RE.search(text).group(0).rstrip("，。)")
        send_video(CFG["CHANNEL_ID"], path, f"{title}\n{link}")
        os.remove(path); path = None
        send_text(chat_id, f"已存频道：{title}（{size//1024//1024}MB）")
    except Exception as e:
        extra = f"\n文件保留在 {path}" if path and os.path.exists(path) else ""
        send_text(chat_id, f"失败：{e}{extra}")

def poll_loop(gen):
    offset = 0
    log(f"轮询启动 gen={gen} channel={CFG['CHANNEL_ID'] or '未填'} owner={CFG['OWNER_ID'] or '未绑定'} "
        f"api={'本地2GB' if local_running() else '官方50MB'}")
    while gen == GEN:
        if not CFG["BOT_TOKEN"]:
            time.sleep(3); continue
        if local_configured() and not local_running():
            time.sleep(3); continue  # 本地 API 没起来先不走官方，避免双登录
        try:
            resp = tg("getUpdates", {"offset": offset, "timeout": 20}, timeout=40)
            for upd in resp.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or upd.get("channel_post")
                if msg and gen == GEN: handle(msg)
        except Exception as e:
            if gen == GEN: log("poll error", e); time.sleep(5)

def restart_polling():
    global GEN
    GEN += 1
    threading.Thread(target=poll_loop, args=(GEN,), daemon=True).start()

def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100000).hex()

def pw_set():
    return os.path.exists(PW_PATH) and open(PW_PATH).read().strip() != ""

def pw_check(pw):
    try:
        salt, h = open(PW_PATH).read().strip().split(":", 1)
        return secrets.compare_digest(pw_hash(pw, salt), h)
    except Exception:
        return False

def status():
    s = {"token_set": bool(CFG["BOT_TOKEN"]), "channel_id": CFG["CHANNEL_ID"],
         "owner_bound": bool(CFG["OWNER_ID"]), "bot": None, "channel": None, "error": "",
         "api_id_set": bool(CFG["API_ID"]), "api_hash_set": bool(CFG["API_HASH"]),
         "local_running": local_running(),
         "limit": "2GB（本地 Bot API）" if local_running() else "50MB（官方 API）"}
    if TGAPI_ERROR: s["error"] = TGAPI_ERROR
    if CFG["BOT_TOKEN"] and not (local_configured() and not local_running()):
        try:
            me = tg("getMe", timeout=15).get("result", {})
            s["bot"] = "@" + me.get("username", "") if me.get("username") else me.get("first_name")
        except Exception as e:
            s["error"] = (s["error"] + f" 机器人连接失败：{e}").strip()
        if CFG["CHANNEL_ID"]:
            try:
                ch = tg("getChat", {"chat_id": CFG["CHANNEL_ID"]}, timeout=15).get("result", {})
                s["channel"] = ch.get("title") or str(ch.get("id"))
            except Exception as e:
                s["error"] = (s["error"] + f" 频道读取失败：{e}").strip()
    return s

PAGE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")).read() \
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")) else "<h1>index.html missing</h1>"

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200, cookie=None):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if cookie: self.send_header("Set-Cookie", cookie)
        self.end_headers(); self.wfile.write(body)
    def authed(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return "session" in c and c["session"].value in SESSIONS
    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: return json.loads(self.rfile.read(n) or b"{}")
        except Exception: return {}
    def do_GET(self):
        if self.path in ("/logo.png", "/favicon.png", "/favicon.ico"):
            logo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.png")
            if os.path.exists(logo):
                body = open(logo, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers(); self.wfile.write(body); return
        if self.path == "/api/state":
            if not pw_set(): return self.send_json({"need_setup": True})
            if not self.authed(): return self.send_json({"logged": False})
            return self.send_json({"logged": True, "status": status()})
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        d = self.body_json()
        if self.path == "/api/setup":
            if pw_set(): return self.send_json({"message": "密码已设置，请登录"})
            pw = str(d.get("password") or "")
            if len(pw) < 6: return self.send_json({"message": "密码至少 6 位"})
            salt = secrets.token_hex(8)
            open(PW_PATH, "w").write(f"{salt}:{pw_hash(pw, salt)}")
            try: os.chmod(PW_PATH, 0o600)
            except Exception: pass
            tok = secrets.token_hex(24); SESSIONS.add(tok)
            return self.send_json({"message": "已设置"}, cookie=f"session={tok}; HttpOnly; Path=/; SameSite=Lax")
        if self.path == "/api/login":
            if pw_check(str(d.get("password") or "")):
                tok = secrets.token_hex(24); SESSIONS.add(tok)
                return self.send_json({"message": ""}, cookie=f"session={tok}; HttpOnly; Path=/; SameSite=Lax")
            return self.send_json({"message": "密码不对"})
        if not self.authed():
            return self.send_json({"message": "先登录"}, code=401)
        if self.path == "/api/logout":
            c = SimpleCookie(self.headers.get("Cookie", ""))
            if "session" in c: SESSIONS.discard(c["session"].value)
            return self.send_json({"message": ""})
        if self.path == "/api/save":
            with LOCK:
                tok = str(d.get("token") or "").strip()
                if tok: CFG["BOT_TOKEN"] = tok
                CFG["CHANNEL_ID"] = str(d.get("channel_id") or "").strip()
                if d.get("clear_api"):
                    CFG["API_ID"] = ""; CFG["API_HASH"] = ""
                else:
                    aid = str(d.get("api_id") or "").strip()
                    ahash = str(d.get("api_hash") or "").strip()
                    if aid: CFG["API_ID"] = aid
                    if ahash: CFG["API_HASH"] = ahash
                save_env()
            msg = start_local_api()
            restart_polling()
            return self.send_json({"message": f"已保存。{msg}"})
        if self.path == "/api/test":
            if not CFG["BOT_TOKEN"] or not CFG["CHANNEL_ID"]:
                return self.send_json({"message": "先填 BOT_TOKEN 和 CHANNEL_ID 并保存"})
            try:
                tg("sendMessage", {"chat_id": CFG["CHANNEL_ID"], "text": "✅ downloadBot 媒体存档机器人测试消息"}, timeout=20)
                return self.send_json({"message": "测试消息已发到频道"})
            except Exception as e:
                return self.send_json({"message": f"发送失败：{e}"})
        return self.send_json({"message": "未知操作"}, code=404)

def main():
    load_env()
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    start_local_api()
    restart_polling()
    log("WebUI 启动 :18099")
    ThreadingHTTPServer(("0.0.0.0", 18099), Handler).serve_forever()

if __name__ == "__main__":
    main()
