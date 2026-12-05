import os
import re
import shutil
import threading
import time
import queue
import urllib.robotparser
from collections import deque
from urllib.parse import urljoin, urlparse, quote, unquote

import requests
import tkinter as tk
from bs4 import BeautifulSoup
from tkinter import filedialog, messagebox, scrolledtext, ttk

HEADERS = {"User-Agent": "SiteRipper/1.0 (+contact@example.com)"}
DELAY = 1.0          # seconds between requests
MAX_PAGES = 100      # max HTML pages to crawl
MAX_ASSETS = 2000    # max CSS/JS/image files to download
# Default to a folder next to the script, so the launch directory doesn't matter
OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ripped_site")
STRIP_FIREBASE = True  # remove Firebase <script> tags from saved pages

session = requests.Session()
session.headers.update(HEADERS)
rp_cache = {}
saved_assets = {}    # url -> local path, so each asset downloads once
stop_event = threading.Event()
log_queue = queue.Queue()


def log(msg):
    log_queue.put(str(msg))
    print(msg)


def allowed_by_robots(url):
    parts = urlparse(url)
    base = f"{parts.scheme}://{parts.netloc}"
    if base not in rp_cache:
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(f"{base}/robots.txt")
        try:
            rp.read()
        except Exception:
            rp = None
        rp_cache[base] = rp
    rp = rp_cache[base]
    return rp is None or rp.can_fetch(HEADERS["User-Agent"], url)


def local_path_for(url):
    """Map a URL to a file path inside OUTPUT_DIR."""
    parts = urlparse(url)
    path = unquote(parts.path)  # decode %20, %D0%... into real characters
    if path.endswith("/") or path == "":
        path += "index.html"
    if parts.query:
        root, ext = os.path.splitext(path)
        path = f"{root}_{re.sub(r'[^A-Za-z0-9]+', '_', parts.query)}{ext}"
    # Remove characters Windows doesn't allow in file names
    path = re.sub(r'[<>:"|?*]', "_", path)
    return os.path.join(OUTPUT_DIR, parts.netloc, path.lstrip("/"))


def save_file(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(content, bytes):
        with open(path, "wb") as f:
            f.write(content)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)


def fetch(url):
    try:
        resp = session.get(url, timeout=10)
        resp.raise_for_status()
        return resp
    except requests.RequestException as e:
        log(f"[error] {url}: {e}")
        return None


def download_asset(url):
    """Download a CSS/JS/image file once and return its local path."""
    if url in saved_assets:
        return saved_assets[url]
    if len(saved_assets) >= MAX_ASSETS:
        log(f"[limit] asset cap reached, skipped: {url}")
        return None
    if not allowed_by_robots(url):
        log(f"[skip] robots.txt disallows asset: {url}")
        return None
    resp = fetch(url)
    if resp is None:
        return None
    path = local_path_for(url)
    save_file(path, resp.content)
    saved_assets[url] = path
    log(f"  [asset] {url}")
    time.sleep(DELAY / 4)
    return path


def relative_link(from_file, to_file):
    rel = os.path.relpath(to_file, os.path.dirname(from_file)).replace(os.sep, "/")
    return quote(rel, safe="/")  # encode spaces and non-ASCII for the HTML/CSS


def localize_attr(tag, attr, base_url, page_file):
    value = tag.get(attr)
    if not value or value.startswith(("data:", "#")):
        return
    local = download_asset(urljoin(base_url, value.strip()))
    if local:
        tag[attr] = relative_link(page_file, local)


def localize_srcset(value, base_url, page_file):
    parts = []
    for part in value.split(","):
        pieces = part.strip().split()
        if not pieces:
            continue
        local = download_asset(urljoin(base_url, pieces[0]))
        if local:
            pieces[0] = relative_link(page_file, local)
        parts.append(" ".join(pieces))
    return ", ".join(parts)


def process_css(css_text, css_url, css_file):
    """Find url(...) references inside CSS and download them too."""
    def repl(match):
        ref = match.group(1).strip().strip("'\"")
        if ref.startswith(("data:", "#")):
            return match.group(0)
        local = download_asset(urljoin(css_url, ref))
        if local:
            return f"url('{relative_link(css_file, local)}')"
        return match.group(0)

    return re.sub(r"url\(([^)]+)\)", repl, css_text)


