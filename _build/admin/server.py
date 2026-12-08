#!/usr/bin/env python3
"""Local admin for makersophie.github.io.

Run:  python3 _build/admin/server.py   (or double-click 作品集後台 on the Desktop)
Opens http://localhost:8765/_admin/ — arrange the images of each project page.
Save rebuilds the site, Publish commits and pushes to GitHub.

Text stays in Notion (synced into _build/content.json). 上架／下架 starts from Notion's
Site column; switching it in the admin's home view stores an override in layout.json
(_home.site) that wins over Notion. Media lives in Documents/作品/<NN-slug>/網站/ (01.jpg, 02-half.jpg,
03-detail.jpg, 00-cover.jpg ...). Saving renames those files to match the order on the
page and records after which text section each image goes in _build/layout.json.
"""
import hashlib, json, mimetypes, os, plistlib, re, shutil, subprocess, sys, threading, time, urllib.parse, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import notion_sync  # noqa: E402  (_build/notion_sync.py)

CODE_VER = int(Path(__file__).stat().st_mtime)  # lets a newer launch replace an outdated running admin

ADMIN = Path(__file__).resolve().parent
ROOT = ADMIN.parent.parent
WORKS = Path(os.environ.get("WORKS_DIR", ROOT.parent.parent / "作品"))
CONTENT_F = ROOT / "_build" / "content.json"
LAYOUT_F = ROOT / "_build" / "layout.json"
CACHE = (Path.home() / "Library" / "Caches" / "makersophie-admin") if sys.platform == "darwin" else (ROOT / "_build" / ".cache")
PORT = int(os.environ.get("ADMIN_PORT", "8765"))
os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")

NAME_RE = re.compile(r"^(\d+)(?:-([a-z]+))?\.([A-Za-z0-9]+)$")
MARK_RE = re.compile(r"^\[\s*(\d+(?:\s*[,，、]\s*\d+)*)\s*\]$")
ZH_SPLIT = re.compile(r"^\s*#\s*中文\s*$", re.M)
IMG = {"jpg", "jpeg", "png", "webp", "heic", "tif", "tiff"}
VID = {"mp4", "mov", "m4v", "webm"}
MEDIA = IMG | VID | {"gif", "webloc"}
UNUSED = "_未使用"
TRAY_DIRS = ["網站/" + UNUSED, "網站", "圖片", "文件", "影片", "簡報"]
LOCK = threading.Lock()


# ---------- content.json ----------
def load():
    return json.loads(CONTENT_F.read_text(encoding="utf-8"))


def site_over():
    h = load_layout().get("_home")
    return (h.get("site") or {}) if isinstance(h, dict) else {}


def site_of(p, over=None):
    """Live / Hidden as the site will build it: the admin's switch, else Notion."""
    return (site_over() if over is None else over).get(p.get("slug"), p.get("site")) or "Hidden"


