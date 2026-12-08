#!/usr/bin/env python3
"""Build makersophie.github.io from Notion content + Documents/作品/*/網站.

Usage: python3 _build/build.py
  Every project with a Room is listed; Status "To Do" shows a (wip) tag.
"""
import html, json, os, re, subprocess, sys, plistlib, shutil
from pathlib import Path
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
WORKS = Path(os.environ.get("WORKS_DIR", ROOT.parent.parent / "作品"))
CONTENT = json.loads((ROOT / "_build" / "content.json").read_text(encoding="utf-8"))
# where images sit between the text sections, arranged in the local admin (_build/admin)
LAYOUT_F = ROOT / "_build" / "layout.json"
LAYOUT = json.loads(LAYOUT_F.read_text(encoding="utf-8")) if LAYOUT_F.exists() else {}
PREVIEW = "--preview" in sys.argv
ROOMS = ["Objects", "Spaces", "Client / Company Works", "Hackathon", "Experiments"]
TYPE_ZH = {"Workshop": "工作坊", "Fellowship": "研究員計畫", "Hackathon": "黑客松"}
FEED_TYPES = set()  # the "Recently" list on the home page is turned off; add types back to show it
IMG_EXT = {"jpg", "jpeg", "png", "webp", "heic", "tif", "tiff"}
VID_EXT = {"mp4", "mov", "m4v", "webm"}
NAME_RE = re.compile(r"^(\d+)(?:-([a-z]+))?\.([A-Za-z0-9]+)$")
E = html.escape
CSS_VER = ""
LANGS = ("en", "zh")
UI = {
    "en": {"index": "Index", "about": "About", "email": "Email", "switch": "中文", "viewall": "View all",
           "works": "Works", "next": "Next", "doc": "Documentation ↓", "recently": "Recently",
           "allworks": "All works", "seeall": "See all works →", "html": "en"},
    "zh": {"index": "首頁", "about": "關於", "email": "信箱", "switch": "EN", "viewall": "全部作品",
           "works": "作品", "next": "下一件", "doc": "內文 ↓", "recently": "近期",
           "allworks": "全部作品", "seeall": "看全部作品 →", "html": "zh-Hant"},
}
TAG_ZH = {"WIP": "進行中", "New": "新作"}
FIELD_ZH = {"Space Design": "空間設計", "Research": "研究", "Physical Computing": "物理運算",
            "Creative works": "創作", "UX design": "使用者經驗設計", "Spatial Interaction": "空間互動",
            "Service Design": "服務設計"}
ROOM_ZH = {"Objects": "物件", "Spaces": "空間", "Hackathon": "黑客松",
           "Client / Company Works": "業主／公司專案", "Experiments": "實驗"}
ZH_SPLIT = re.compile(r"^\s*#\s*中文\s*$", re.M)


def T(obj, key, lang):
    """Field in the page language; Chinese falls back to English when empty."""
    if lang == "zh" and (obj.get(key + "_zh") or "").strip():
        return obj[key + "_zh"]
    return obj.get(key) or ""


def doc_for(p, lang):
    """Notion page body: English above a '# 中文' heading, Chinese below it.
    Notion "Public only" (company work with private details): no text on the site, only pictures and the Link card."""
    if p.get("public_only"):
        return ""
    parts = ZH_SPLIT.split(p.get("doc") or "", maxsplit=1)
    if lang == "zh" and len(parts) == 2 and parts[1].strip():
        return parts[1]
    return parts[0]


def has_text(doc):
    """True when the documentation has words, not only [NN] image markers."""
    return any(l.strip() and not MARK_RE.match(l.strip().replace("\\", "")) for l in (doc or "").splitlines())


def kind_of(p):
    """Left index and View all share one grouping: the interaction type."""
    return p.get("interaction") if p.get("interaction") in INTERACTIONS else "Other"


def kind_name(k, lang):
    return (INTERACTION_ZH.get(k, "其他") if lang == "zh" else k)


def room_name(room, lang):
    return ROOM_ZH.get(room, room) if lang == "zh" else room


# ---------- media ----------
def fresh(src, dst):
    return dst.exists() and dst.stat().st_size > 0 and dst.stat().st_mtime >= src.stat().st_mtime


def img_out(src, dst, width, done=None):
    if (fresh(src, dst) if done is None else done):
        return
    im = ImageOps.exif_transpose(Image.open(src))
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, "WEBP", quality=80, method=5)


def vid_out(src, dst, width=1600, done=None):
    if (fresh(src, dst) if done is None else done):
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    vf = f"scale='min({width},iw)':-2,format=yuv420p"
    tmp = Path("/tmp") / f"build_{os.getpid()}.mp4"  # write outside the repo so a failure leaves no junk
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-an", "-vf", vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                    "-movflags", "+faststart", str(tmp)], check=True)
    shutil.copyfile(tmp, dst)


def youtube_id(webloc):
    try:
        url = plistlib.loads(webloc.read_bytes()).get("URL", "")
    except Exception:
        url = webloc.read_text(errors="ignore")
    m = re.search(r"(?:v=|youtu\.be/|embed/|shorts/)([\w-]{11})", url)
    return m.group(1) if m else None


def ver(dst):
    """Cache-busting suffix so browsers fetch a replaced image right away."""
    return "?v=%d" % int(dst.stat().st_mtime)