def rip_page(url, queue_, seen):
    resp = fetch(url)
    if resp is None:
        return None  # fetch() already logged the error

    ctype = resp.headers.get("Content-Type", "").lower()
    looks_like_html = resp.text.lstrip()[:200].lower().startswith(("<!doctype html", "<html"))
    if "html" not in ctype and not (not ctype and looks_like_html):
        log(f"[skip] not an HTML page ({ctype or 'no content type'}): {url}")
        return None

    soup = BeautifulSoup(resp.text, "lxml")
    page_file = local_path_for(url)

    # Stylesheets and icons
    for link in soup.find_all("link", rel=True, href=True):
        rels = [r.lower() for r in link["rel"]]
        if "stylesheet" in rels:
            css_url = urljoin(url, link["href"])
            r = fetch(css_url)
            if r:
                css_file = local_path_for(css_url)
                save_file(css_file, process_css(r.text, css_url, css_file))
                saved_assets[css_url] = css_file
                link["href"] = relative_link(page_file, css_file)
        elif "icon" in rels or "apple-touch-icon" in rels:
            localize_attr(link, "href", url, page_file)

    # Optionally remove Firebase scripts from the saved copy
    if STRIP_FIREBASE:
        for script in soup.find_all("script", src=True):
            if "firebase" in script["src"].lower():
                script.decompose()
                log(f"  [removed] Firebase script: {script.get('src')}")

    # Scripts
    for script in soup.find_all("script", src=True):
        localize_attr(script, "src", url, page_file)

    # Images, <picture> sources, lazy-load attributes, and video posters
    for tag in soup.find_all(["img", "source", "video"]):
        for attr in ("src", "data-src", "data-lazy-src", "data-original", "poster"):
            localize_attr(tag, attr, url, page_file)
        for attr in ("srcset", "data-srcset"):
            if tag.get(attr):
                tag[attr] = localize_srcset(tag[attr], url, page_file)

    # Social preview images (og:image, twitter:image)
    for meta in soup.find_all("meta", content=True):
        key = (meta.get("property") or meta.get("name") or "").lower()
        if key in ("og:image", "twitter:image", "twitter:image:src"):
            localize_attr(meta, "content", url, page_file)

    # Preloaded images
    for link in soup.find_all("link", href=True):
        if link.get("as") == "image":
            localize_attr(link, "href", url, page_file)

    # SVG images referenced from inline SVG
    for tag in soup.find_all(["image", "use"]):
        for attr in ("href", "xlink:href"):
            if tag.get(attr) and not tag[attr].startswith("#"):
                localize_attr(tag, attr, url, page_file)

    # Inline style url(...) references and <style> blocks
    for tag in soup.find_all(style=True):
        tag["style"] = process_css(tag["style"], url, page_file)
    for style in soup.find_all("style"):
        if style.string:
            style.string = process_css(style.string, url, page_file)

    # Queue same-site pages for crawling
    domain = urlparse(url).netloc
    for a in soup.find_all("a", href=True):
        link = urljoin(url, a["href"]).split("#")[0]
        parsed = urlparse(link)
        if parsed.netloc == domain and parsed.scheme in ("http", "https"):
            if link not in seen:
                seen.add(link)
                queue_.append(link)

    save_file(page_file, str(soup))
    log(f"[page] {url}")
    return page_file


def rip_site(start_url):
    queue_ = deque([start_url])
    seen = {start_url}
    pages = 0

    while queue_ and pages < MAX_PAGES:
        if stop_event.is_set():
            log("Stopped by user.")
            break
        url = queue_.popleft()
        if not allowed_by_robots(url):
            log(f"[skip] robots.txt disallows: {url}")
            continue
        if rip_page(url, queue_, seen):
            pages += 1
        time.sleep(DELAY)

    if pages == 0:
        log("\nNo pages were saved. See the [error] or [skip] lines above for the reason.")
    log(f"\nDone. {pages} pages and {len(saved_assets)} assets saved to ./{OUTPUT_DIR}/")


def save_zip(folder):
    archive = shutil.make_archive(folder, "zip", root_dir=folder)
    log(f"Archive saved to {archive}")
    return archive