def load_layout():
    try:
        return json.loads(LAYOUT_F.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_layout(slug, entries):
    lay = load_layout()
    lay[slug] = entries
    tmp = LAYOUT_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(lay, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, LAYOUT_F)


def split_sections(lines):
    """Same split as build.py: a new section starts at each ### heading."""
    sections = [[]]
    for l in lines:
        if MARK_RE.match(l.strip()) or l.strip().startswith("## "):
            continue
        if l.strip().startswith("### ") and any(x.strip() for x in sections[-1]):
            sections.append([])
        sections[-1].append(l)
    return [clean_text(s) for s in sections if clean_text(s)]


def heading(sec):
    first = sec.splitlines()[0].strip() if sec else ""
    return first[4:].strip() if first.startswith("### ") else None


def section_order(stored, heads):
    """Order of the Notion text sections chosen in the admin: matched by heading, else by index."""
    used = []
    for e in stored or []:
        h, i = e.get("heading"), e.get("i")
        if h and h in heads:
            i = heads.index(h)
        elif not (isinstance(i, int) and 0 <= i < len(heads)):
            continue
        if i not in used:
            used.append(i)
    return used + [i for i in range(len(heads)) if i not in used]


def build():
    r = subprocess.run([sys.executable, str(ROOT / "_build" / "build.py")], cwd=ROOT,
                       capture_output=True, text=True, env=dict(os.environ, WORKS_DIR=str(WORKS)))
    log = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        raise RuntimeError("建置失敗：\n" + log[-3000:])
    return log[-3000:]


# ---------- media ----------
def folder_of(slug):
    if slug == "_home":  # home page media (skill tiles) live in 作品/_首頁/
        d = WORKS / "_首頁"
        (d / "網站" / UNUSED).mkdir(parents=True, exist_ok=True)
        return d
    return next(iter(sorted(WORKS.glob(f"*-{slug}"))), None)


def youtube_id(path):
    try:
        url = plistlib.loads(path.read_bytes()).get("URL", "")
    except Exception:
        url = path.read_text(errors="ignore")
    m = re.search(r"(?:v=|youtu\.be/|embed/|shorts/)([\w-]{11})", url)
    return m.group(1) if m else None


def item(folder, path):
    ext = path.suffix.lower()[1:]
    kind = "image" if ext in IMG else "video" if ext in VID else "gif" if ext == "gif" else "youtube" if ext == "webloc" else "file"
    it = {"ref": path.relative_to(folder).as_posix(), "name": path.name, "kind": kind}
    if kind == "youtube":
        it["yt"] = youtube_id(path)
    return it


def units(items):
    out, i = [], 0
    while i < len(items):
        if items[i]["layout"] == "half" and i + 1 < len(items) and items[i + 1]["layout"] == "half":
            out.append(items[i:i + 2]); i += 2
        else:
            out.append([items[i]]); i += 1
    return out


def mblock(unit):
    b = {"type": "media", "layout": unit[0]["layout"], "items": [{k: v for k, v in it.items() if k not in ("layout", "num", "crop", "fit")} for it in unit]}
    if unit[0].get("crop"):
        b["crop"] = unit[0]["crop"]
    if unit[0].get("fit"):
        b["fit"] = "text"
    return b


def look(sel, e):
    pos = e.get("pos") or []
    for k, it in enumerate(sel):
        if e.get("crop"):
            it["crop"] = e["crop"]
        if e.get("fit") == "text":
            it["fit"] = "text"
        if k < len(pos) and pos[k]:
            it["pos"] = pos[k]
    caps = e.get("captions") or []
    for k, it in enumerate(sel):
        if k < len(caps) and caps[k]:
            it["caption"] = caps[k]


def clean_text(lines):
    s = "\n".join(lines).strip("\n")
    return s.strip()


def parse(slug):
    c = load()
    p = next((x for x in c["projects"] if x.get("slug") == slug), None)
    if p is None:
        raise KeyError(slug)
    folder = folder_of(slug)
    cover, trailer, items, hover, linkthumb = None, None, [], None, None
    if folder and (folder / "網站").is_dir():
        for f in sorted((folder / "網站").iterdir()):
            m = NAME_RE.match(f.name)
            if not m or not f.is_file():
                continue
            tag, ext = m.group(2) or "", m.group(3).lower()
            if tag == "hover":  # motion played when hovering the picture on the home page
                hover = item(folder, f)
                continue
            if tag == "cover":
                cover = item(folder, f)
                continue
            if tag == "link":  # thumbnail of the live-product link card
                linkthumb = item(folder, f)
                continue
            it = item(folder, f)
            it["num"] = int(m.group(1))
            it["layout"] = tag if tag in ("half", "detail") else "full"
            if tag == "trailer":
                trailer = it
            elif ext in MEDIA:
                items.append(it)

    # hero: trailer, or the first unit of media (exactly how build.py picks it)
    hero, rest = None, items
    if trailer:
        hero = mblock([dict(trailer, layout="full")])
    elif items:
        first = units(items)[0]
        hero = mblock(first)
        rest = items[len(first):]

    doc = re.sub(r"\\([\[\]*_#>()])", r"\1", p.get("doc") or "")
    parts = ZH_SPLIT.split(doc, maxsplit=1)
    en = parts[0].splitlines()
    zh = parts[1].splitlines() if len(parts) == 2 else []
    secs, zsecs = split_sections(en), split_sections(zh)
    lay = load_layout().get(slug)
    if isinstance(lay, list):  # older format: image placements only
        lay = {"images": lay}
    if hero and lay and lay.get("hero"):
        h = lay["hero"]
        if h.get("crop"):
            hero["crop"] = h["crop"]
        if h.get("fit") == "text":
            hero["fit"] = "text"
        for k, it in enumerate(hero["items"]):
            if k < len(h.get("pos") or []) and h["pos"][k]:
                it["pos"] = h["pos"][k]
            if k < len(h.get("captions") or []) and h["captions"][k]:
                it["caption"] = h["captions"][k]
    order = section_order((lay or {}).get("sections"), [heading(x) for x in secs])
    secs = [secs[i] for i in order]
    if len(zsecs) == len(order):
        zsecs = [zsecs[i] for i in order]
    heads = [heading(x) for x in secs]

    # where each image goes: after text section k (0 = right after the hero)
    slots = {}
    by_num = {it["num"]: it for it in rest}
    used = set()
    if lay is not None:  # arranged in this admin before
        for e in lay.get("images", []):
            k = heads.index(e["heading"]) + 1 if e.get("heading") in heads else min(e.get("after", 0), len(secs))
            sel = [by_num[n] for n in e.get("nums", []) if n in by_num]
            look(sel, e)
            used.update(it["num"] for it in sel)
            if sel:
                slots.setdefault(k, []).append(sel)
    elif any(MARK_RE.match(l.strip()) for l in en):  # [NN] lines in the Notion text
        count, cur_has = 0, False
        for l in en:
            t = l.strip()
            if t.startswith("## "):
                continue
            m = MARK_RE.match(t)
            if m:
                sel = [by_num[int(n)] for n in re.split(r"\s*[,，、]\s*", m.group(1)) if int(n) in by_num]
                used.update(it["num"] for it in sel)
                if sel:
                    slots.setdefault(count, []).append(sel)
                continue
            if t.startswith("### ") and cur_has:
                cur_has = False
            if t and not cur_has:
                cur_has, count = True, count + 1
    else:  # spread evenly after each section, as build.py does
        groups = units(rest)
        if secs:
            base, extra = divmod(len(groups), len(secs))
            k = 0
            for i in range(len(secs)):
                take = base + (1 if i < extra else 0)
                if groups[k:k + take]:
                    slots.setdefault(i + 1, []).append([it for g in groups[k:k + take] for it in g])
                k += take
            used.update(it["num"] for it in rest)
    left = [it for it in rest if it["num"] not in used]
    if left:
        slots.setdefault(len(secs), []).append(left)

    blocks = []
    for k in range(len(secs) + 1):
        if k:
            blocks.append({"type": "text", "i": order[k - 1], "en": secs[k - 1], "zh": zsecs[k - 1] if k - 1 < len(zsecs) else ""})
        for sel in slots.get(k, []):
            blocks += [mblock(u) for u in units(sel)]
    if len(zsecs) > len(secs) and blocks:
        extra_zh = "\n\n".join(zsecs[len(secs):])
        texts = [b for b in blocks if b["type"] == "text"]
        if texts:
            texts[-1]["zh"] = (texts[-1]["zh"] + "\n\n" + extra_zh).strip()

    fields = {k: v for k, v in p.items() if k != "doc"}
    return {"slug": slug, "fields": fields, "hero": hero, "blocks": blocks, "cover": cover, "hover": hover, "linkthumb": linkthumb,
            "folder": folder.name if folder else None, "tray": tray(folder)}


def tray(folder):
    if not folder:
        return []
    groups, seen = [], set()
    for d in TRAY_DIRS:
        base = folder / d
        if not base.is_dir():
            continue
        found = []
        if d == "網站":  # loose files in 網站 that don't follow the naming yet
            cands = [f for f in sorted(base.iterdir()) if f.is_file() and not NAME_RE.match(f.name)]
        else:
            cands = sorted(f for f in base.rglob("*") if f.is_file() and len(f.relative_to(base).parts) <= 3)
        for f in cands:
            if any(part.startswith(".") for part in f.relative_to(folder).parts) or f in seen:
                continue
            if d != "網站/" + UNUSED and UNUSED in f.relative_to(folder).parts:
                continue
            if f.suffix.lower()[1:] not in MEDIA:
                continue
            seen.add(f)
            found.append(item(folder, f))
            if len(found) >= 300:
                break
        if found:
            groups.append({"dir": "未使用" if d.endswith(UNUSED) else d, "items": found})
    return groups


def safe_path(folder, ref):
    p = (folder / ref).resolve()
    if not str(p).startswith(str(folder.resolve()) + os.sep):
        raise ValueError("bad path")
    return p


def free_name(d, name):
    d.mkdir(parents=True, exist_ok=True)
    stem, ext = os.path.splitext(name)
    cand, n = d / name, 2
    while cand.exists():
        cand = d / f"{stem}-{n}{ext}"; n += 1
    return cand


CROP_RE = re.compile(r"^\d{1,2}/\d{1,2}$")
POS_RE = re.compile(r"^\d{1,3}(?:\.\d+)?% \d{1,3}(?:\.\d+)?%$")


def look_of(b):
    """Crop ratio and per-image focus point of a block, as stored in layout.json."""
    out = {}
    if b.get("fit") == "text":  # image width follows the reading column instead of the full page
        out["fit"] = "text"
    if CROP_RE.match(b.get("crop") or ""):
        out["crop"] = b["crop"]
        pos = [it.get("pos") if POS_RE.match(it.get("pos") or "") else None for it in b.get("items", [])]
        if any(pos):
            out["pos"] = pos
    # captions, one per image: {"en": "...", "zh": "..."}; empty ones are dropped
    caps = []
    for it in b.get("items", []):
        c = it.get("caption") or {}
        c = {k: str(v).strip() for k, v in c.items() if k in ("en", "zh") and str(v or "").strip()}
        caps.append(c or None)
    if any(caps):
        out["captions"] = caps
    return out


def draft_cover(slug):
    """A taken-down project has no built media yet: show its 網站/00-cover.* from the works folder."""
    folder = folder_of(slug)
    for x in sorted(folder.glob("網站/00-cover.*")) if folder else []:
        return f"/thumb?slug={urllib.parse.quote(slug)}&ref={urllib.parse.quote(str(x.relative_to(folder)))}&w=300"
    return None


def home_state():
    """Home page as the admin edits it: the intro (read-only, from Notion) and the Selected Projects list."""
    c, lay = load(), load_layout()
    over = site_over()
    allp = sorted((p for p in c["projects"] if p.get("slug")), key=lambda p: p.get("order") or 999)
    live = [p for p in allp if site_of(p, over) == "Live"]
    slugs = {p["slug"] for p in live}
    sel = (lay.get("_home") or {}).get("selected")
    if not isinstance(sel, list):  # never arranged in the admin yet: start from Tier = Feature
        sel = [p["slug"] for p in live if p.get("tier") == "Feature"]
    def media(s, name):
        f = ROOT / "media" / s / name
        return f"/media/{s}/{name}?v={int(f.stat().st_mtime)}" if f.exists() else None
    by = {p["slug"]: p for p in live}
    chosen = (lay.get("_home") or {}).get("skills") or {}
    skills = []
    for s in c.get("skills") or []:
        p = by.get(s.get("slug")) or {}
        skills.append(dict(s, media=chosen.get(s["key"]), project=p.get("title"),
                           fallback=media(s.get("slug") or "", "cover-l.webp") or media(s.get("slug") or "", "cover.webp"),
                           fallback_hover=media(s.get("slug") or "", "hover.mp4")))
    return {"intro": c["site"].get("intro"), "intro_zh": c["site"].get("intro_zh"), "skills": skills,
            "selected": [s for s in sel if s in slugs],
            "site": {p["slug"]: site_of(p, over) for p in allp},
            "notion_site": {p["slug"]: p.get("site") or "Hidden" for p in allp},
            "projects": [{"slug": p["slug"], "title": p.get("title"), "title_zh": p.get("title_zh"), "year": p.get("year"),
                          "oneliner": p.get("oneliner"), "oneliner_zh": p.get("oneliner_zh"),
                          "cover": media(p["slug"], "cover-l.webp") or media(p["slug"], "cover.webp")
                                   or draft_cover(p["slug"]),
                          "hover": bool(media(p["slug"], "hover.mp4"))} for p in allp]}


def save_home(data):
    c = load()
    notion = {p["slug"]: p.get("site") or "Hidden" for p in c["projects"] if p.get("slug")}
    over = dict(site_over())
    for s, v in (data.get("site") or {}).items():
        if s in notion and v in ("Live", "Hidden"):
            if v == notion[s]:
                over.pop(s, None)  # same as Notion: no override needed
            else:
                over[s] = v
    live = {s for s in notion if over.get(s, notion[s]) == "Live"}
    sel = [s for s in data.get("selected") or [] if isinstance(s, str) and s in live]
    keys = {s["key"] for s in load().get("skills") or []}
    folder, skills = folder_of("_home"), {}
    for k, m in (data.get("skills") or {}).items():
        if k in keys and isinstance(m, dict) and m.get("ref") and safe_path(folder, m["ref"]).exists():
            e = {"ref": m["ref"], "kind": m.get("kind"), "name": m.get("name")}
            if m.get("kind") in ("video", "gif"):
                e["start"] = max(0.0, float(m.get("start") or 0))
                e["end"] = float(m["end"]) if m.get("end") is not None else None
            skills[k] = e
    keep = {k: v for k, v in (load_layout().get("_home") or {}).items() if k not in ("selected", "skills", "site")}  # e.g. tile_ratio
    save_layout("_home", dict(keep, selected=list(dict.fromkeys(sel)), skills=skills, site=over))
    return build()


def save_linkthumb(folder, lt):
    """網站/00-link.<ext>: picture on the card that links to the live product. None = use the cover."""
    site = folder / "網站"
    site.mkdir(exist_ok=True)
    old = [f for f in site.iterdir() if f.is_file() and (NAME_RE.match(f.name) or [0, 0, ""])[2] == "link"]
    if not lt:
        for f in old:
            os.replace(f, free_name(site / UNUSED, f.name))
        return
    src = safe_path(folder, lt["ref"])
    if any(src == f.resolve() for f in old):
        return
    tmp = site / (".link-tmp" + src.suffix.lower())
    shutil.copy2(src, tmp)
    for f in old:
        os.replace(f, free_name(site / UNUSED, f.name))
    os.replace(tmp, site / ("00-link" + src.suffix.lower()))


def save_hover(folder, hv):
    """Write 網站/00-hover.mp4 from any video or GIF, trimmed to [start, end] seconds, no sound."""
    site = folder / "網站"
    old = [f for f in site.iterdir() if f.is_file() and (NAME_RE.match(f.name) or [0, 0, ""])[2] == "hover"]
    if not hv:
        for f in old:
            os.replace(f, free_name(site / UNUSED, f.name))
        return
    src = safe_path(folder, hv["ref"])
    start = max(0.0, float(hv.get("start") or 0))
    end = hv.get("end")
    same = any(src == f.resolve() for f in old)
    if same and not start and end is None:
        return  # nothing to change
    tmp = site / ".hover-tmp.mp4"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}"]
    if end is not None and float(end) > start:
        cmd += ["-t", f"{float(end) - start:.2f}"]
    cmd += ["-i", str(src), "-an", "-vf", "scale='min(1600,iw)':-2,format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode or not tmp.exists():
        raise RuntimeError("動態轉檔失敗：" + r.stderr[-500:])
    for f in old:
        os.replace(f, free_name(site / UNUSED, f.name))
    os.replace(tmp, site / "00-hover.mp4")


def make_preview(path):
    """Small H.264 copy of a video or GIF that every browser can play, for trimming in the admin."""
    st = path.stat()
    key = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime}|pv".encode()).hexdigest()
    out = CACHE / f"{key}.mp4"
    if out.exists():
        return out
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = CACHE / f"{key}.tmp.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-an", "-vf", "scale='min(800,iw)':-2,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-movflags", "+faststart", str(tmp)], capture_output=True)
    if tmp.exists() and tmp.stat().st_size:
        os.replace(tmp, out)
        return out
    return None


