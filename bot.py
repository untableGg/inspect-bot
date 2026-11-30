import os
import re
import io
import base64
import socket
from collections import deque, OrderedDict
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup
import telebot
from telebot.apihelper import ApiTelegramException

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip() or "9291629884:AAFta0DqNuB6OA90VMhmr4sGDQWWQfJO81U"
VT_API_KEY = (os.getenv("VT_API_KEY") or "").strip() or "849243e5cfbb59e93d482c1a4e688ed1680b1e14c18cb77e45b3a920884e34f7"
MAX_MEDIA_BYTES = 100 * 1024 * 1024  # 45 MB batas aman kirim file via Telegram Bot API

bot = telebot.TeleBot(BOT_TOKEN)
URL_REGEX = re.compile(r"(https?://[^\s]+)", re.IGNORECASE)
DOMAIN_REGEX = re.compile(r"^(?:https?://)?([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", re.IGNORECASE)
SRC_VAR_REGEX = re.compile(r"""(?:var|let|const)\s+SRC\s*=\s*['"]([^'"]+)['"]""", re.IGNORECASE)
META_REFRESH_REGEX = re.compile(r"""url\s*=\s*['"]?([^'"\s>]+)['"]?""", re.IGNORECASE)
JS_REDIRECT_REGEX = re.compile(
    r"""(?:window\.location(?:\.href)?|location(?:\.href)?|location\.replace)\s*(?:=|\()\s*['"]([^'"]+)['"]""",
    re.IGNORECASE,
)

ANY_QUOTED_REGEX = re.compile(
    r"""['"]((?:https?://[^'"\s<>]+|/[A-Za-z0-9_./?&=%-]{2,180}))['"]"""
)

SKIP_EXTS = (
    ".css", ".js", ".mjs", ".map", ".woff", ".woff2", ".ttf", ".eot",
    ".svg", ".ico", ".png", ".jpg", ".jpeg", ".webp", ".gif"
)

DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 13; Mobile) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Mobile Safari/537.36"
)

BROWSER_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    "Upgrade-Insecure-Requests": "1",
}

COMMON_SUBDOMAINS = [
    "www", "mail", "webmail", "smtp", "pop", "imap", "ns1", "ns2",
    "api", "dev", "staging", "stage", "test", "beta", "admin", "panel",
    "cpanel", "whm", "portal", "app", "m", "mobile", "blog", "news",
    "shop", "store", "cdn", "static", "assets", "img", "images", "media",
    "docs", "help", "support", "status", "vpn", "remote", "git", "gitlab",
    "ci", "jenkins", "auth", "sso", "login", "account", "accounts", "pay",
    "payment", "checkout", "dashboard", "analytics", "monitor", "metrics",
    "db", "database", "redis", "cache", "elastic", "kibana", "grafana",
    "ftp", "sftp", "ssh", "gw", "gateway", "proxy", "edge", "origin", "meet", "classroom"
]


