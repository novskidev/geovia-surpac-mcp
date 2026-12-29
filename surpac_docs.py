"""Search the local Surpac reference manual (share/refman/english/Content/Surpac)."""

from __future__ import annotations

import glob
import html
import os
import re
from functools import lru_cache

SURPAC_ROOT = os.environ.get("SURPAC_ROOT", r"C:\Program Files\GEOVIA\Surpac")


PREFERRED_HOME: str | None = None  # set by the server to the running Surpac's install dir


def surpac_home() -> str | None:
    env = os.environ.get("SURPAC_HOME")
    if env and os.path.isdir(env):
        return env
    if PREFERRED_HOME and os.path.isdir(os.path.join(PREFERRED_HOME, "share", "refman")):
        return PREFERRED_HOME
    cands = [d for d in glob.glob(os.path.join(SURPAC_ROOT, "*_x64")) if os.path.isdir(d)]
    if not cands:
        return None

    def ver(d: str) -> tuple:
        n = os.path.basename(d).split("_")[0]
        # "80" -> (8,0) ; "792" -> (7,9,2) ; "781" -> (7,8,1)
        return tuple(int(c) for c in n)

    return max(cands, key=ver)


def docs_root() -> str | None:
    home = surpac_home()
    if not home:
        return None
    p = os.path.join(home, "share", "refman", "english", "Content", "Surpac")
    return p if os.path.isdir(p) else None


def html_to_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", h)
    h = re.sub(r"(?i)<br\s*/?>", "\n", h)
    h = re.sub(r"(?i)</(p|div|li|tr|h\d|pre|table)>", "\n", h)
    h = re.sub(r"(?i)<(td|th)\b[^>]*>", " | ", h)
    h = re.sub(r"<[^>]+>", "", h)
    h = html.unescape(h).replace("\xa0", " ")
    lines = [l.strip() for l in h.splitlines()]
    junk = {"Open topic with navigation", "You are here:", "Overview", "Procedures", "Examples", "-->", "GEOVIA Surpac"}
    out = [l for l in lines if l and l not in junk and not l.startswith("Support Forum") and not l.startswith("Copyright")]
    return "\n".join(out)


def _title(h: str) -> str:
    m = re.search(r"(?is)<title>(.*?)</title>", h)
    return html.unescape(m.group(1)).strip() if m else ""


def _index() -> list[tuple[str, str, str]]:
    root = docs_root()
    return _index_for(root) if root else []


@lru_cache(maxsize=4)
def _index_for(root: str) -> list[tuple[str, str, str]]:
    items = []
    for path in glob.glob(os.path.join(root, "**", "*.htm"), recursive=True):
        rel = os.path.relpath(path, root).replace("\\", "/")
        if os.path.basename(rel).startswith("proxy"):
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                h = f.read()
        except OSError:
            continue
        items.append((rel, _title(h), html_to_text(h)))
    return items


def search(query: str, limit: int = 10, section: str | None = None) -> list[dict]:
    words = [w.lower() for w in re.findall(r"\w+", query) if len(w) > 1]
    if not words:
        return []
    phrase = query.lower().strip()
    results = []
    for rel, title, text in _index():
        if section and not rel.lower().startswith(section.lower().rstrip("/") + "/"):
            continue
        tl, xl = title.lower(), text.lower()
        score = 0.0
        for w in words:
            c = xl.count(w)
            if c == 0 and w not in tl and w not in rel.lower():
                score = -1
                break
            score += min(c, 20) + 15 * (w in tl) + 10 * (w in rel.lower())
        if score <= 0:
            continue
        if phrase in xl:
            score += 30
        i = xl.find(words[0])
        snippet = text[max(0, i - 120): i + 280].replace("\n", " ") if i >= 0 else text[:300]
        results.append({"topic": rel, "title": title, "score": round(score, 1), "snippet": snippet})
    results.sort(key=lambda r: -r["score"])
    return results[:limit]


def read(topic: str, max_chars: int = 30000) -> str:
    root = docs_root()
    if not root:
        raise FileNotFoundError("Surpac reference manual not found")
    topic = topic.replace("\\", "/").lstrip("/")
    if not topic.endswith(".htm"):
        topic += ".htm"
    path = os.path.normpath(os.path.join(root, topic))
    if not path.startswith(os.path.normpath(root)):
        raise ValueError("topic outside the manual")
    if not os.path.exists(path):
        # allow bare file names like "function"
        hits = [r for r, _, _ in _index() if r.lower().endswith("/" + os.path.basename(topic).lower())]
        if not hits:
            raise FileNotFoundError(f"No topic {topic}")
        path = os.path.join(root, hits[0])
    with open(path, encoding="utf-8", errors="replace") as f:
        text = html_to_text(f.read())
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n\n[... truncated, {len(text) - max_chars} more chars]"
    return text