def save_project(slug, data):
    folder = folder_of(slug)
    if "linkthumb" in data and folder:  # before renaming, while the picked file's name still points at it
        save_linkthumb(folder, data["linkthumb"])
    blocks = [b for b in data.get("blocks", []) if b]
    media_list = []  # (block index or 'hero', item, layout)
    hero = data.get("hero")
    if hero and hero.get("items"):
        for it in hero["items"]:
            media_list.append(("hero", it, hero.get("layout") or "full"))
    for bi, b in enumerate(blocks):
        if b["type"] == "media":
            for it in b.get("items", []):
                media_list.append((bi, it, b.get("layout") or "full"))

    nums = {}  # id(item dict) -> number
    if media_list or data.get("cover") is not None:
        if not folder:
            raise RuntimeError(f"找不到作品資料夾：作品/NN-{slug}")
        site = folder / "網站"
        site.mkdir(exist_ok=True)
        stage = site / ".排序中"
        if stage.exists() and any(stage.iterdir()):
            raise RuntimeError("網站/.排序中 裡還有上次沒搬完的檔案，請先檢查")
        stage.mkdir(exist_ok=True)
        width = max(2, len(str(len(media_list))))

        # resolve sources
        plan, moved = [], set()
        for i, (_, it, layout) in enumerate(media_list, 1):
            src = safe_path(folder, it["ref"])
            if not src.is_file():
                raise RuntimeError(f"找不到檔案：{it['ref']}")
            ext = src.suffix.lower()[1:]
            if ext == "webloc":
                suffix = "-half" if layout == "half" else "-detail" if layout == "detail" else "-youtube"
            else:
                suffix = "-half" if layout == "half" else "-detail" if layout == "detail" else ""
            final = f"{i:0{width}d}{suffix}.{ext}"
            in_site = src.parent in (site.resolve(), (site / UNUSED).resolve())
            is_cover = (NAME_RE.match(src.name) or [None, None, None])[2] == "cover" if src.parent == site.resolve() else False
            mode = "move" if in_site and not is_cover and src not in moved else "copy"
            if mode == "move":
                moved.add(src)
            plan.append((src, final, mode))
            nums[i] = final

        # cover
        cover = data.get("cover")
        old_covers = [f for f in site.iterdir() if f.is_file() and (NAME_RE.match(f.name) or [0, 0, ""])[2] == "cover"]
        cover_src, keep_cover = None, True
        if cover is None:
            keep_cover = False
        else:
            cs = safe_path(folder, cover["ref"])
            if not any(cs == f.resolve() for f in old_covers):
                cover_src, keep_cover = cs, False
        if cover_src:
            staged_cover = stage / ("cover" + cover_src.suffix.lower())
            shutil.copy2(cover_src, staged_cover)

        # 1) move the files that will be renamed out of the way
        staged = []
        for k, (src, final, mode) in enumerate(plan):
            if mode == "move":
                tmp = stage / f"{k:04d}{src.suffix.lower()}"
                os.replace(src, tmp)
                staged.append((tmp, final))
            else:
                staged.append((src, final))
        # 2) anything numbered still in 網站 is no longer on the page -> 未使用
        for f in list(site.iterdir()):
            m = NAME_RE.match(f.name)
            if not f.is_file() or not m:
                continue
            if (m.group(2) == "cover" and keep_cover) or m.group(2) in ("hover", "link"):
                continue
            os.replace(f, free_name(site / UNUSED, f.name))
        # 3) put everything in place under its new name
        for (src, final), (_, _, mode) in zip(staged, plan):
            dst = site / final
            if mode == "move":
                os.replace(src, dst)
            else:
                shutil.copy2(src, dst)
        if cover_src:
            os.replace(staged_cover, site / ("00-cover" + cover_src.suffix.lower()))
        try:
            stage.rmdir()
        except OSError:
            pass

    if "hover" in data and folder:
        save_hover(folder, data["hover"])

    # record after which text section each image block sits
    entries, n, k = [], 1 + (len(hero["items"]) if hero and hero.get("items") else 0), 0
    heads = [heading(b.get("en", "")) for b in blocks if b["type"] == "text"]
    for b in blocks:
        if b["type"] == "text":
            k += 1
        elif b.get("items"):
            e = {"after": k, "heading": heads[k - 1] if k else None, "nums": list(range(n, n + len(b["items"])))}
            e.update(look_of(b))
            entries.append(e)
            n += len(b["items"])
    sections = [{"i": b.get("i"), "heading": heading(b.get("en", ""))} for b in blocks if b["type"] == "text"]
    out = {"sections": sections, "images": entries}
    if hero and hero.get("items") and look_of(hero):
        out["hero"] = look_of(hero)
    save_layout(slug, out)
    return build()