def safe_call(func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except ApiTelegramException as e:
        if e.error_code == 403:
            print(f"[INFO] 403 Forbidden (bot diblokir/dihentikan user): {e}")
            return None
        if e.error_code == 400 and "can't parse entities" in str(e):
            kwargs.pop("parse_mode", None)
            try:
                return func(*args, **kwargs)
            except ApiTelegramException:
                return None
        raise


def extract_url(text: str | None) -> str | None:
    if not text:
        return None
    parts = text.strip().split(maxsplit=1)
    target = parts[1] if len(parts) > 1 else parts[0]
    match = URL_REGEX.search(target)
    if not match:
        return None
    url = match.group(1).rstrip(".,!?)")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def extract_domain(text: str | None) -> str | None:
    if not text:
        return None
    parts = text.strip().split(maxsplit=1)
    if len(parts) < 2:
        return None
    raw = parts[1].strip().split("/")[0].rstrip(".,!?)")
    match = DOMAIN_REGEX.match(raw)
    if not match:
        return None
    domain = match.group(1).lower()
    if domain.startswith("www."):
        domain = domain[4:]
    return domain


def extract_html_redirect_target(raw_html: str, base_url: str, soup: BeautifulSoup) -> str | None:
    for meta in soup.find_all("meta"):
        http_equiv = (meta.get("http-equiv") or "").strip().lower()
        if http_equiv == "refresh":
            content = meta.get("content") or ""
            m = META_REFRESH_REGEX.search(content)
            if m:
                return urljoin(base_url, m.group(1).strip())

    m_js = JS_REDIRECT_REGEX.search(raw_html)
    if m_js:
        return urljoin(base_url, m_js.group(1).strip())

    return None


def extract_src_candidates(raw_html: str, base_url: str, soup: BeautifulSoup) -> list[str]:
    found_urls = []
    seen = set()

    def add_candidate(raw_val: str | None):
        if not raw_val:
            return
        val = raw_val.strip()
        if not val or val.startswith(("data:", "javascript:", "about:", "#")):
            return
        full = urljoin(base_url, val)
        if full not in seen:
            seen.add(full)
            found_urls.append(full)

    for m in SRC_VAR_REGEX.finditer(raw_html):
        add_candidate(m.group(1))

    for tag in soup.find_all(["iframe", "video", "source", "img"]):
        add_candidate(tag.get("src"))

    return found_urls


def guess_media_filename(media_url: str, content_type: str) -> tuple[str, str]:
    """Menentukan (nama_file, jenis_media: 'photo' | 'video' | 'doc' | 'html')."""
    ct = (content_type or "").lower()
    path = urlparse(media_url).path.lower()

    if "text/html" in ct:
        return "src_page.html", "html"

    if ct.startswith("image/") or path.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
        ext = ".jpg"
        for cand in (".png", ".webp", ".gif", ".jpeg", ".jpg"):
            if cand in path or cand.lstrip(".") in ct:
                ext = cand
                break
        return f"media_photo{ext}", "photo"

    if ct.startswith("video/") or path.endswith((".mp4", ".webm", ".mov", ".mkv", ".avi")):
        ext = ".mp4"
        for cand in (".mp4", ".webm", ".mov", ".mkv", ".avi"):
            if cand in path or cand.lstrip(".") in ct:
                ext = cand
                break
        return f"media_video{ext}", "video"

    base_name = os.path.basename(path) or "media_file.bin"
    return base_name, "doc"


def download_media_item(src_url: str, referer_url: str):
    """Mengunduh file media dari SRC jika ukurannya di bawah MAX_MEDIA_BYTES."""
    headers = {
        "User-Agent": DEFAULT_UA,
        "Referer": referer_url,
        "Accept": "*/*",
    }
    with requests.get(src_url, headers=headers, stream=True, timeout=20, allow_redirects=True) as r:
        r.raise_for_status()
        ct = r.headers.get("Content-Type", "")
        cl_hdr = r.headers.get("Content-Length")
        if cl_hdr and cl_hdr.isdigit() and int(cl_hdr) > MAX_MEDIA_BYTES:
            return {
                "ok": False,
                "src_url": src_url,
                "reason": f"Ukuran terlalu besar ({int(cl_hdr) // (1024 * 1024)} MB > 45 MB)",
            }

        filename, kind = guess_media_filename(r.url, ct)
        if kind == "html":
            return {
                "ok": False,
                "src_url": src_url,
                "reason": "Respons berupa halaman HTML/embed (bukan file media langsung)",
            }

        buf = io.BytesIO()
        total = 0
        for chunk in r.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_MEDIA_BYTES:
                return {
                    "ok": False,
                    "src_url": src_url,
                    "reason": f"Melebihi batas 45 MB saat diunduh ({total // (1024 * 1024)} MB)",
                }
            buf.write(chunk)

        buf.seek(0)
        buf.name = filename
        return {
            "ok": True,
            "src_url": src_url,
            "final_url": r.url,
            "kind": kind,
            "filename": filename,
            "size": total,
            "buffer": buf,
        }


def get_folder_label(folder_url: str, title: str = "") -> str:
    parsed = urlparse(folder_url)
    path = parsed.path or "/"
    clean_title = re.sub(r"\s+", " ", (title or "").strip())
    if clean_title and clean_title.lower() not in ("(tanpa judul)", "validating browser..."):
        return f"{path} ({clean_title})"
    return path


def is_noise_link(url: str) -> bool:
    low = url.lower()
    path_only = urlparse(low).path
    if any(path_only.endswith(ext) for ext in SKIP_EXTS):
        return True
    if low.startswith((
        "https://www.googletagmanager.com",
        "https://static.cloudflareinsights.com",
        "https://www.w3.org",
    )):
        return True
    return False


def run_folder_extract(start_url: str, max_depth: int = 1, max_pages: int = 25):
    root_parsed = urlparse(start_url)
    is_virtual_folder = "/f/" in (root_parsed.path or "")

    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)

    visited_pages = set()
    grouped_links = OrderedDict()
    all_links = []
    seen_links = set()
    pages_scanned = 0
    raw_html_bytes = 0
    raw_a_count = 0
    resolved_start_url = start_url.split("#")[0]

    queue = deque([(resolved_start_url, 0)])

    def record_link(folder_key: str, link_url: str):
        clean_url = link_url.rstrip("\\").strip()
        if not clean_url or clean_url in seen_links or is_noise_link(clean_url):
            return
        seen_links.add(clean_url)
        all_links.append(clean_url)
        if folder_key not in grouped_links:
            grouped_links[folder_key] = []
        grouped_links[folder_key].append(clean_url)

    while queue and pages_scanned < max_pages:
        current_url, depth = queue.popleft()
        if current_url in visited_pages or depth > max_depth:
            continue

        visited_pages.add(current_url)
        pages_scanned += 1

        try:
            res = session.get(
                current_url,
                headers={"Referer": start_url},
                timeout=7,
                allow_redirects=True,
            )
            if res.status_code != 200:
                continue

            active_url = res.url.split("#")[0]
            content_type = res.headers.get("Content-Type", "").lower()
            if "html" not in content_type:
                record_link(active_url, active_url)
                continue

            raw_html = res.text.replace("\\/", "/")
            raw_html_bytes += len(raw_html.encode("utf-8", errors="replace"))
            soup = BeautifulSoup(raw_html, "lxml")

            redirect_target = extract_html_redirect_target(raw_html, active_url, soup)
            if redirect_target and redirect_target not in visited_pages:
                if current_url == resolved_start_url:
                    resolved_start_url = redirect_target
                queue.appendleft((redirect_target, depth))
                continue

            page_title = soup.title.string.strip() if (soup.title and soup.title.string) else ""
            folder_key = get_folder_label(active_url, page_title)

            a_tags = soup.find_all("a", href=True)
            raw_a_count += len(a_tags)

            for a in a_tags:
                href = a.get("href").strip()
                if not href or href.startswith(("#", "mailto:", "javascript:", "tel:", "?")):
                    continue
                abs_url = urljoin(active_url, href).split("#")[0]
                parsed_abs = urlparse(abs_url)
                if parsed_abs.scheme not in ("http", "https") or abs_url == active_url:
                    continue

                if is_virtual_folder or "/f/" in (urlparse(resolved_start_url).path or ""):
                    if "/f/" in parsed_abs.path and abs_url not in visited_pages and depth < max_depth:
                        queue.append((abs_url, depth + 1))
                    else:
                        record_link(folder_key, abs_url)
                else:
                    root_path = root_parsed.path or "/"
                    root_dir = root_path if root_path.endswith("/") else root_path.rsplit("/", 1)[0] + "/"
                    if parsed_abs.netloc.lower() == root_parsed.netloc.lower() and parsed_abs.path.startswith(root_dir):
                        if abs_url.endswith("/") and abs_url not in visited_pages and depth < max_depth:
                            queue.append((abs_url, depth + 1))
                        elif not abs_url.endswith("/"):
                            record_link(folder_key, abs_url)

            data_tags = (
                soup.find_all(attrs={"data-url": True})
                + soup.find_all(attrs={"data-href": True})
                + soup.find_all(attrs={"data-src": True})
                + soup.find_all(attrs={"data-link": True})
            )
            for tag in data_tags:
                for attr in ("data-url", "data-href", "data-src", "data-link"):
                    val = tag.get(attr)
                    if isinstance(val, str) and val.strip():
                        abs_val = urljoin(active_url, val.strip()).split("#")[0]
                        if urlparse(abs_val).scheme in ("http", "https") and abs_val != active_url:
                            record_link(f"{folder_key} [data-attr]", abs_val)

            for m in ANY_QUOTED_REGEX.finditer(raw_html):
                token = m.group(1).strip()
                if token in ("/", "//"):
                    continue
                abs_tok = urljoin(active_url, token).split("#")[0]
                parsed_tok = urlparse(abs_tok)
                if parsed_tok.scheme not in ("http", "https") or abs_tok == active_url:
                    continue
                record_link(f"{folder_key} [script/html]", abs_tok)

        except Exception:
            continue

    formatted_sections = []
    for folder_key, links in grouped_links.items():
        section_lines = [
            f"=== FOLDER: {folder_key} [{len(links)} link] ===",
            *links,
            "",
        ]
        formatted_sections.append("\n".join(section_lines))

    grouped_text = "\n".join(formatted_sections).strip()

    return {
        "start_url": start_url,
        "resolved_url": resolved_start_url,
        "folders_scanned": pages_scanned,
        "folders_with_links": len(grouped_links),
        "total_links": len(all_links),
        "raw_html_bytes": raw_html_bytes,
        "raw_a_count": raw_a_count,
        "links": all_links,
        "grouped_text": grouped_text,
    }


