"""Read-only title lookup. No library paths, media bytes or model messages go out."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import http.client
import json
import re
import unicodedata
from urllib.parse import quote, urlencode

from .media import token


@dataclass(frozen=True)
class Query:
    title: str
    kind: str
    year: str

    @property
    def key(self):
        return token(f"{self.kind}|{self.title}|{self.year}")


def query_for(item):
    """Use a show label once for all seasons. Never send episode filenames."""
    text = unicodedata.normalize("NFKC", item.series or item.title).strip()
    if not text or re.search(r"[/\\@?#=]|\w+://|[\x00-\x1f]", text):
        return None
    # Release tags can contain uploader names. Drop the entire encoding suffix.
    text = re.split(r"(?i)[\s._\[(【-]+(?:[48]k|(?:480|720|1080|2160)p|blu[ .-]?ray|web[- .]?(?:dl|rip)|"
                    r"bd(?:rip|remux)|hdr10?|x26[45]|h\.?26[45]|hevc|国粤双语|中字|国语版)(?!\w)", text, 1)[0]
    year = ""
    match = re.search(r"(?:[. _-]+|[（(【\[])\s*((?:19|20)\d{2})\s*[)）\]】]?$", text)
    if match and match.start() and int(match[1]) <= date.today().year + 3:
        text, year = text[:match.start()], match[1]
    title = re.sub(r"[._\s]+", " ", text.strip(" _.-《》")).strip()
    if (not 1 <= len(title) <= 100 or not any(c.isalnum() for c in title)
            or re.match(r"(?i)^(?:(?:img|vid|dsc|mov|mmexport|wxvideo|screen recording|wechat|pxl|mvimg)[ -]?\d|"
                        r"(?:微信视频|屏幕录制|录屏|未命名|视频会议)|[0-9a-f-]{16,}$|(?:s\d{1,2})?e\d+$)", title)
            or (title.isdecimal() and len(title) != 4)):
        return None
    return Query(title, "series" if item.show else "movie", year)


def _name(text):
    return re.sub(r"[\s.·:：_'’\-]+", "", unicodedata.normalize("NFKC", text).casefold())


class Paused(Exception):
    """The user disabled lookup, turned off the TV or disconnected Wi-Fi."""


class NotFound(Exception):
    """The provider has no such artwork."""


def fetch(host, path, allowed):
    """Fixed HTTPS origins only. Never follow an external redirect or a metadata URL."""
    if not allowed():
        raise Paused
    limit = 8 * 1024 * 1024 if host == "images.metahub.space" else 4 * 1024 * 1024
    conn = http.client.HTTPSConnection(host, timeout=10)
    try:
        conn.request("GET", path, headers={"User-Agent": "SparkLabTV/1.5 (personal TV artwork; "
                                                   "https://github.com/Wahuwahuuu/tv_edge_cloud_demo)"})
        with conn.getresponse() as resp:
            if resp.status == 404:
                raise NotFound
            if resp.status != 200:
                raise OSError("图库暂时不可用")
            body = resp.read(limit + 1)
        if len(body) > limit:
            raise ValueError("图库响应过大")
        return body
    finally:
        conn.close()


def _wikidata_ids(title, allowed):
    """Corroborate a translated title via an exact Wikidata label/alias and P345."""
    def api(**params):
        path = "/w/api.php?" + urlencode(dict(format="json", **params))
        return json.loads(fetch("www.wikidata.org", path, allowed))

    search = api(action="wbsearchentities", search=title, language="zh", uselang="zh", type="item", limit=12)
    ids = [hit["id"] for hit in search["search"] if re.fullmatch(r"Q\d+", hit["id"])
           and _name(hit.get("match", {}).get("text", "")) == _name(title)]
    if not ids:
        return set()
    data = api(action="wbgetentities", ids="|".join(ids), props="claims")
    return {claim["mainsnak"]["datavalue"]["value"]
            for entity in data["entities"].values() for claim in entity.get("claims", {}).get("P345", [])
            if claim.get("rank") != "deprecated" and claim.get("mainsnak", {}).get("snaktype") == "value"}


def candidates(query, allowed):
    """Return (unambiguous IMDb id, choices). Search order alone is never proof."""
    path = f"/catalog/{query.kind}/top/search={quote(query.title, safe='')}.json"
    result = json.loads(fetch("v3-cinemeta.strem.io", path, allowed))
    entries = {}
    for meta in result["metas"]:
        ident = meta.get("id", "")
        year = str(meta.get("releaseInfo", ""))[:4]
        if (meta.get("type") != query.kind or not re.fullmatch(r"tt\d{7,10}", ident)
                or not isinstance(meta.get("name"), str) or not meta["name"].strip()
                or query.year and year != query.year):
            continue
        entries[ident] = {"id": ident, "name": meta["name"][:100],
                          "year": year if year.isdecimal() else ""}
    if not entries:
        return "", []
    exact = {i for i, row in entries.items() if _name(row["name"]) == _name(query.title)}
    if not exact:
        exact = entries.keys() & _wikidata_ids(query.title, allowed)
    # Several remakes can share one international title. Incomplete
    # translations in Wikidata must not decide the version.
    known = {_name(entries[i]["name"]) for i in exact}
    versions = [row for row in entries.values() if _name(row["name"]) in known]
    if len(versions) == 1:
        return versions[0]["id"], []
    return "", (versions or list(entries.values()))[:8]


IMAGES = {"poster": "poster", "backdrop": "background", "title_art": "logo"}


def download(ident, field, allowed):
    if not re.fullmatch(r"tt\d{7,10}", ident):
        raise ValueError("无效条目")
    raw = fetch("images.metahub.space", f"/{IMAGES[field]}/medium/{ident}/img", allowed)
    # Only raster images. Do not trust extensions or pass remote HTML to the web view.
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and raw[12:16] == b"IHDR" and raw[-8:-4] == b"IEND":
        return ".png", raw
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP" and len(raw) == int.from_bytes(raw[4:8], "little") + 8:
        return ".webp", raw
    if field != "title_art" and raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"):
        return ".jpg", raw
    raise ValueError("图片格式不受支持")