def make_thumb(path, w):
    st = path.stat()
    key = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime}|{w}".encode()).hexdigest()
    out = CACHE / f"{key}.jpg"
    if out.exists():
        return out
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = CACHE / f"{key}.tmp.jpg"
    ext = path.suffix.lower()[1:]
    if ext in VID:
        for ss in (["-ss", "0.5"], []):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ss, "-i", str(path), "-frames:v", "1",
                            "-vf", f"scale='min({w},iw)':-2", str(tmp)], capture_output=True)
            if tmp.exists() and tmp.stat().st_size:
                break
    else:
        try:
            from PIL import Image, ImageOps
            im = Image.open(path)
            im.draft("RGB", (w, w))
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            im.thumbnail((w, w * 4))
            im.save(tmp, "JPEG", quality=82)
        except Exception:
            if sys.platform == "darwin":
                subprocess.run(["sips", "-s", "format", "jpeg", "-Z", str(w), str(path), "--out", str(tmp)], capture_output=True)
    if tmp.exists() and tmp.stat().st_size:
        os.replace(tmp, out)
        return out
    return None


def publish():
    def git(*a):
        r = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        return r.returncode, (r.stdout + r.stderr).strip()
    git("add", "-A")
    if git("diff", "--cached", "--quiet")[0] == 0:
        return "沒有新的變更，網站已是最新。"
    code, out = git("commit", "-m", "Update site from admin " + time.strftime("%Y-%m-%d %H:%M"))
    if code:
        raise RuntimeError(out)
    code, out2 = git("push")
    if code:
        raise RuntimeError("推送失敗：\n" + out2)
    return "已上架，GitHub Pages 約一分鐘後更新。"