def resolve_ip(host: str) -> str | None:
    try:
        return socket.gethostbyname(host)
    except Exception:
        return None


def detect_cloudflare_host(host: str) -> tuple[bool, str | None, str]:
    ip = resolve_ip(host)
    for scheme in ("https", "http"):
        url = f"{scheme}://{host}"
        try:
            res = requests.get(
                url,
                headers={"User-Agent": DEFAULT_UA},
                timeout=6,
                allow_redirects=True,
            )
            headers_lower = {k.lower(): v.lower() for k, v in res.headers.items()}
            server_hdr = headers_lower.get("server", "")
            has_cf_ray = "cf-ray" in headers_lower
            has_cf_cache = "cf-cache-status" in headers_lower
            has_cf_mitigated = "cf-mitigated" in headers_lower
            is_cf_server = "cloudflare" in server_hdr

            if is_cf_server or has_cf_ray or has_cf_cache or has_cf_mitigated:
                detail = []
                if is_cf_server:
                    detail.append(f"server={server_hdr}")
                if has_cf_ray:
                    detail.append("cf-ray")
                if has_cf_cache:
                    detail.append(f"cache={headers_lower['cf-cache-status']}")
                return True, ip, ", ".join(detail)

            return False, ip, f"server={server_hdr or '-'}"
        except Exception:
            continue

    if ip:
        return False, ip, "port web tidak merespons / timeout"
    return False, None, "DNS tidak ditemukan"


