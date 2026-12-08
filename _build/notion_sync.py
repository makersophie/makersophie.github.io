#!/usr/bin/env python3
"""Pull the latest text from Notion into _build/content.json.

Syncs the Projects database (every field plus the page body as `doc`) and the home intro
(Portfolio Redesign page, "首頁介紹" section). Everything else in content.json is kept.
Needs a Notion integration token, stored outside the repo in TOKEN_F, and the
Portfolio Redesign page shared with that integration.
"""
import json, os, re, shutil, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTENT_F = ROOT / "_build" / "content.json"
TOKEN_F = Path.home() / ".config" / "makersophie-admin" / "notion_token"
PROJECTS_DB = "42d8f306507481c6bf8df7ec9a40c888"
REDESIGN_PAGE = "42d8f3065074819a9905d72c971db44a"
SPECIAL = {"Project": "title", "Date": "date"}
SKIP_BLOCKS = {"callout", "image", "video", "file", "pdf", "embed", "bookmark", "child_database", "child_page", "table_of_contents", "unsupported"}


def token():
    return TOKEN_F.read_text().strip() if TOKEN_F.exists() else ""


def save_token(t):
    t = (t or "").strip()
    if not re.fullmatch(r"(secret_|ntn_)[A-Za-z0-9]{20,}", t):
        raise ValueError("這看起來不是 Notion 的 integration token（應該是 ntn_ 或 secret_ 開頭）")
    TOKEN_F.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_F.write_text(t)
    os.chmod(TOKEN_F, 0o600)