# ---------- http ----------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = urllib.parse.unquote(u.path)
        try:
            if path == "/api/ping":
                return self.send(200, {"ok": True, "ver": CODE_VER})
            if path == "/api/projects":
                c, over = load(), site_over()
                return self.send(200, [dict({k: p.get(k) for k in ("slug", "title", "interaction", "order", "status")}, site=site_of(p, over))
                                       for p in c["projects"] if p.get("slug")])
            if path == "/api/home":
                return self.send(200, home_state())
            if path.startswith("/api/project/"):
                return self.send(200, parse(path.split("/")[3]))
            if path == "/preview":
                folder = folder_of(q["slug"][0])
                pv = make_preview(safe_path(folder, q["ref"][0]))
                if not pv:
                    return self.send(404, "no preview", "text/plain")
                data = pv.read_bytes()
                rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
                if rng:
                    a = int(rng.group(1) or 0)
                    b = int(rng.group(2)) if rng.group(2) else len(data) - 1
                    chunk = data[a:b + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {a}-{a + len(chunk) - 1}/{len(data)}")
                else:
                    chunk = data
                    self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return
            if path == "/thumb":
                folder = folder_of(q["slug"][0])
                src = safe_path(folder, q["ref"][0])
                w = min(int(q.get("w", ["800"])[0]), 2000)
                if src.suffix.lower() == ".gif" and q.get("anim") and src.stat().st_size < 20e6:
                    return self.send(200, src.read_bytes(), "image/gif", {"Cache-Control": "no-cache"})
                t = make_thumb(src, w)
                if not t:
                    return self.send(404, "no preview", "text/plain")
                data = t.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache")  # file names get reused after renames, so never trust a cached thumbnail
                self.end_headers()
                self.wfile.write(data)
                return
            if path in ("/", "/_admin"):
                return self.send(302, "", "text/plain", {"Location": "/_admin/"})
            # static: the admin page and the built site itself (for preview)
            f = (ADMIN / "editor.html") if path == "/_admin/" else (ROOT / path.lstrip("/")).resolve()
            if f.is_dir():
                f = f / "index.html"
            if not str(f).startswith(str(ROOT.resolve())) or not f.is_file():
                return self.send(404, "not found", "text/plain")
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            return self.send(200, f.read_bytes(), ctype)
        except Exception as e:
            return self.send(500, {"error": str(e)})

    def do_POST(self):
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            with LOCK:
                if path.startswith("/api/project/"):
                    slug = path.split("/")[3]
                    log = save_project(slug, json.loads(self.body()))
                    return self.send(200, {"ok": True, "log": log, "project": parse(slug)})
                if path == "/api/home":
                    log = save_home(json.loads(self.body()))
                    return self.send(200, {"ok": True, "log": log, "home": home_state()})
                if path.startswith("/api/upload/"):
                    folder = folder_of(path.split("/")[3])
                    if not folder:
                        return self.send(400, {"error": "找不到作品資料夾"})
                    name = os.path.basename(q.get("name", ["upload"])[0]).lstrip(".") or "upload"
                    dst = free_name(folder / "網站" / UNUSED, name)
                    dst.write_bytes(self.body())
                    return self.send(200, item(folder, dst))
                if path == "/api/build":
                    return self.send(200, {"ok": True, "log": build()})
                if path == "/api/notion-token":
                    notion_sync.save_token(json.loads(self.body()).get("token"))
                    return self.send(200, {"ok": True})
                if path == "/api/notion-sync":
                    try:
                        changed = notion_sync.sync()
                    except LookupError:
                        return self.send(200, {"ok": False, "need_token": True})
                    log = build()
                    return self.send(200, {"ok": True, "changed": changed, "log": log})
                if path == "/api/quit":  # only from this machine: a newer launch asks the old admin to step aside
                    self.send(200, {"ok": True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
                if path == "/api/publish":
                    return self.send(200, {"ok": True, "message": publish()})
            return self.send(404, {"error": "unknown"})
        except Exception as e:
            return self.send(500, {"error": str(e)})


def main():
    url = f"http://localhost:{PORT}/_admin/"
    import urllib.request
    srv = None
    for attempt in range(2):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
            break
        except OSError:
            # already running: keep it if it runs this same code, else ask it to quit and take over
            try:
                ver = json.loads(urllib.request.urlopen(f"http://localhost:{PORT}/api/ping", timeout=2).read()).get("ver")
            except Exception:
                ver = None
            if attempt or ver == CODE_VER:
                print("後台已經在執行了：", url)
                webbrowser.open(url)
                return
            print("後台程式有更新，重新啟動…")
            try:
                urllib.request.urlopen(urllib.request.Request(f"http://localhost:{PORT}/api/quit", data=b"{}", method="POST"), timeout=2)
            except Exception:
                pass
            time.sleep(1.5)
    print("作品集後台：", url)
    print("關掉這個視窗就會停止後台。")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