def run_subdomain_scan(domain: str):
    main_cf, main_ip, main_reason = detect_cloudflare_host(domain)

    found = []
    for sub in COMMON_SUBDOMAINS:
        target = f"{sub}.{domain}"
        ip = resolve_ip(target)
        if ip:
            found.append((target, ip))

    enriched = []
    for target, ip in found[:25]:
        is_cf, _, reason = detect_cloudflare_host(target)
        enriched.append((target, ip, is_cf, reason))

    remaining = [
        (target, ip, None, "belum dicek HTTP (limit 25)")
        for target, ip in found[25:]
    ]

    return {
        "domain": domain,
        "main_cf": main_cf,
        "main_ip": main_ip,
        "main_reason": main_reason,
        "subdomains": enriched + remaining,
        "total_found": len(found),
    }


def run_view_source(url: str):
    res = requests.get(
        url,
        headers=BROWSER_HEADERS,
        timeout=12,
        allow_redirects=True,
    )

    if not res.encoding:
        res.encoding = res.apparent_encoding or "utf-8"

    raw_html = res.text
    raw_bytes = raw_html.encode("utf-8", errors="replace")
    line_count = len(raw_html.splitlines())
    byte_size = len(raw_bytes)

    soup = BeautifulSoup(raw_html, "lxml")
    title = soup.title.string.strip() if (soup.title and soup.title.string) else "(Tanpa Judul)"
    src_list = extract_src_candidates(raw_html, res.url, soup)
    redirect_target = extract_html_redirect_target(raw_html, res.url, soup)

    headers_lower = {k.lower(): v.lower() for k, v in res.headers.items()}
    cf_active = (
        "cloudflare" in headers_lower.get("server", "")
        or "cf-ray" in headers_lower
        or "cf-cache-status" in headers_lower
    )

    headers_str = "\n".join(f"{k}: {v}" for k, v in res.headers.items())
    src_block = "\n".join(src_list) if src_list else "(Tidak ditemukan SRC / iframe / video / img src)"

    meta_info = (
        f"Mode            : view-source (raw HTML)\n"
        f"URL Awal        : {url}\n"
        f"URL Akhir       : {res.url}\n"
        f"Redirect Target : {redirect_target or '-'}\n"
        f"Status Code     : {res.status_code}\n"
        f"Title           : {title}\n"
        f"Encoding        : {res.encoding}\n"
        f"Ukuran Raw      : {byte_size} bytes ({line_count} baris)\n"
        f"Cloudflare      : {'AKTIF' if cf_active else 'TIDAK TERDETEKSI'}\n\n"
        f"=== EXTRACTED SRC / MEDIA ===\n{src_block}\n\n"
        f"=== RESPONSE HEADERS ===\n{headers_str}\n"
    )

    return {
        "title": title,
        "final_url": res.url,
        "redirect_target": redirect_target,
        "code": res.status_code,
        "cf_active": cf_active,
        "line_count": line_count,
        "byte_size": byte_size,
        "raw_bytes": raw_bytes,
        "meta_info": meta_info,
        "src_list": src_list,
    }