def collect_media(p):
    """Return (cover, trailer_id, items) for a project. items: dicts with kind/src/layout."""
    folder = next(iter(sorted(WORKS.glob(f"*-{p['slug']}"))), None)
    if not folder or not (folder / "網站").is_dir():
        return None, None, []
    out = ROOT / "media" / p["slug"]
    # .sources.json remembers which source file made each output, so renaming files in
    # 網站/ (as the admin does when you reorder) always regenerates the right image
    man_f = out / ".sources.json"
    try:
        man = json.loads(man_f.read_text())
        boot = False
    except Exception:
        man, boot = {}, True
    made = set()

    def done(src, dst):
        st = src.stat()
        # name|size|mtime (not the inode: it differs between this Mac and other mounts of the folder)
        sig = f"{src.name}|{st.st_size}|{int(st.st_mtime)}"
        made.add(dst.name)
        same = (man.get(dst.name) or "").split("|")[:3] == sig.split("|")
        if (boot and fresh(src, dst)) or (same and dst.exists() and dst.stat().st_size > 0):
            man[dst.name] = sig
            return True
        man[dst.name] = sig
        return False

    cover, trailer, items = None, None, []
    for f in sorted((folder / "網站").iterdir()):
        m = NAME_RE.match(f.name)
        if not m:
            continue
        num, tag, ext = m.group(1), (m.group(2) or ""), m.group(3).lower()
        if tag == "link" and ext in IMG_EXT | {"gif"}:  # thumbnail for the live-product link card
            dst = out / "link.webp"
            img_out(f, dst, 600, done(f, dst))
            p["link_thumb"] = f"media/{p['slug']}/link.webp" + ver(dst)
            continue
        if tag == "cover" and ext in IMG_EXT | {"gif"}:
            dst = out / "cover.webp"
            img_out(f, dst, 1000, done(f, dst))
            cover = f"media/{p['slug']}/cover.webp" + ver(dst)
            big = out / "cover-l.webp"  # large version for the home page's selected projects
            img_out(f, big, 1800, done(f, big))
            p["cover_l"] = f"media/{p['slug']}/cover-l.webp" + ver(big)
            continue
        if tag == "hover" and (ext == "gif" or ext in VID_EXT):
            # motion shown when hovering the project's picture on the home page
            dst = out / "hover.mp4"
            try:
                vid_out(f, dst, 1600, done(f, dst))
                p["hover"] = f"media/{p['slug']}/hover.mp4" + ver(dst)
            except subprocess.CalledProcessError:
                print(f"  note: {f.name} could not be converted to video")
            continue
        layout = tag if tag in ("half", "detail") else "full"
        if ext == "webloc":
            yid = youtube_id(f)
            if not yid:
                continue
            if tag == "trailer":
                trailer = yid
            else:
                items.append({"kind": "youtube", "id": yid, "layout": layout, "num": int(num)})
        elif ext == "gif" or ext in VID_EXT:
            dst = out / f"{num}.mp4"
            try:
                vid_out(f, dst, 1000 if layout != "full" else 1600, done(f, dst))
                items.append({"kind": "video", "src": f"media/{p['slug']}/{num}.mp4" + ver(dst), "layout": layout, "num": int(num)})
            except subprocess.CalledProcessError:
                # e.g. an animated WebP saved as .gif: keep it animated as WebP instead
                made.discard(f"{num}.mp4")
                man.pop(f"{num}.mp4", None)
                dst = out / f"{num}.webp"
                if not done(f, dst):
                    im = Image.open(f)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    im.save(dst, "WEBP", save_all=True, quality=80, loop=0)
                items.append({"kind": "image", "src": f"media/{p['slug']}/{num}.webp" + ver(dst), "layout": layout, "num": int(num)})
                print(f"  note: {f.name} is not a real GIF/video, kept as animated WebP")
        elif ext in IMG_EXT:
            dst = out / f"{num}.webp"
            img_out(f, dst, 1200 if layout != "full" else 2000, done(f, dst))
            items.append({"kind": "image", "src": f"media/{p['slug']}/{num}.webp" + ver(dst), "layout": layout, "num": int(num)})
    if out.is_dir():
        for f in out.iterdir():  # outputs whose source was removed or renamed
            if f.is_file() and not f.name.startswith(".") and f.name not in made:
                f.unlink()
                man.pop(f.name, None)
        man_f.write_text(json.dumps(man, ensure_ascii=False, indent=0))
    return cover, trailer, items


