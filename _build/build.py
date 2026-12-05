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
PREVIEW = "--preview" in sys.argv
ROOMS = ["Objects", "Spaces", "Hackathon", "Client / Company Works", "Experiments"]
FEED_TYPES = {"Workshop", "Volunteer", "Fellowship", "Hackathon"}
IMG_EXT = {"jpg", "jpeg", "png", "webp", "heic", "tif", "tiff"}
VID_EXT = {"mp4", "mov", "m4v", "webm"}
NAME_RE = re.compile(r"^(\d+)(?:-([a-z]+))?\.([A-Za-z0-9]+)$")
E = html.escape
CSS_VER = ""


# ---------- media ----------
def fresh(src, dst):
    return dst.exists() and dst.stat().st_size > 0 and dst.stat().st_mtime >= src.stat().st_mtime


def img_out(src, dst, width):
    if fresh(src, dst):
        return
    im = ImageOps.exif_transpose(Image.open(src))
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, "WEBP", quality=80, method=5)


def vid_out(src, dst, width=1600):
    if fresh(src, dst):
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
    cover, trailer, items = None, None, []
    for f in sorted((folder / "網站").iterdir()):
        m = NAME_RE.match(f.name)
        if not m:
            continue
        num, tag, ext = m.group(1), (m.group(2) or ""), m.group(3).lower()
        if tag == "cover" and ext in IMG_EXT | {"gif"}:
            dst = out / "cover.webp"
            img_out(f, dst, 1000)
            cover = f"media/{p['slug']}/cover.webp" + ver(dst)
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
                vid_out(f, dst, 1000 if layout != "full" else 1600)
                items.append({"kind": "video", "src": f"media/{p['slug']}/{num}.mp4" + ver(dst), "layout": layout, "num": int(num)})
            except subprocess.CalledProcessError:
                # e.g. an animated WebP saved as .gif: keep it animated as WebP instead
                dst = out / f"{num}.webp"
                if not fresh(f, dst):
                    im = Image.open(f)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    im.save(dst, "WEBP", save_all=True, quality=80, loop=0)
                items.append({"kind": "image", "src": f"media/{p['slug']}/{num}.webp" + ver(dst), "layout": layout, "num": int(num)})
                print(f"  note: {f.name} is not a real GIF/video, kept as animated WebP")
        elif ext in IMG_EXT:
            dst = out / f"{num}.webp"
            img_out(f, dst, 1200 if layout != "full" else 2000)
            items.append({"kind": "image", "src": f"media/{p['slug']}/{num}.webp" + ver(dst), "layout": layout, "num": int(num)})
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
def page(title, body_class, center, right, depth, current=None, projects=()):
    up = "../" * depth
    nav_groups = []
    for room in ROOMS:
        rows = [p for p in projects if p["room"] == room]
        if not rows:
            continue
        links = []
        for p in rows:
            cur = ' aria-current="page"' if p["slug"] == current else ""
            tag = ' <span class="tag">(%s)</span>' % E(p["tag"].lower()) if p.get("tag") else ""
            links.append('<li><a href="%swork/%s/"%s>%s%s</a></li>' % (up, p["slug"], cur, E(p["title"]), tag))
        nav_groups.append('<p class="group">( %s )</p><ul>%s</ul>' % (room, "".join(links)))
    index = f'<a class="viewall" href="{up}all/">View all</a>' + "".join(nav_groups)
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title>
<meta name="description" content="{E(CONTENT['site']['intro'])}">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;1,6..72,400&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{up}assets/style.css{CSS_VER}">
</head><body class="{body_class}">
<header class="top"><a href="{up}">Index</a><a href="{up}about/">About</a><a href="mailto:{E(CONTENT['site']['email'])}">Email</a></header>
<details class="mobile-index"><summary>Works</summary>{index}</details>
<div class="frame">
<nav class="index" aria-label="Works">{index}</nav>
<main class="center">{center}</main>
<aside class="right">{right}</aside>
</div>
</body></html>
"""


def media_html(items, up):
    out, i = [], 0
    while i < len(items):
        it = items[i]
        if it["layout"] == "half" and i + 1 < len(items) and items[i + 1]["layout"] == "half":
            out.append(f'<div class="pair">{one(it, up)}{one(items[i + 1], up)}</div>')
            i += 2
            continue
        out.append(f'<div class="m {it["layout"]}">{one(it, up)}</div>')
        i += 1
    return "\n".join(out)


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


def story(doc, items, up):
    """Interleave Documentation text with media.

    If the text has marker lines like [03] or [03, 04], media goes exactly there and
    anything unreferenced goes after the text. Otherwise media is spread evenly
    after each ### section."""
    doc = re.sub(r"\\([\[\]*_#>()])", r"\1", doc or "")  # Notion escapes [ ] in exported text
    lines = doc.splitlines()
    parts = []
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