def run_unshort(url: str):
    chain = []
    current = url
    visited = set()
    for _ in range(15):
        if current in visited:
            break
        visited.add(current)

        r = requests.get(
            current,
            headers=BROWSER_HEADERS,
            allow_redirects=False,
            timeout=10,
        )
        chain.append(f"[{r.status_code}] {current}")

        loc = r.headers.get("Location")
        if r.status_code in (301, 302, 303, 307, 308) and loc:
            current = urljoin(current, loc)
            continue

        if "text/html" in r.headers.get("Content-Type", "").lower():
            soup = BeautifulSoup(r.text, "lxml")
            html_redir = extract_html_redirect_target(r.text, current, soup)
            if html_redir and html_redir != current:
                chain.append(f"[HTML/JS Redirect] {html_redir}")
                current = html_redir
                continue

        break
    return chain, current


def run_vt_check(url: str):
    if not VT_API_KEY or VT_API_KEY == "GANTI_VT_API_KEY":
        raise RuntimeError("VT_API_KEY belum diisi.")

    url_id = base64.urlsafe_b64encode(url.encode("utf-8")).decode("utf-8").strip("=")
    headers = {"x-apikey": VT_API_KEY}
    r = requests.get(
        f"https://www.virustotal.com/api/v3/urls/{url_id}",
        headers=headers,
        timeout=15,
    )

    if r.status_code == 404:
        requests.post(
            "https://www.virustotal.com/api/v3/urls",
            headers=headers,
            data={"url": url},
            timeout=15,
        ).raise_for_status()
        return {"pending": True, "url_id": url_id}

    r.raise_for_status()
    stats = r.json()["data"]["attributes"]["last_analysis_stats"]
    return {
        "pending": False,
        "url_id": url_id,
        "malicious": stats.get("malicious", 0),
        "suspicious": stats.get("suspicious", 0),
        "harmless": stats.get("harmless", 0),
        "undetected": stats.get("undetected", 0),
    }


@bot.message_handler(commands=["start"])
def cmd_start(message):
    teks = (
        "🤖 Termux Web Inspect Bot\n\n"
        "/start — Mulai\n"
        "/inspect <url> — View-source raw HTML, ekstrak SRC, download media & cek Cloudflare\n"
        "/folder <url> — Ekstrak link dari halaman folder (/f/...) atau index folder\n"
        "/crawl <url> — Crawl link di halaman/folder index\n"
        "/sub <domain> — Subdomain finder + cek Cloudflare aktif/tidak\n"
        "/unshort <url> — Bongkar redirect URL (HTTP + Meta/JS)\n"
        "/vt <url> — Cek link di VirusTotal\n\n"
        "Tips: Kirim langsung link juga otomatis di-view-source."
    )
    safe_call(bot.reply_to, message, teks)