class RipperApp:
    def __init__(self, root):
        self.root = root
        root.title("Site Ripper")
        root.geometry("680x480")
        root.minsize(560, 400)

        self.worker = None

        frame = ttk.Frame(root, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Start URL:").grid(row=0, column=0, sticky="w", pady=4)
        self.url_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.url_var).grid(row=0, column=1, columnspan=2, sticky="ew", pady=4)

        ttk.Label(frame, text="Save folder:").grid(row=1, column=0, sticky="w", pady=4)
        self.folder_var = tk.StringVar(value=os.path.abspath(OUTPUT_DIR))
        ttk.Entry(frame, textvariable=self.folder_var).grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Button(frame, text="Browse...", command=self.choose_folder).grid(row=1, column=2, padx=(6, 0), pady=4)

        ttk.Label(frame, text="Max pages:").grid(row=2, column=0, sticky="w", pady=4)
        self.pages_var = tk.StringVar(value=str(MAX_PAGES))
        ttk.Spinbox(frame, from_=1, to=10000, textvariable=self.pages_var, width=10).grid(row=2, column=1, sticky="w", pady=4)

        ttk.Label(frame, text="Delay (sec):").grid(row=3, column=0, sticky="w", pady=4)
        self.delay_var = tk.StringVar(value=str(DELAY))
        ttk.Spinbox(frame, from_=0, to=60, increment=0.5, textvariable=self.delay_var, width=10).grid(row=3, column=1, sticky="w", pady=4)

        self.zip_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(frame, text="Create .zip when finished", variable=self.zip_var).grid(row=4, column=1, sticky="w", pady=4)

        btns = ttk.Frame(frame)
        btns.grid(row=5, column=0, columnspan=3, sticky="w", pady=8)
        self.start_btn = ttk.Button(btns, text="Start", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)

        self.log_box = scrolledtext.ScrolledText(frame, height=14, state="disabled", wrap="word")
        self.log_box.grid(row=6, column=0, columnspan=3, sticky="nsew")
        frame.rowconfigure(6, weight=1)

        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(frame, textvariable=self.status_var, anchor="w").grid(row=7, column=0, columnspan=3, sticky="ew", pady=(6, 0))

        self.root.after(100, self.drain_log)

    def choose_folder(self):
        folder = filedialog.askdirectory(initialdir=self.folder_var.get() or os.getcwd())
        if folder:
            self.folder_var.set(folder)

    def write_log(self, text):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def drain_log(self):
        while True:
            try:
                msg = log_queue.get_nowait()
            except queue.Empty:
                break
            self.write_log(msg)
        self.root.after(100, self.drain_log)

    def start(self):
        global OUTPUT_DIR, MAX_PAGES, DELAY
        url = self.url_var.get().strip()
        if not url.startswith(("http://", "https://")):
            messagebox.showerror("Invalid URL", "Enter a full URL starting with http:// or https://")
            return
        try:
            pages = int(self.pages_var.get())
            delay = float(self.delay_var.get())
        except ValueError:
            messagebox.showerror("Invalid settings", "Max pages must be a whole number and delay a number.")
            return

        folder = os.path.abspath(self.folder_var.get().strip() or OUTPUT_DIR)
        OUTPUT_DIR = folder
        MAX_PAGES = pages
        DELAY = delay
        saved_assets.clear()
        rp_cache.clear()
        stop_event.clear()

        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.status_var.set("Ripping...")
        self.write_log(f"Starting: {url}")

        self.worker = threading.Thread(target=self.run_rip, args=(url, folder), daemon=True)
        self.worker.start()

    def stop(self):
        stop_event.set()
        self.status_var.set("Stopping after current request...")

    def run_rip(self, url, folder):
        try:
            rip_site(url)
            if self.zip_var.get() and os.path.isdir(folder):
                save_zip(folder)
            log("Finished.")
        except Exception as e:
            log(f"Unexpected error: {e}")
        finally:
            self.root.after(0, self.on_done)

    def on_done(self):
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.status_var.set("Ready")


if __name__ == "__main__":
    root = tk.Tk()
    RipperApp(root)
    root.mainloop()