def one(it, up):
    if it["kind"] == "image":
        return f'<img src="{up}{it["src"]}" alt="" loading="lazy">'
    if it["kind"] == "video":
        return f'<video src="{up}{it["src"]}" autoplay muted loop playsinline preload="metadata"></video>'
    return yt(it["id"])


def yt(i):
    return (f'<div class="yt"><iframe src="https://www.youtube-nocookie.com/embed/{i}?rel=0&modestbranding=1" '
            f'title="Video" loading="lazy" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe></div>')


def label(p, up):
    meta = " · ".join(x for x in [str(p["year"]) if p.get("year") else "", ", ".join(p.get("field", []))] if x)
    rows = [f'<p class="oneliner">{E(p["oneliner"])}</p>' if p.get("oneliner") else "",
            f'<p>{E(p["role"])}</p>' if p.get("role") else "",
            f'<p class="muted">{E(meta)}</p>' if meta else "",
            f'<p class="muted">{E(p["context"])}</p>' if p.get("context") else "",
            '<p><a href="#documentation">Documentation ↓</a></p>' if p.get("doc") else ""]
    return '<div class="label">' + "".join(rows) + "</div>"


def build():
    global CSS_VER
    CSS_VER = ver(ROOT / "assets" / "style.css")
    # every project with a Room is listed and has a page; unfinished ones get a (wip) tag
    projects = [p for p in CONTENT["projects"] if p.get("room") and p.get("slug")]
    for p in projects:
        if p.get("status") == "To Do" and not p.get("tag"):
            p["tag"] = "WIP"
    projects.sort(key=lambda p: (ROOMS.index(p["room"]) if p["room"] in ROOMS else 99, p.get("order") or 999))
    for p in projects:
        p["cover"], p["trailer"], p["items"] = collect_media(p)

    # project pages
    for n, p in enumerate(projects):
        up = "../../"
        nxt = projects[(n + 1) % len(projects)]
        sub = '<br><span class="sub">%s</span>' % E(p["subtitle"]) if p.get("subtitle") else ""
        center = ['<h1>%s%s</h1>' % (E(p["title"]), sub),
                  '<div class="label-mobile">%s</div>' % label(p, up)]
        rest = p["items"]
        if p["trailer"]:
            center.append('<div class="m full hero">%s</div>' % yt(p["trailer"]))
        elif rest:
            first = units(rest)[0]
            center.append(media_html(first, up).replace('class="m ', 'class="m hero ', 1))
            rest = rest[len(first):]
        center.append('<section id="documentation" class="story">%s</section>' % story(p.get("doc"), rest, up))
        center.append(f'<a class="next" href="{up}work/{nxt["slug"]}/">Next: {E(nxt["title"])} →</a>')
        d = ROOT / "work" / p["slug"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page(f'{p["title"]} — Sophie Lee', "project", "\n".join(center), label(p, up), 2, p["slug"], projects), encoding="utf-8")

    # home
    feat = next((p for p in projects if p.get("featured")), projects[0] if projects else None)
    center = f'<p class="intro">{E(CONTENT["site"]["intro"])}</p>'
    if feat:
        img = f'<img src="{feat["cover"]}" alt="">' if feat.get("cover") else ""
        center += (f'<a class="featured" href="work/{feat["slug"]}/">{img}'
                   f'<span class="cap">{E(feat["title"])}<br><span class="muted">{E(feat.get("subtitle", ""))}</span></span></a>')
    feed = [f for f in CONTENT["projects"] if f.get("type") in FEED_TYPES]
    feed.sort(key=lambda f: f.get("date") or "", reverse=True)
    lis = []
    for f in feed:
        parts = [E(f["title"].strip())]
        for key in ("context", "date", "type"):
            if f.get(key):
                parts.append('<span class="muted">%s</span>' % E(f[key]))
        lis.append("<li>%s</li>" % "".join(parts))
    items = "".join(lis)
    right = f'<p class="group">( Recently )</p><ul class="feed">{items}</ul>' if feed else ""
    (ROOT / "index.html").write_text(page("Sophie Lee", "home", center, right, 0, None, projects), encoding="utf-8")

    # view all
    cards = []
    for p in projects:
        img = '<img src="../%s" alt="" loading="lazy">' % p["cover"] if p.get("cover") else '<span class="ph"></span>'
        meta = p.get("room", "") + (", %s" % p["year"] if p.get("year") else "")
        cards.append('<a class="card" href="../work/%s/">%s<span>%s</span><span class="muted">%s</span></a>'
                     % (p["slug"], img, E(p["title"]), E(meta)))
    cards = "".join(cards)
    (ROOT / "all").mkdir(exist_ok=True)
    (ROOT / "all" / "index.html").write_text(page("All works — Sophie Lee", "all", f'<div class="grid">{cards}</div>', "", 1, None, projects), encoding="utf-8")

    # about
    a = CONTENT["about"]
    center = f'<div class="bio">{md(a["bio"])}</div>'
    right = f'<div class="label">{md(a["side"])}<p><a href="mailto:{E(CONTENT["site"]["email"])}">{E(CONTENT["site"]["email"])}</a></p></div>'
    (ROOT / "about").mkdir(exist_ok=True)
    (ROOT / "about" / "index.html").write_text(page("About — Sophie Lee", "about", center, right, 1, None, projects), encoding="utf-8")

    # style guide: rendered straight from the tokens in style.css so it can never drift
    css = (ROOT / "assets" / "style.css").read_text(encoding="utf-8")
    tok = dict(re.findall(r"--([\w-]+):\s*([^;]+);", css.split("}")[0]))
    rows = ['<section><h2>Typography</h2>']
    for k, use in (("fs-l", "Titles, subtitles, intro, next"), ("fs-m", "Body, index, wall label, documentation"), ("fs-s", "Tags, meta, captions")):
        rows.append('<div class="row"><span class="muted">%s · %s</span><span style="font-size:var(--%s)">%s</span></div>' % (k, E(tok.get(k, "")), k, use))
    rows.append('<div class="row"><span class="muted">w-medium</span><span style="font-weight:var(--w-medium)">Documentation section heading</span></div>')
    rows.append('<div class="row"><span class="muted">lh-tight · %s</span><span>Titles, lists</span></div>' % E(tok.get("lh-tight", "")))
    rows.append('<div class="row"><span class="muted">lh-body · %s</span><span>Reading text</span></div></section>' % E(tok.get("lh-body", "")))
    rows.append('<section><h2>Color</h2>')
    for k in ("ink", "muted", "line", "bg"):
        rows.append('<div class="row"><span class="muted">%s · %s</span><span><span class="sw" style="background:var(--%s)"></span></span></div>' % (k, E(tok.get(k, "")), k))
    rows.append('</section><section><h2>Spacing</h2>')
    for k in ("s1", "s2", "s3", "s4", "s5", "s6"):
        rows.append('<div class="row"><span class="muted">%s · %s</span><div class="bar" style="width:var(--%s)"></div></div>' % (k, E(tok.get(k, "")), k))
    rows.append('</section><section><h2>Grid</h2>')
    for k in ("top", "margin", "gap", "col-index", "col-label", "measure"):
        rows.append('<div class="row"><span class="muted">%s</span><span>%s</span></div>' % (k, E(tok.get(k, ""))))
    rows.append('</section>')
    (ROOT / "styleguide").mkdir(exist_ok=True)
    (ROOT / "styleguide" / "index.html").write_text(page("Style guide — Sophie Lee", "sg", "".join(rows), "", 1, None, projects), encoding="utf-8")

    (ROOT / ".nojekyll").write_text("")
    print(f"built {len(projects)} projects:", ", ".join(p["slug"] for p in projects))
    for p in projects:
        print(f"  {p['slug']}: cover={'yes' if p['cover'] else 'no'} trailer={'yes' if p['trailer'] else 'no'} media={len(p['items'])}")


if __name__ == "__main__":
    build()