@bot.message_handler(commands=["folder", "dir"])
def cmd_folder(message):
    url = extract_url(message.text)
    if not url:
        safe_call(bot.reply_to, message, "Contoh: /folder https://wkwkwk.cc/f/HahaHihiHuy")
        return

    status = safe_call(
        bot.reply_to,
        message,
        f"📂 Mengekstrak link cepat dari {url}...",
    )
    if not status:
        return

    try:
        res = run_folder_extract(url, max_depth=1, max_pages=25)
        links = res["links"]
        target_label = res["resolved_url"] if res["resolved_url"] != res["start_url"] else res["start_url"]

        if not links:
            safe_call(
                bot.edit_message_text,
                (
                    f"⚠️ Tidak ada link yang ditemukan di {target_label}\n"
                    f"• Halaman discan: {res['folders_scanned']}\n"
                    f"• Ukuran HTML mentah: {res['raw_html_bytes']} B\n"
                    f"• Tag <a href> di HTML: {res['raw_a_count']}"
                ),
                message.chat.id,
                status.message_id,
            )
            return

        doc = io.BytesIO(res["grouped_text"].encode("utf-8"))
        doc.name = "folder_links.txt"

        preview = "\n".join(f"• {l}" for l in links[:15])
        sisa = f"\n...dan {len(links) - 15} link lainnya ada di file folder_links.txt" if len(links) > 15 else ""
        redir_note = f"\n↪️ Redirect ke: {res['resolved_url']}" if res["resolved_url"] != res["start_url"] else ""

        safe_call(
            bot.edit_message_text,
            (
                f"✅ Selesai ekstrak {res['start_url']}{redir_note}\n"
                f"📁 Halaman/folder discan: {res['folders_scanned']} | HTML: {res['raw_html_bytes']} B\n"
                f"🔗 Total link didapat: {res['total_links']}\n\n"
                f"{preview}{sisa}"
            ),
            message.chat.id,
            status.message_id,
            disable_web_page_preview=True,
        )
        safe_call(
            bot.send_document,
            message.chat.id,
            doc,
            caption=f"📄 {res['total_links']} link dikelompokkan per folder dari {target_label}",
        )
    except Exception as e:
        safe_call(
            bot.edit_message_text,
            f"❌ Gagal ekstrak folder: {e}",
            message.chat.id,
            status.message_id,
        )


@bot.message_handler(commands=["crawl", "index"])
def cmd_crawl(message):
    url = extract_url(message.text)
    if not url:
        safe_call(bot.reply_to, message, "Contoh: /crawl https://example.com/folder/")
        return

    status = safe_call(
        bot.reply_to,
        message,
        f"🕸️ Menelusuri folder & mengambil link di {url}...",
    )
    if not status:
        return

    try:
        res = run_folder_extract(url, max_depth=1, max_pages=25)
        links = res["links"]

        if not links:
            safe_call(
                bot.edit_message_text,
                f"⚠️ Tidak ditemukan link di dalam {res['resolved_url']} (halaman discan: {res['folders_scanned']}, HTML: {res['raw_html_bytes']} B, <a href>: {res['raw_a_count']}).",
                message.chat.id,
                status.message_id,
            )
            return

        txt_content = "\n".join(links)
        doc = io.BytesIO(txt_content.encode("utf-8"))
        doc.name = "crawled_links.txt"

        preview_lines = "\n".join(f"• {l}" for l in links[:15])
        extra_note = f"\n...dan {len(links) - 15} link lainnya di file crawled_links.txt" if len(links) > 15 else ""

        safe_call(
            bot.edit_message_text,
            (
                f"✅ Selesai crawl {res['resolved_url']}\n"
                f"📁 Halaman/folder discan: {res['folders_scanned']}\n"
                f"🔗 Total link terekstrak: {res['total_links']}\n\n"
                f"{preview_lines}{extra_note}"
            ),
            message.chat.id,
            status.message_id,
            disable_web_page_preview=True,
        )
        safe_call(
            bot.send_document,
            message.chat.id,
            doc,
            caption=f"📄 Semua link ({res['total_links']}) dari {res['resolved_url']}",
        )
    except Exception as e:
        safe_call(
            bot.edit_message_text,
            f"❌ Gagal crawl index: {e}",
            message.chat.id,
            status.message_id,
        )