def api(path, body=None):
    req = urllib.request.Request("https://api.notion.com/v1/" + path, method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token(), "Notion-Version": "2022-06-28",
                                          "Content-Type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(float(e.headers.get("Retry-After") or 1))
                continue
            msg = e.read().decode(errors="replace")
            if e.code in (401, 403):
                raise RuntimeError("Notion 拒絕存取：token 錯了，或 Portfolio Redesign 頁還沒分享給這個 integration。")
            if e.code == 404:
                raise RuntimeError("找不到 Notion 頁面：請把 Portfolio Redesign 頁分享（Connections）給這個 integration。")
            raise RuntimeError(f"Notion API {e.code}: {msg[:300]}")


def key_of(name):
    if name in SPECIAL:
        return SPECIAL[name]
    zh = name.endswith(" ZH")
    base = name[:-3] if zh else name
    k = re.sub(r"[^a-z0-9]+", "_", base.lower().replace("-", "")).strip("_")
    return k + ("_zh" if zh else "")


def plain(rt):
    return "".join(t.get("plain_text", "") for t in rt or [])


def md(rt):
    out = []
    for t in rt or []:
        s, a = t.get("plain_text", ""), t.get("annotations") or {}
        if not s:
            continue
        lead, core, trail = re.match(r"(\s*)(.*?)(\s*)$", s, re.S).groups()
        if core:
            if a.get("code"):
                core = f"`{core}`"
            if a.get("bold"):
                core = f"**{core}**"
            if a.get("italic"):
                core = f"*{core}*"
            if (t.get("href") or "") and not a.get("code"):
                core = f"[{core}]({t['href']})"
        out.append(lead + core + trail)
    return "".join(out)


def prop(v):
    t = v.get("type")
    x = v.get(t)
    if t in ("title", "rich_text"):
        return plain(x)
    if t in ("select", "status"):
        return (x or {}).get("name")
    if t == "multi_select":
        return [o["name"] for o in x or []]
    if t == "number":
        return int(x) if isinstance(x, float) and x.is_integer() else x
    if t == "checkbox":
        return bool(x)
    if t in ("url", "email", "phone_number"):
        return x or ""
    if t == "date":
        return x  # handled by caller
    return None


def project_fields(page):
    f = {}
    for name, v in page["properties"].items():
        k, val = key_of(name), prop(v)
        if v.get("type") == "date":
            f["date"] = (val or {}).get("start")
            f["date_end"] = (val or {}).get("end")
        elif val is not None or v.get("type") in ("select", "status", "number"):
            f[k] = val
    return f


def children(block_id):
    out, cur = [], None
    while True:
        r = api(f"blocks/{block_id}/children?page_size=100" + (f"&start_cursor={cur}" if cur else ""))
        out += r.get("results", [])
        if not r.get("has_more"):
            return out
        cur = r.get("next_cursor")


def blocks_md(blocks, depth=0):
    lines, n, in_list = [], 0, False
    for b in blocks:
        t = b["type"]
        if t in SKIP_BLOCKS:
            continue
        d, ind, is_list = b.get(t) or {}, "  " * depth, t.endswith("list_item")
        if in_list and not is_list and depth == 0:
            lines.append("")  # close a list with a blank line
        in_list = is_list
        n = n + 1 if t == "numbered_list_item" else 0
        txt = md(d.get("rich_text"))
        if t.startswith("heading_"):
            lines += ["#" * int(t[-1]) + " " + txt, ""]
        elif t == "paragraph":
            lines += [ind + txt, ""] if txt.strip() else []
        elif t == "bulleted_list_item":
            lines.append(ind + "- " + txt)
        elif t == "numbered_list_item":
            lines.append(ind + f"{n}. " + txt)
        elif t == "quote":
            lines += ["> " + txt, ""]
        elif t == "divider":
            lines += ["---", ""]
        elif t == "code":
            lines += ["```", plain(d.get("rich_text")), "```", ""]
        if b.get("has_children") and t != "toggle":
            lines += blocks_md(children(b["id"]), depth + 1 if is_list else depth)
    return lines


def page_doc(page_id):
    return re.sub(r"\n{3,}", "\n\n", "\n".join(blocks_md(children(page_id)))).strip()


def intro():
    """首頁介紹: the Chinese line, and the line starting 'English:'."""
    bl, on, zh, en = children(REDESIGN_PAGE), False, None, None
    for b in bl:
        t = b["type"]
        txt = plain((b.get(t) or {}).get("rich_text")).strip()
        if t.startswith("heading"):
            if on:
                break
            on = txt == "首頁介紹"
            continue
        if on and t == "paragraph" and txt:
            if txt.lower().startswith("english:"):
                en = txt.split(":", 1)[1].strip()
            elif zh is None:
                zh = txt
    return zh, en


def sync(log=print):
    if not token():
        raise LookupError("need_token")
    c = json.loads(CONTENT_F.read_text(encoding="utf-8"))
    old = {p.get("slug") or ("#" + (p.get("title") or "")): p for p in c["projects"]}
    pages, cur = [], None
    while True:
        r = api(f"databases/{PROJECTS_DB}/query", dict({"page_size": 100}, **({"start_cursor": cur} if cur else {})))
        pages += r["results"]
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    new, changed = [], []
    for pg in pages:
        f = project_fields(pg)
        key = f.get("slug") or ("#" + (f.get("title") or ""))
        prev = old.get(key, {})
        p = dict(prev)
        p.update(f)
        if f.get("slug"):
            p["doc"] = page_doc(pg["id"])
        same = lambda a, b: a == b or (a in (None, "", False, []) and b in (None, "", False, []))
        diff = sorted(k for k in set(p) | set(prev) if not same(p.get(k), prev.get(k)))
        if diff:
            changed.append((f.get("slug") or f.get("title"), diff))
        new.append(p)
    new.sort(key=lambda p: (p.get("order") is None, p.get("order") or 0))
    c["projects"] = new
    try:
        zh, en = intro()
        for k, v in (("intro", en), ("intro_zh", zh)):
            if v and c["site"].get(k) != v:
                c["site"][k] = v
                changed.append(("首頁介紹", [k]))
    except RuntimeError as e:
        log("首頁介紹沒有同步：" + str(e))
    shutil.copy(CONTENT_F, CONTENT_F.with_suffix(".json.bak"))
    tmp = CONTENT_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, CONTENT_F)
    return changed


if __name__ == "__main__":
    for s, d in sync():
        print(s, ", ".join(d))