# ---------- text ----------
def inline(s):
    s = E(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[(.+?)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', s)
    return s


def md(text):
    out, para, lst = [], [], []

    def flush():
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()
        if lst:
            out.append("<ul>" + "".join(f"<li>{inline(x)}</li>" for x in lst) + "</ul>")
            lst.clear()

    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("<") or MARK_RE.match(s):
            flush()
            continue
        if s.startswith("## "):
            flush()  # the "Documentation" heading is rendered by the template
            continue
        if s.startswith("### "):
            flush()
            out.append(f"<h3>{inline(s[4:])}</h3>")
        elif s.startswith(("- ", "* ")):
            if para:
                flush()
            lst.append(s[2:])
        else:
            if lst:
                flush()
            para.append(s)
    flush()
    return "\n".join(out)


# ---------- layout ----------
def page(title, body_class, center, right, path, lang="en", current=None, projects=(), after=""):
    """path: page path inside a language tree, e.g. "work/joogie/" or ""."""
    depth = path.count("/") + (1 if lang == "zh" else 0)
    up = "../" * depth                       # to site root (assets, media)
    home = up + ("zh/" if lang == "zh" else "")  # to this language's root
    other = up + ("" if lang == "zh" else "zh/") + ("" if body_class == "sg" else path)
    u = UI[lang]
    nav_groups = []
    for room in INTERACTIONS + ["Other"]:
        rows = [p for p in projects if kind_of(p) == room]
        if not rows:
            continue
        links = []
        for p in rows:
            cur = ' aria-current="page"' if p["slug"] == current else ""
            tag = ' <span class="tag">(%s)</span>' % E(TAG_ZH.get(p["tag"], p["tag"]) if lang == "zh" else p["tag"].lower()) if p.get("tag") else ""
            links.append('<li><a href="%swork/%s/"%s>%s%s</a></li>' % (home, p["slug"], cur, E(T(p, "title", lang)), tag))
        nav_groups.append('<p class="group">( %s )</p><ul>%s</ul>' % (E(kind_name(room, lang)), "".join(links)))
    index = f'<a class="viewall" href="{home}all/">{u["viewall"]}</a>' + "".join(nav_groups)
    return f"""<!doctype html>
<html lang="{u['html']}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sophie Lee</title>
<link rel="icon" href="{up}favicon.ico" sizes="any">
<link rel="icon" type="image/png" href="{up}assets/favicon-32.png">
<link rel="apple-touch-icon" href="{up}assets/apple-touch-icon.png">
<meta name="description" content="{E(T(CONTENT['site'], 'intro', lang))}">
{'<meta name="robots" content="noindex">' if path.startswith("for/") else ""}
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;1,6..72,400&family=Instrument+Sans:wght@400;500;600{'&family=Noto+Serif+TC:wght@400;500' if lang == 'zh' else ''}&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{up}assets/style.css{CSS_VER}">
</head><body class="{body_class}">
<header class="top"><a href="{home}">{u['index']}</a><a href="{home}about/">{u['about']}</a><span><a class="lang" href="{other}" hreflang="{UI['zh' if lang == 'en' else 'en']['html']}">{u['switch']}</a><a href="mailto:{E(CONTENT['site']['email'])}">{u['email']}</a></span></header>
<details class="mobile-index"><summary>{u['works']}</summary>{index}</details>
<div class="frame">
<nav class="index" aria-label="Works">{index}</nav>
<main class="center">{center}</main>
<aside class="right">{right}</aside>
</div>
{after}
</body></html>
"""


CROP_RE = re.compile(r"^\d{1,2}/\d{1,2}$")
POS_RE = re.compile(r"^\d{1,3}(?:\.\d+)?% \d{1,3}(?:\.\d+)?%$")


def crop_attr(it):
    """Fill mode chosen in the admin: crop to a ratio (e.g. 4/3) instead of the photo's own shape."""
    c = it.get("crop") or ""
    fit = " fit" if it.get("fit") == "text" else ""  # width follows the reading column
    return (" crop" + fit, f' style="--ar:{c}"') if CROP_RE.match(c) else (fit, "")


def media_html(items, up):
    out, i = [], 0
    while i < len(items):
        it = items[i]
        cls, sty = crop_attr(it)
        if it["layout"] == "half" and i + 1 < len(items) and items[i + 1]["layout"] == "half":
            out.append(f'<div class="pair{cls}"{sty}>{one(it, up)}{one(items[i + 1], up)}</div>')
            i += 2
            continue
        out.append(f'<div class="m {it["layout"]}{cls}"{sty}>{one(it, up)}</div>')
        i += 1
    return "\n".join(out)


def apply_look(sel, e):
    """Copy an admin entry's crop ratio and per-image positions onto the media items."""
    pos = e.get("pos") or []
    for k, it in enumerate(sel):
        it["crop"] = e.get("crop")
        it["fit"] = "text" if e.get("fit") == "text" else None
        it["pos"] = pos[k] if k < len(pos) and POS_RE.match(pos[k] or "") else None
    caps = e.get("captions") or []
    for k, it in enumerate(sel):
        it["caption"] = caps[k] if k < len(caps) and isinstance(caps[k], dict) else None


MARK_RE = re.compile(r"^\[\s*(\d+(?:\s*[,，、]\s*\d+)*)\s*\]$")


def units(items):
    """Group items so two consecutive -half images stay together."""
    out, i = [], 0
    while i < len(items):
        if items[i]["layout"] == "half" and i + 1 < len(items) and items[i + 1]["layout"] == "half":
            out.append(items[i:i + 2])
            i += 2
        else:
            out.append([items[i]])
            i += 1
    return out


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


def sections_of(doc):
    """Split documentation into sections at each ### heading (markers and ## lines dropped)."""
    secs = [[]]
    for l in doc.splitlines():
        t = l.strip()
        if MARK_RE.match(t) or t.startswith("## "):
            continue
        if t.startswith("### ") and any(x.strip() for x in secs[-1]):
            secs.append([])
        secs[-1].append(l)
    return ["\n".join(x).strip() for x in secs if any(y.strip() for y in x)]


def story(doc, items, up, placement=None, order=None):
    """Interleave Documentation text with media.

    If the admin saved a placement for this project, each image goes after the text
    section it was put under (matched by heading, else by position). Otherwise, if the
    text has marker lines like [03] or [03, 04], media goes exactly there and
    anything unreferenced goes after the text. Otherwise media is spread evenly
    after each ### section."""
    doc = re.sub(r"\\([\[\]*_#>()])", r"\1", doc or "")  # Notion escapes [ ] in exported text
    lines = doc.splitlines()
    parts = []
    if placement is not None:
        secs = sections_of(doc)
        if order and len(order) == len(secs):
            secs = [secs[i] for i in order]
        heads = [x.splitlines()[0].strip()[4:].strip() if x.startswith("### ") else None for x in secs]
        by_num = {it["num"]: it for it in items}
        used, slots = set(), {}
        for e in placement:
            k = heads.index(e["heading"]) + 1 if e.get("heading") in heads else min(e.get("after", 0), len(secs))
            sel = [by_num[n] for n in e.get("nums", []) if n in by_num]
            apply_look(sel, e)
            used.update(it["num"] for it in sel)
            slots.setdefault(k, []).extend(sel)
        rest = [it for it in items if it["num"] not in used]
        if rest:
            slots.setdefault(len(secs), []).extend(rest)
        if slots.get(0):
            parts.append(media_html(slots[0], up))
        for i, sec in enumerate(secs, 1):
            parts.append('<div class="doc">%s</div>' % md(sec))
            if slots.get(i):
                parts.append(media_html(slots[i], up))
        return "\n".join(parts)
    if any(MARK_RE.match(l.strip()) for l in lines):
        by_num = {it["num"]: it for it in items}
        used, buf = set(), []

        def flush_text():
            body = md("\n".join(buf))
            if body.strip():
                parts.append('<div class="doc">%s</div>' % body)
            buf.clear()

        for l in lines:
            m = MARK_RE.match(l.strip())
            if not m:
                buf.append(l)
                continue
            flush_text()
            sel = [by_num[int(n)] for n in re.split(r"\s*[,，、]\s*", m.group(1)) if int(n) in by_num]
            used.update(it["num"] for it in sel)
            if sel:
                parts.append(media_html(sel, up))
        flush_text()
        rest = [it for it in items if it["num"] not in used]
        if rest:
            parts.append(media_html(rest, up))
        return "\n".join(parts)

    sections = [[]]
    for l in lines:
        if l.strip().startswith("### ") and any(x.strip() for x in sections[-1]):
            sections.append([])
        sections[-1].append(l)
    sections = [md("\n".join(sec)) for sec in sections]
    sections = [sec for sec in sections if sec.strip()]
    groups = units(items)
    if not sections:
        return media_html(items, up)
    base, extra = divmod(len(groups), len(sections))
    k = 0
    for i, sec in enumerate(sections):
        parts.append('<div class="doc">%s</div>' % sec)
        take = base + (1 if i < extra else 0)
        for g in groups[k:k + take]:
            parts.append(media_html(g, up))
        k += take
    return "\n".join(parts)


CUR_LANG = "en"  # set by write_pages so image captions follow the page language


def one(it, up):
    cap = it.get("caption") or {}
    text = (cap.get("zh") or cap.get("en")) if CUR_LANG == "zh" else cap.get("en")
    html = one_media(it, up)
    return f'<figure>{html}<figcaption>{E(text)}</figcaption></figure>' if text else html


def one_media(it, up):
    pos = f' style="--pos:{it["pos"]}"' if it.get("pos") else ""
    if it["kind"] == "image":
        return f'<img src="{up}{it["src"]}" alt="" loading="lazy"{pos}>'
    if it["kind"] == "video":
        return f'<video src="{up}{it["src"]}"{pos} autoplay muted loop playsinline preload="metadata"></video>'
    return yt(it["id"])


def yt(i):
    return (f'<div class="yt"><iframe src="https://www.youtube-nocookie.com/embed/{i}?rel=0&modestbranding=1" '
            f'title="Video" loading="lazy" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe></div>')


def link_row(p, lang, up=""):
    """Notion "Link": a small card (thumbnail, name, store) to the live product, opened in a new tab.
    Thumbnail: 網站/00-link.* if there is one (set in the admin), else the project's cover."""
    links = [(T(p, "title", lang), p.get("link") or "")]
    for line in (p.get("more_links") or "").splitlines():  # Notion "More links": Label | https://...
        label, _, u = line.partition("|")
        links.append((label.strip(), u.strip()))
    img = p.get("link_thumb") or p.get("cover")
    pic = '<img src="%s%s" alt="">' % (up, img) if img else ""
    cards = []
    for title, url in links:
        if not re.match(r"^https?://", url):
            continue
        host = re.sub(r"^www\.", "", url.split("/")[2])
        name = ("Google Play" if "play.google.com" in host else "App Store" if "apps.apple.com" in host else host)
        where = ("在 %s 查看 ↗" if lang == "zh" else "View on %s ↗") % name
        cards.append('<a class="linkcard" href="%s" target="_blank" rel="noopener">%s<span><b>%s</b><span>%s</span></span></a>'
                     % (E(url), pic, E(title or name), E(where)))
    if not cards:
        return ""
    note = T(p, "link_note", lang)
    return '<div class="links">%s%s</div>' % ("".join(cards), '<p class="muted">%s</p>' % E(note) if note else "")


def label(p, up, lang="en"):
    fields = [FIELD_ZH.get(f, f) for f in p.get("field") or []] if lang == "zh" else (p.get("field") or [])
    meta = (" · " if lang != "zh" else " · ").join(x for x in [str(p["year"]) if p.get("year") else "", ("、" if lang == "zh" else ", ").join(fields)] if x)
    one_, role, ctx = T(p, "oneliner", lang), T(p, "role", lang), T(p, "context", lang)
    outcome = T(p, "outcome", lang)
    rows = [f'<p class="oneliner">{E(one_)}</p>' if one_ else "",
            f'<p class="outcome">{E(outcome)}</p>' if outcome else "",
            f'<p>{E(role)}</p>' if role else "",
            f'<p class="muted">{E(meta)}</p>' if meta else "",
            f'<p class="muted">{E(ctx)}</p>' if ctx else "",
            link_row(p, lang, up),
            '<p><a href="#documentation">%s</a></p>' % UI[lang]["doc"] if has_text(doc_for(p, lang)) else "",
            '<p><a href="%swork/%s/play/">%s</a></p>' % (up, p["slug"], "線上玩玩看 →" if lang == "zh" else "Play it online →")
            if (ROOT / "work" / p["slug"] / "play" / "index.html").exists() else ""]
    return '<div class="label">' + "".join(rows) + "</div>"


INTERACTIONS = ["Physical", "Spatial", "Screen", "Service", "Experiment", "Hackathon"]
INTERACTION_ZH = {"Physical": "實體", "Spatial": "空間", "Screen": "螢幕", "Service": "服務", "Experiment": "實驗", "Hackathon": "黑客松"}
FILTER_JS = """<script>
document.querySelectorAll('.filters button').forEach(function (b) {
  b.addEventListener('click', function () {
    var f = b.dataset.f;
    document.querySelectorAll('.filters button').forEach(function (x) { x.setAttribute('aria-pressed', x === b); });
    var grid = document.querySelector('.grid');
    var swap = function () {
      document.querySelectorAll('.grid .card').forEach(function (c) { c.hidden = !!f && c.dataset.type !== f; });
      grid.classList.remove('is-switching');
    };
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { swap(); return; }
    grid.classList.add('is-switching');
    setTimeout(swap, 150);
  });
});
</script>"""
def skill_media(key, m):
    """Home skill tile picked in the admin: an image, or a video/GIF trimmed to [start, end]. Returns (poster, video)."""
    src = WORKS / "_首頁" / m["ref"]
    out = ROOT / "media" / "home"
    pic, vid = out / f"{key}.webp", out / f"{key}.mp4"
    if not src.exists():
        return None, None
    ext = src.suffix.lower()[1:]
    if ext in IMG_EXT:
        vid.unlink(missing_ok=True)
        img_out(src, pic, 1000)
        return "media/home/%s.webp%s" % (key, ver(pic)), None
    start, end = float(m.get("start") or 0), m.get("end")
    sig_f = out / f".{key}.sig"
    sig = f"{src.name}|{src.stat().st_size}|{int(src.stat().st_mtime)}|{start}|{end}"
    if not (vid.exists() and pic.exists() and sig_f.exists() and sig_f.read_text() == sig):
        out.mkdir(parents=True, exist_ok=True)
        tmp = Path("/tmp") / f"skill_{os.getpid()}.mp4"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}"]
        if end is not None and float(end) > start:
            cmd += ["-t", f"{float(end) - start:.2f}"]
        subprocess.run(cmd + ["-i", str(src), "-an", "-vf", "scale='min(1000,iw)':-2,format=yuv420p", "-c:v", "libx264",
                              "-preset", "veryfast", "-crf", "26", "-movflags", "+faststart", str(tmp)], check=True)
        shutil.copyfile(tmp, vid)
        frame = Path("/tmp") / f"skill_{os.getpid()}.png"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-frames:v", "1", str(frame)], check=True)
        pic.unlink(missing_ok=True)
        img_out(frame, pic, 1000)
        sig_f.write_text(sig)
    return "media/home/%s.webp%s" % (key, ver(pic)), "media/home/%s.mp4%s" % (key, ver(vid))


def skills_html(projects, lang):
    """( What I do ): one tile per skill. Text from Notion; picture/video chosen in the admin, else the linked project's cover."""
    skills = CONTENT.get("skills") or []
    if not skills:
        return ""
    by = {p["slug"]: p for p in projects}
    chosen = (LAYOUT.get("_home") or {}).get("skills") or {} if isinstance(LAYOUT.get("_home"), dict) else {}
    r = "../" if lang == "zh" else ""
    tiles = []
    for s in skills:
        p = by.get(s.get("slug"))
        pic = vid = None
        if chosen.get(s["key"]):
            pic, vid = skill_media(s["key"], chosen[s["key"]])
        else:  # back to the default: drop this tile's old files
            for f in (ROOT / "media" / "home").glob(f"{s['key']}.*"):
                f.unlink()
        if not pic and p:
            pic, vid = p.get("cover_l") or p.get("cover"), p.get("hover")
        media = ('<img src="%s%s" alt="" loading="lazy">' % (r, pic) if pic else "") + \
                ('<video src="%s%s" muted loop playsinline preload="none"></video>' % (r, vid) if vid else "")
        to = '<span class="to">→ %s</span>' % E(T(p, "title", lang)) if p else ""
        body = '<span class="pic">%s</span><span class="cap"><h3>%s</h3><p>%s</p>%s</span>' % (
            media, E(T(s, "title", lang)), E(T(s, "line", lang)), to)
        tiles.append('<a class="sk" href="work/%s/">%s</a>' % (p["slug"], body) if p else '<div class="sk">%s</div>' % body)
    return ('<section class="skills"><p class="group">( %s )</p><div class="sk-grid">%s</div></section>'
            % ("我會做的事" if lang == "zh" else "What I do", "".join(tiles)))


# home collage filter: Digital Design (= Screen), Tangible Design (= Physical + Spatial), Service & Research, Experiment
MEDIA_GROUPS = ["Digital", "Tangible", "Service", "Experiment"]
MEDIA_EN = {"Digital": "Digital Design", "Tangible": "Tangible Design", "Service": "Service & Research", "Experiment": "Experiment"}
MEDIA_ZH = {"Digital": "數位設計", "Tangible": "實體與空間設計", "Service": "服務與研究", "Experiment": "實驗"}
MEDIUM_OVERRIDE = {}  # slug -> group, when a project should sit in another group than its Interaction
COLLAGE_SKIP = {"Hackathon"}  # Interaction types left out of the home collage


def medium_of(p):
    if p["slug"] in MEDIUM_OVERRIDE:
        return MEDIUM_OVERRIDE[p["slug"]]
    k = kind_of(p)
    return {"Screen": "Digital", "Physical": "Tangible", "Spatial": "Tangible"}.get(k, k)  # Service, Experiment, Hackathon keep their name


COLLAGE_JS = """<script>
(function () {
  var sec = document.querySelector('.collage'); if (!sec) return;
  var tiles = sec.querySelectorAll('.tile');
  sec.querySelectorAll('.cfilter button').forEach(function (b) {
    b.addEventListener('click', function () {
      sec.querySelectorAll('.cfilter button').forEach(function (x) { x.setAttribute('aria-pressed', x === b); });
      var g = b.dataset.g;
      tiles.forEach(function (t) { t.hidden = !!g && t.dataset.g !== g; });
    });
  });
  // "View project" tag that follows the pointer over a card (mouse and trackpad only)
  var tag = sec.querySelector('.cursor-tag');
  if (tag && matchMedia('(hover: hover) and (pointer: fine)').matches) {
    tiles.forEach(function (t) {
      t.addEventListener('mouseenter', function () { tag.classList.add('on'); });
      t.addEventListener('mouseleave', function () { tag.classList.remove('on'); });
      t.addEventListener('mousemove', function (e) { tag.style.transform = 'translate(' + (e.clientX + 14) + 'px,' + (e.clientY + 14) + 'px)'; });
    });
  }
})();
</script>"""


MON_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def roadmap_html(projects, lang):
    """( Roadmap ): projects as bars by Notion Date (start to end) in interaction lanes, plus this site's releases from git."""
    import datetime
    today = datetime.date.today()
    def d(s):
        try:
            return datetime.date.fromisoformat(str(s)[:10])
        except Exception:
            return None
    bars = []
    for p in projects:
        s, e = d(p.get("date")), d(p.get("date_end"))
        if not s:
            continue
        wip = p.get("status") in ("To Do", "In Progress")
        e = e or (today if wip else s + datetime.timedelta(days=30))
        bars.append((p, s, e, wip or e > today))
    commits = {}
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "log", "--date=short", "--format=%ad\t%s"], capture_output=True, text=True).stdout
        for line in out.splitlines():
            day, _, msg = line.partition("\t")
            if d(day) and not msg.startswith("Update site from admin"):  # one dot per month of releases
                commits.setdefault(day[:7] + "-01", []).append((day, msg))
    except Exception:
        pass
    if not bars and not commits:
        return ""
    y0 = min([2025] + [s.year for _, s, _, _ in bars])
    y1 = max([today.year] + [e.year for _, _, e, _ in bars] + [d(k).year for k in commits])
    def m(x):  # months since Jan of the first year
        return (x.year - y0) * 12 + x.month - 1 + (x.day - 1) / 31
    n = (y1 - y0 + 1) * 12
    def span(s, e):
        if lang == "zh":
            a = f"{s.year} 年 {s.month} 月"
            return a + (" – " + (f"{e.month} 月" if e.year == s.year else f"{e.year} 年 {e.month} 月") if (e.year, e.month) != (s.year, s.month) else "")
        a = f"{MON_EN[s.month - 1]} {s.year}"
        return a + (f" – {MON_EN[e.month - 1]} {e.year}" if (e.year, e.month) != (s.year, s.month) else "")
    r = "../" if lang == "zh" else ""
    lanes = []
    for k in INTERACTIONS:
        rows, items = [], []
        for p, s, e, wip in sorted((b for b in bars if kind_of(b[0]) == k), key=lambda b: b[1]):
            row = next((i for i, last in enumerate(rows) if last < s), None)
            if row is None:
                rows.append(e); row = len(rows) - 1
            else:
                rows[row] = e
            note = " · ".join(x for x in [T(p, "oneliner", lang)] if x)
            items.append('<a class="rm-bar%s" href="%swork/%s/" data-s="%.3f" data-e="%.3f" data-row="%d" data-t="%s" data-d="%s" data-o="%s">%s</a>' % (
                " wip" if wip else "", r, p["slug"], m(s), m(e) + 1 / 31, row, E(T(p, "title", lang)),
                E(span(s, e) + (" · " + ("進行中" if lang == "zh" else "in progress") if wip else "")), E(note), E(T(p, "title", lang))))
        if items:
            lanes.append('<div class="rm-lane"><span class="rm-lab">%s</span><div class="rm-track" style="--rows:%d">%s</div></div>'
                         % (E(kind_name(k, lang)), len(rows), "".join(items)))
    if commits:
        dots = []
        for month, ms in sorted(commits.items()):
            x = d(month)
            days = sorted({dd for dd, _ in ms})
            mid = d(days[len(days) // 2])
            label = (f"{x.year} 年 {x.month} 月 · {len(ms)} 次更新") if lang == "zh" else (f"{MON_EN[x.month - 1]} {x.year} · {len(ms)} release{'s' if len(ms) > 1 else ''}")
            latest = [msg for _, msg in ms[:3]]  # git log is newest first
            dots.append('<span class="rm-dot" tabindex="0" data-s="%.3f" data-t="%s" data-d="%s" data-o="%s"></span>' % (
                m(mid), E("makersophie.github.io"), E(label), E(("最新：" if lang == "zh" else "Latest: ") + " / ".join(latest))))
        lanes.append('<div class="rm-lane site"><span class="rm-lab">%s</span><div class="rm-track" style="--rows:1">%s</div></div>'
                     % ("這個網站" if lang == "zh" else "This site", "".join(dots)))
    years = list(range(y0, y1 + 1))
    ctl = "".join('<button type="button" data-y="%s"%s>%s</button>' % (y, ' class="on"' if y == "all" else "", f"{y0}–{y1}" if y == "all" else y)
                  for y in ["all"] + years)
    return ('<section class="roadmap"><p class="group">( %s )</p><div class="rm-ctl">%s</div>'
            '<div class="rm-scroll"><div class="rm" data-y0="%d" data-n="%d" data-today="%.3f" data-lang="%s">'
            '<div class="rm-lane rm-head"><span class="rm-lab"></span><div class="rm-track rm-months"></div></div>%s</div></div>'
            '<div class="rm-tip" hidden></div></section>' % ("路線圖" if lang == "zh" else "Roadmap", ctl, y0, n, m(today), lang, "".join(lanes))) + ROADMAP_JS


ROADMAP_JS = """<script>
(function () {
  var rm = document.querySelector('.rm'); if (!rm) return;
  var y0 = +rm.dataset.y0, n = +rm.dataset.n, today = +rm.dataset.today, zh = rm.dataset.lang === 'zh';
  var MON = zh ? ['1月','2月','3月','4月','5月','6月','7月','8月','9月','10月','11月','12月'] : ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  var tip = document.querySelector('.rm-tip'), months = rm.querySelector('.rm-months');
  function layout(a, b) {
    var w = b - a, pct = function (x) { return (x - a) / w * 100; };
    months.innerHTML = '';
    for (var i = Math.ceil(a); i < b; i++) {
      var s = document.createElement('span'), mo = ((i % 12) + 12) % 12;
      s.style.left = pct(i) + '%'; s.textContent = w > 12 ? (mo === 0 ? MON[mo] + ' ' + (y0 + Math.floor(i / 12)) : (mo % 3 ? '' : MON[mo])) : MON[mo];
      if (mo === 0) s.className = 'yr'; months.appendChild(s);
    }
    rm.querySelectorAll('.rm-bar').forEach(function (el) {
      var s = Math.max(+el.dataset.s, a), e = Math.min(+el.dataset.e, b);
      el.hidden = e <= a || s >= b;
      el.style.left = pct(s) + '%'; el.style.width = Math.max(pct(e) - pct(s), 1.2) + '%'; el.style.top = (+el.dataset.row * 30) + 'px';
    });
    rm.querySelectorAll('.rm-dot').forEach(function (el) { var x = +el.dataset.s; el.hidden = x < a || x > b; el.style.left = pct(x) + '%'; });
    rm.querySelectorAll('.rm-track').forEach(function (t) {
      var l = t.querySelector('.rm-now') || t.appendChild(Object.assign(document.createElement('i'), { className: 'rm-now' }));
      l.hidden = today < a || today > b; l.style.left = pct(today) + '%';
    });
  }
  document.querySelectorAll('.rm-ctl button').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.rm-ctl button').forEach(function (x) { x.classList.toggle('on', x === btn); });
      var y = btn.dataset.y; if (y === 'all') layout(0, n); else { var k = (+y - y0) * 12; layout(k, k + 12); }
      tip.hidden = true;
    });
  });
  function show(el, ev) {
    tip.innerHTML = '<b></b><span></span><p></p>';
    tip.children[0].textContent = el.dataset.t; tip.children[1].textContent = el.dataset.d; tip.children[2].textContent = el.dataset.o || '';
    tip.hidden = false;
    var box = rm.closest('.roadmap').getBoundingClientRect(), r = el.getBoundingClientRect();
    var x = Math.min(Math.max(r.left - box.left, 0), box.width - 280);
    tip.style.left = x + 'px'; tip.style.top = (r.bottom - box.top + 8) + 'px';
  }
  rm.querySelectorAll('.rm-bar, .rm-dot').forEach(function (el) {
    el.addEventListener('mouseenter', function (ev) { show(el, ev); });
    el.addEventListener('focus', function (ev) { show(el, ev); });
    el.addEventListener('mouseleave', function () { tip.hidden = true; });
    el.addEventListener('blur', function () { tip.hidden = true; });
  });
  layout(0, n);
})();
</script>"""


HOVER_JS = """<script>
document.querySelectorAll('.sel .pic video, .sk .pic video, .tile .pic video').forEach(function (v) {
  var a = v.closest('.sel, .sk, .tile');
  a.addEventListener('mouseenter', function () { v.play().then(function () { a.classList.add('moving'); }).catch(function () {}); });
  a.addEventListener('mouseleave', function () { a.classList.remove('moving'); setTimeout(function () { if (!a.classList.contains('moving')) { v.pause(); v.currentTime = 0; } }, 250); });
  if (matchMedia('(hover: none)').matches && 'IntersectionObserver' in window) {  // phones: play while on screen
    new IntersectionObserver(function (es) { es.forEach(function (e) {
      if (e.isIntersecting) v.play().then(function () { a.classList.add('moving'); }).catch(function () {});
      else { a.classList.remove('moving'); v.pause(); }
    }); }, { threshold: 0.6 }).observe(a);
  }
});
</script>"""
CV_SECTIONS = ["Currently", "Experience", "Education", "Awards", "Community", "Exhibitions & Talks"]
CV_ZH = {"Currently": "現在", "Experience": "經歷", "Education": "學歷", "Awards": "獎項",
         "Community": "社群", "Exhibitions & Talks": "展覽與演講"}


def cv_html(lang):
    """Homepage right column: CV rows from the Notion CV database, grouped by Section."""
    rows = [r for r in CONTENT.get("cv", []) if r.get("show")]
    out = []
    for sec in CV_SECTIONS:
        items = sorted((r for r in rows if r.get("section") == sec), key=lambda r: r.get("order") or 999)
        if not items:
            continue
        lis = []
        for r in items:
            years = r.get("start") or ""
            if r.get("end") and r.get("end") != r.get("start"):
                years = (years + "–" if years else "") + r["end"]
            if lang == "zh":
                years = years.replace("Present", "至今")
            meta = ("、" if lang == "zh" else ", ").join(x for x in [T(r, "org", lang), T(r, "location", lang)] if x)
            lis.append('<li>%s<span class="muted">%s</span>%s</li>' % (
                E(T(r, "role", lang)),
                E(meta + (" · " + years if years else "")),
                '<span class="muted">%s</span>' % E(T(r, "note", lang)) if r.get("note") else ""))
        out.append('<p class="group">( %s )</p><ul class="feed cv">%s</ul>' % (E(CV_ZH[sec] if lang == "zh" else sec), "".join(lis)))
    return "".join(out)


def write_pages(projects, lang):
    global CUR_LANG
    CUR_LANG = lang
    u = UI[lang]
    out = ROOT / "zh" if lang == "zh" else ROOT

    # project pages
    for n, p in enumerate(projects):
        path = "work/%s/" % p["slug"]
        up = "../" * (path.count("/") + (1 if lang == "zh" else 0))
        nxt = projects[(n + 1) % len(projects)]
        title, subtitle = T(p, "title", lang), T(p, "subtitle", lang)
        sub = '<br><span class="sub">%s</span>' % E(subtitle) if subtitle else ""
        center = ['<h1>%s%s</h1>' % (E(title), sub),
                  '<div class="label-mobile">%s</div>' % label(p, up, lang)]
        rest = p["items"]
        if p["trailer"]:
            center.append('<div class="m full hero">%s</div>' % yt(p["trailer"]))
        elif rest:
            first = units(rest)[0]
            lay0 = LAYOUT.get(p["slug"])
            if isinstance(lay0, dict) and lay0.get("hero"):
                apply_look(first, lay0["hero"])
            center.append(media_html(first, up).replace('class="m ', 'class="m hero ', 1))
            rest = rest[len(first):]
        lay = LAYOUT.get(p["slug"])
        if isinstance(lay, list):  # older format: image placements only
            lay = {"images": lay}
        order = None
        if lay and lay.get("sections"):
            en_heads = [x.splitlines()[0].strip()[4:].strip() if x.startswith("### ") else None for x in sections_of(re.sub(r"\\([\[\]*_#>()])", r"\1", doc_for(p, "en")))]
            order = section_order(lay["sections"], en_heads)
        center.append('<section id="documentation" class="story">%s</section>' % story(doc_for(p, lang), rest, up, lay.get("images") if lay else None, order))
        center.append('<a class="next" href="../%s/">%s%s%s →</a>' % (nxt["slug"], u["next"], "：" if lang == "zh" else ": ", E(T(nxt, "title", lang))))
        d = out / "work" / p["slug"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page(f'{title} — Sophie Lee', "project", "\n".join(center), label(p, up, lang), path, lang, p["slug"], projects), encoding="utf-8")

    # home
    center = f'<p class="intro">{E(T(CONTENT["site"], "intro", lang))}</p>'
    mice = ""  # the Kitchen Mice scene now sits under the selected projects
    if any(p["slug"] == "mouse" for p in projects) and (ROOT / "work" / "mouse" / "play" / "index.html").exists():
        r = "../" if lang == "zh" else ""
        v = int((ROOT / "work" / "mouse" / "play" / "index.html").stat().st_mtime)
        mice = (f'<figure class="mice"><iframe src="{r}work/mouse/play/?embed{"&amp;lang=zh" if lang == "zh" else ""}&amp;v={v}" '
                   f'title="The Kitchen Mice" loading="lazy"></iframe></figure>'
                   '<script>addEventListener("message",function(e){var h=e.data&&e.data.kitchenMiceHeight;'
                   'if(h)document.querySelector(".mice iframe").style.height=h+"px";});</script>')
    # selected projects: chosen and ordered in the admin's home view (layout.json "_home");
    # until that exists, Tier = Feature in Notion, in Notion's Order
    home = LAYOUT.get("_home") if isinstance(LAYOUT.get("_home"), dict) else {}
    if isinstance(home.get("selected"), list):
        by_slug = {p["slug"]: p for p in projects}
        sel = [by_slug[s] for s in home["selected"] if s in by_slug]
    else:
        sel = sorted((p for p in projects if p.get("tier") == "Feature"), key=lambda p: p.get("order") or 999)
    # project cards under the mice: picture left; right: partner, headline (user + problem + benefit), role at the bottom.
    # Selected projects first (in the admin's order), then every other live project with a cover. The whole card is the link.
    seen = {p["slug"] for p in sel}
    HOME_ONLY_SELECTED = True  # home shows only the admin's Selected list; the rest stay in the index and View all
    works = sel if HOME_ONLY_SELECTED else sel + sorted((p for p in projects if p["slug"] not in seen), key=lambda p: p.get("order") or 999)
    tiles = []
    for p in works:
        img = p.get("cover_l") or p.get("cover")
        if not img or kind_of(p) in COLLAGE_SKIP:
            continue
        r = "../" if lang == "zh" else ""
        pic = '<img src="%s%s" alt="" loading="lazy">' % (r, img)
        if p.get("hover"):
            pic += '<video src="%s%s" muted loop playsinline preload="none"></video>' % (r, p["hover"])
        g = medium_of(p)
        title = T(p, "card_title", lang) or T(p, "title", lang)
        line = T(p, "headline", lang) or T(p, "oneliner", lang)
        tiles.append('<a class="tile" data-g="%s" href="work/%s/"><span class="pic">%s</span>'
                     '<span class="ov">%s<span class="ct">%s</span>%s</span></a>' % (
            g, p["slug"], pic, '<span class="cw">%s</span>' % E(T(p, "with", lang)) if T(p, "with", lang) else "",
            E(title), '<span class="cl">%s</span>' % E(line) if line else ""))
    present = [g for g in MEDIA_GROUPS if any('data-g="%s"' % g in t for t in tiles)]
    SHOW_FILTERS = False  # the Digital / Tangible / Service filter above the cards; True brings it back
    btns = '<button type="button" data-g="" aria-pressed="true">%s</button>' % ("全部" if lang == "zh" else "All") + "".join(
        '<button type="button" data-g="%s" aria-pressed="false">%s</button>' % (g, E(MEDIA_ZH[g] if lang == "zh" else MEDIA_EN.get(g, g))) for g in present)
    tag = '<div class="cursor-tag" aria-hidden="true"><i></i>%s</div>' % ("查看作品" if lang == "zh" else "View project")
    # ( More ): a short text list under the cards, chosen in layout.json _home.more
    by_slug_all = {p["slug"]: p for p in projects}
    more = [by_slug_all[s] for s in (home.get("more") or []) if s in by_slug_all]
    more_html = ('<div class="more"><p class="group">( %s )</p>%s</div>' % ("更多" if lang == "zh" else "More", "".join(
        '<a href="work/%s/"><span>%s</span><span class="m">%s</span></a>' % (
            p["slug"], E(T(p, "card_title", lang) or T(p, "title", lang)),
            E(" · ".join(x for x in [T(p, "with", lang), str(p["year"]) if p.get("year") else ""] if x))) for p in more))) if more else ""
    center += ('<section class="collage cards" aria-label="%s"><p class="group">( %s )</p>%s<div class="list">%s</div>%s<a class="next" href="all/">%s</a>%s</section>'
               % ("作品" if lang == "zh" else "Works", "精選作品" if lang == "zh" else "Selected Projects", '<div class="filters cfilter">%s</div>' % btns if SHOW_FILTERS else "", "".join(tiles), more_html, u["seeall"], tag) + HOVER_JS + COLLAGE_JS) if tiles else ""
    center += mice
    SHOW_ROADMAP = False  # hidden for now; set True to bring ( Roadmap ) back on the home page
    if SHOW_ROADMAP:
        center += roadmap_html(projects, lang)
    feed = [f for f in CONTENT["projects"] if f.get("type") in FEED_TYPES]
    feed.sort(key=lambda f: f.get("date") or "", reverse=True)
    lis = []
    for f in feed:
        parts = [E(T(f, "title", lang).strip())]
        for key in ("context", "date", "type"):
            v = T(f, key, lang)
            if key == "type" and lang == "zh":
                v = TYPE_ZH.get(v, v)
            if v:
                parts.append('<span class="muted">%s</span>' % E(v))
        lis.append("<li>%s</li>" % "".join(parts))
    items = "".join(lis)
    right = cv_html(lang) + (f'<p class="group">( {u["recently"]} )</p><ul class="feed">{items}</ul>' if feed else "")
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(page("Sophie Lee", "home", center, right, "", lang, None, projects), encoding="utf-8")

    # view all
    up = "../" * (2 if lang == "zh" else 1)
    cards = []
    for p in projects:
        img = '<img src="%s%s" alt="" loading="lazy">' % (up, p["cover"]) if p.get("cover") else '<span class="ph"></span>'
        kind = p.get("interaction") or ""
        tag = ""  # type tag on the photo removed; the filter buttons above the grid do the job
        meta = kind_name(kind_of(p), lang) + (", %s" % p["year"] if p.get("year") else "")
        cards.append('<a class="card" data-type="%s" href="../work/%s/"><span class="thumb">%s%s</span><span>%s</span><span class="muted">%s</span></a>'
                     % (E(kind), p["slug"], img, tag, E(T(p, "title", lang)), E(meta)))
    cards = "".join(cards)
    present = [k for k in INTERACTIONS if any(p.get("interaction") == k for p in projects)]
    btns = ['<button type="button" data-f="" aria-pressed="true">%s</button>' % ("全部" if lang == "zh" else "All")]
    btns += ['<button type="button" data-f="%s" aria-pressed="false">%s</button>' % (k, E(INTERACTION_ZH[k] if lang == "zh" else k)) for k in present]
    cards = ('<div class="filters">%s</div>' % "".join(btns)) + cards + FILTER_JS
    (out / "all").mkdir(exist_ok=True)
    (out / "all" / "index.html").write_text(page(f'{u["allworks"]} — Sophie Lee', "all", cards.replace('</div><a class="card"', '</div><div class="grid"><a class="card"', 1).replace(FILTER_JS, '</div>' + FILTER_JS), "", "all/", lang, None, projects), encoding="utf-8")

    # about
    a = CONTENT["about"]
    center = f'<div class="bio">{md(T(a, "bio", lang))}</div>'
    right = f'<div class="label">{md(T(a, "side", lang))}<p><a href="mailto:{E(CONTENT["site"]["email"])}">{E(CONTENT["site"]["email"])}</a></p></div>'
    (out / "about").mkdir(exist_ok=True)
    (out / "about" / "index.html").write_text(page(f'{u["about"]} — Sophie Lee', "about", center, right, "about/", lang, None, projects), encoding="utf-8")

    # tailored versions per company type: private links, not linked from the site
    by_slug = {p["slug"]: p for p in projects}
    for a in CONTENT.get("audiences", []):
        if a.get("status") != "Active" or not a.get("slug"):
            continue
        path = "for/%s/" % a["slug"]
        up = "../" * (path.count("/") + (1 if lang == "zh" else 0))
        intro = T(a, "intro", lang) or T(CONTENT["site"], "intro", lang)
        feats = []
        for s in a.get("features", []):
            p = by_slug.get(s)
            if not p:
                continue
            img = '<img src="%s%s" alt="" loading="lazy">' % (up, p["cover"]) if p.get("cover") else ""
            line = T(p, "oneliner", lang)
            feats.append('<a class="feature" href="../../work/%s/">%s<span class="t">%s</span>%s</a>'
                         % (s, img, E(T(p, "title", lang)), '<span class="muted">%s</span>' % E(line) if line else ""))
        center = (f'<p class="intro">{E(intro)}</p><div class="features">{"".join(feats)}</div>'
                  f'<a class="next" href="../../all/">{u["seeall"]}</a>')
        d = out / "for" / a["slug"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page("Sophie Lee", "home", center, "", path, lang, None, projects), encoding="utf-8")


def build():
    global CSS_VER
    CSS_VER = ver(ROOT / "assets" / "style.css")
    # every project with a Room is listed and has a page; unfinished ones get a (wip) tag
    # Notion "Site" decides what is on the website: Live = shown, Hidden (or empty) = taken down
    # the admin's 上架／下架 switch (layout.json _home.site) wins over Notion when set
    over = (LAYOUT.get("_home") or {}).get("site") or {} if isinstance(LAYOUT.get("_home"), dict) else {}
    projects = [p for p in CONTENT["projects"] if p.get("slug") and over.get(p["slug"], p.get("site")) == "Live"]
    live = {p["slug"] for p in projects}
    for p in CONTENT["projects"]:
        if p.get("slug") and p["slug"] not in live:
            for base in (ROOT, ROOT / "zh"):
                page_file = base / "work" / p["slug"] / "index.html"
                if page_file.exists():
                    page_file.unlink()
                    print("  taken down:", p["slug"], "(" + base.name + ")")
    for p in projects:
        if p.get("status") == "To Do" and not p.get("tag"):
            p["tag"] = "WIP"
    order = INTERACTIONS + ["Other"]
    projects.sort(key=lambda p: (order.index(kind_of(p)), p.get("order") or 999))
    for p in projects:
        p["cover"], p["trailer"], p["items"] = collect_media(p)

    for lang in LANGS:
        write_pages(projects, lang)

    # Kitchen Mice lines, edited in Notion ("Kitchen Mice lines"), read by /work/mouse/play/
    if CONTENT.get("mice_lines"):
        out = ROOT / "media" / "mouse" / "play" / "lines.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(CONTENT["mice_lines"], ensure_ascii=False, indent=1), encoding="utf-8")

    # style guide: rendered straight from the tokens in style.css so it can never drift
    css = (ROOT / "assets" / "style.css").read_text(encoding="utf-8")
    tok = dict(re.findall(r"--([\w-]+):\s*([^;]+);", css.split("}")[0]))
    rows = ['<section><h2>Typography</h2>']
    for k, use in (("fs-l", "Titles, subtitles, intro, next"), ("fs-m", "Body, index, wall label, documentation"), ("fs-s", "Tags, meta, captions")):
        rows.append('<div class="row"><span class="muted">%s · %s</span><span style="font-size:var(--%s)">%s</span></div>' % (k, E(tok.get(k, "")), k, use))
    for k, use, w in (("fs-h1", "H1 · project page title", 400), ("fs-h2", "H2 · section title", 400), ("fs-h3", "H3 · subtitle, intro, next", 400),
                      ("fs-h4", "H4 · documentation heading", 500), ("fs-h5", "H5 · selected project name", 500), ("fs-h6", "H6 · ( group ) labels, tags", 400), ("fs-meta", "Meta · org, place, years, fields", 400)):
        rows.append('<div class="row"><span class="muted">%s · %s</span><span style="font-size:var(--%s);font-weight:%d;line-height:1.25%s">%s</span></div>'
                    % (k, E(tok.get(k, "")), k, w, ";color:var(--muted);font-family:var(--font-sans);letter-spacing:0.02em" if k in ("fs-h6", "fs-meta") else "", use))
    rows.append('<div class="row"><span class="muted">w-medium</span><span style="font-weight:var(--w-medium)">Documentation section heading</span></div>')
    rows.append('<div class="row"><span class="muted">lh-tight · %s</span><span>Titles, lists</span></div>' % E(tok.get("lh-tight", "")))
    rows.append('<div class="row"><span class="muted">lh-body · %s</span><span>Reading text</span></div></section>' % E(tok.get("lh-body", "")))
    rows.append('<section><h2>Color</h2>')
    for k in ("ink", "muted", "line", "bg"):
        rows.append('<div class="row"><span class="muted">%s · %s</span><span><span class="sw" style="background:var(--%s)"></span></span></div>' % (k, E(tok.get(k, "")), k))
    rows.append('</section><section><h2>Spacing</h2>')
    for k in ("s1", "s2", "s3", "s4", "s5", "s6"):
        rows.append('<div class="row"><span class="muted">%s · %s</span><div class="bar" style="width:var(--%s)"></div></div>' % (k, E(tok.get(k, "")), k))
    rows.append('</section><section><h2>Motion</h2>')
    for k, use in (("dur-s", "Hover, filter switching"), ("dur-m", "Page to page cross-fade"), ("ease", "All motion")):
        rows.append('<div class="row"><span class="muted">%s · %s</span><span>%s</span></div>' % (k, E(tok.get(k, "")), use))
    rows.append('</section><section><h2>Grid</h2>')
    for k in ("top", "margin", "gap", "col-index", "col-label", "measure"):
        rows.append('<div class="row"><span class="muted">%s</span><span>%s</span></div>' % (k, E(tok.get(k, ""))))
    rows.append('</section>')
    (ROOT / "styleguide").mkdir(exist_ok=True)
    (ROOT / "styleguide" / "index.html").write_text(page("Style guide — Sophie Lee", "sg", "".join(rows), "", "styleguide/", "en", None, projects), encoding="utf-8")

    (ROOT / ".nojekyll").write_text("")
    print(f"built {len(projects)} projects:", ", ".join(p["slug"] for p in projects))
    for p in projects:
        print(f"  {p['slug']}: cover={'yes' if p['cover'] else 'no'} trailer={'yes' if p['trailer'] else 'no'} media={len(p['items'])}")


if __name__ == "__main__":
    build()