@bot.message_handler(commands=["sub", "subdomain"])
def cmd_sub(message):
    domain = extract_domain(message.text)
    if not domain:
        safe_call(bot.reply_to, message, "Contoh: /sub example.com")
        return

    status = safe_call(
        bot.reply_to,
        message,
        f"🔎 Mencari subdomain & mengecek Cloudflare untuk {domain}...",
    )
    if not status:
        return

    try:
        data = run_subdomain_scan(domain)
        cf_main_badge = "☁️ AKTIF" if data["main_cf"] else "⚪ TIDAK AKTIF"
        main_ip_str = data["main_ip"] or "-"

        lines = [
            f"🌐 Domain: {domain}",
            f"📍 IP Utama: {main_ip_str}",
            f"🛡️ Cloudflare Utama: {cf_main_badge} ({data['main_reason']})",
            f"📂 Subdomain Ditemukan: {data['total_found']}\n",
        ]

        if data["subdomains"]:
            for target, ip, is_cf, reason in data["subdomains"]:
                if is_cf is True:
                    cf_tag = "☁️ CF: Ya"
                elif is_cf is False:
                    cf_tag = "⚪ CF: Tidak"
                else:
                    cf_tag = "➖ CF: -"
                lines.append(f"• {target} → {ip} | {cf_tag}")
        else:
            lines.append("(Tidak ada subdomain umum yang terdeteksi)")

        teks_ringkas = "\n".join(lines)

        if len(teks_ringkas) > 3800:
            full_txt = "\n".join(
                f"{target} | IP: {ip} | CF: {is_cf} | {reason}"
                for target, ip, is_cf, reason in data["subdomains"]
            )
            doc = io.BytesIO(full_txt.encode("utf-8"))
            doc.name = f"subdomains_{domain}.txt"
            safe_call(
                bot.edit_message_text,
                f"🌐 {domain} — Cloudflare Utama: {cf_main_badge}\nDitemukan {data['total_found']} subdomain. Detail lengkap dikirim via file.",
                message.chat.id,
                status.message_id,
            )
            safe_call(bot.send_document, message.chat.id, doc, caption=f"📄 Hasil Subdomain & Cloudflare: {domain}")
        else:
            safe_call(
                bot.edit_message_text,
                teks_ringkas,
                message.chat.id,
                status.message_id,
            )

    except Exception as e:
        safe_call(
            bot.edit_message_text,
            f"❌ Gagal scan subdomain: {e}",
            message.chat.id,
            status.message_id,
        )


@bot.message_handler(commands=["inspect"])
def cmd_inspect(message):
    url = extract_url(message.text)
    if not url:
        safe_call(bot.reply_to, message, "Contoh: /inspect https://example.com")
        return

    status = safe_call(bot.reply_to, message, f"🔍 Mengambil view-source, SRC & media {url}...")
    if not status:
        return

    try:
        info = run_view_source(url)
        cf_status = "☁️ Aktif" if info["cf_active"] else "⚪ Tidak Terdeteksi"
        redir_line = f"\n↪️ Redirect: {info['redirect_target']}" if info["redirect_target"] else ""

        src_io = io.BytesIO(info["raw_bytes"])
        src_io.name = "view_source.html"
        safe_call(
            bot.send_document,
            message.chat.id,
            src_io,
            caption=(
                f"📄 View-Source: {info['title']}\n"
                f"Status: {info['code']} | CF: {cf_status}\n"
                f"Ukuran: {info['byte_size']} B ({info['line_count']} baris)\n"
                f"🔗 {info['final_url']}{redir_line}"
            ),
        )

        meta_io = io.BytesIO(info["meta_info"].encode("utf-8"))
        meta_io.name = "source_headers.txt"
        safe_call(bot.send_document, message.chat.id, meta_io, caption="📋 SRC, Headers & Metadata")

        if info["src_list"]:
            src_lines = "\n".join(f"• {s}" for s in info["src_list"][:10])
            safe_call(
                bot.send_message,
                message.chat.id,
                f"🎯 SRC / Media Ditemukan:\n{src_lines}\n\n⏳ Mencoba download media...",
                disable_web_page_preview=True,
            )

            skipped_notes = []
            downloaded_count = 0

            for src_url in info["src_list"][:5]:
                try:
                    dl = download_media_item(src_url, info["final_url"])
                    if not dl["ok"]:
                        skipped_notes.append(f"• {src_url} — {dl['reason']}")
                        continue

                    downloaded_count += 1
                    kb = max(1, dl["size"] // 1024)
                    cap = f"📥 {dl['filename']} ({kb} KB)\n🔗 {dl['src_url']}"

                    if dl["kind"] == "photo":
                        sent = safe_call(bot.send_photo, message.chat.id, dl["buffer"], caption=cap)
                        if not sent:
                            dl["buffer"].seek(0)
                            safe_call(bot.send_document, message.chat.id, dl["buffer"], caption=cap)
                    elif dl["kind"] == "video":
                        sent = safe_call(bot.send_video, message.chat.id, dl["buffer"], caption=cap)
                        if not sent:
                            dl["buffer"].seek(0)
                            safe_call(bot.send_document, message.chat.id, dl["buffer"], caption=cap)
                    else:
                        safe_call(bot.send_document, message.chat.id, dl["buffer"], caption=cap)
                except Exception as dl_err:
                    skipped_notes.append(f"• {src_url} — gagal download ({dl_err})")

            if skipped_notes and downloaded_count == 0:
                safe_call(
                    bot.send_message,
                    message.chat.id,
                    "ℹ️ Media tidak dikirim langsung:\n" + "\n".join(skipped_notes[:5]),
                    disable_web_page_preview=True,
                )

        safe_call(bot.delete_message, message.chat.id, status.message_id)
    except Exception as e:
        safe_call(
            bot.edit_message_text,
            f"❌ Gagal view-source: {e}",
            message.chat.id,
            status.message_id,
        )


@bot.message_handler(commands=["unshort"])
def cmd_unshort(message):
    url = extract_url(message.text)
    if not url:
        safe_call(bot.reply_to, message, "Contoh: /unshort https://bit.ly/xxx")
        return

    status = safe_call(bot.reply_to, message, f"🔗 Membongkar {url}...")
    if not status:
        return

    try:
        chain, final_url = run_unshort(url)
        teks = (
            "🔓 Jalur Redirect:\n"
            + "\n".join(f"{i + 1}. {item}" for i, item in enumerate(chain))
            + f"\n\nTujuan Akhir:\n{final_url}"
        )
        safe_call(
            bot.edit_message_text,
            teks,
            message.chat.id,
            status.message_id,
            disable_web_page_preview=True,
        )
    except Exception as e:
        safe_call(
            bot.edit_message_text,
            f"❌ Gagal unshort: {e}",
            message.chat.id,
            status.message_id,
        )


@bot.message_handler(commands=["vt"])
def cmd_vt(message):
    url = extract_url(message.text)
    if not url:
        safe_call(bot.reply_to, message, "Contoh: /vt https://example.com")
        return

    status = safe_call(bot.reply_to, message, f"🛡️ Mengecek {url} di VirusTotal...")
    if not status:
        return

    try:
        info = run_vt_check(url)
        if info["pending"]:
            safe_call(
                bot.edit_message_text,
                "⏳ Link dikirim ke antrean scan VirusTotal. Coba /vt lagi beberapa saat.",
                message.chat.id,
                status.message_id,
            )
            return

        mal = info["malicious"]
        sus = info["suspicious"]
        har = info["harmless"]
        und = info["undetected"]
        url_id = info["url_id"]

        flag = "🚨 BERBAHAYA" if (mal > 0 or sus > 0) else "✅ AMAN"
        teks = (
            f"{flag}\n🔗 {url}\n\n"
            f"• Malicious: {mal}\n"
            f"• Suspicious: {sus}\n"
            f"• Harmless: {har}\n"
            f"• Undetected: {und}\n\n"
            f"Laporan VirusTotal: https://www.virustotal.com/gui/url/{url_id}"
        )
        safe_call(
            bot.edit_message_text,
            teks,
            message.chat.id,
            status.message_id,
            disable_web_page_preview=True,
        )
    except Exception as e:
        safe_call(
            bot.edit_message_text,
            f"❌ Gagal cek VT: {e}",
            message.chat.id,
            status.message_id,
        )


@bot.message_handler(func=lambda m: extract_url(m.text) is not None)
def auto_inspect_link(message):
    cmd_inspect(message)


print("Bot berjalan...")
bot.polling(none_stop=True, skip_pending=True)
