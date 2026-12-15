# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow==13.0.0"]
# ///
"""Refresh the mainland Honor of Kings website catalog and its official portraits."""

import argparse
import fcntl
import hashlib
import html
import io
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/heroes"
PUBLIC = ROOT / "public/hero-data"
PAGES_CATALOG = ROOT / "pages/hero-data/catalog.json"
SOURCE = "https://pvp.qq.com/zlkdatasys/heroskinlist.json"
LEGACY = "https://pvp.qq.com/web201605/js/herolist.json"
DETAIL_ROOT = "https://pvp.qq.com/web201605/herodetail"
APPLE = "https://itunes.apple.com/lookup?id=989673964&country=cn"
NEWS_HOST = "apps.game.qq.com"
NEWS_API = f"https://{NEWS_HOST}/wmp/v3.1/"
ANNOUNCEMENTS = (NEWS_API + "?p0=18&p1=searchNewsKeywordsList&page=1&pagesize=32"
                 "&order=sIdxTime&source=web_pc&type=iTag&id=656")
CHINA = ZoneInfo("Asia/Shanghai")
IMAGE_HOST = "game-1255653016.file.myqcloud.com"
USER_AGENT = "KPL-BPMind/1.0 (official public hero catalog refresh)"
ROLES = {"1": "战士", "2": "法师", "3": "坦克", "4": "刺客", "5": "射手", "6": "辅助"}
LANES = {"对抗路", "打野", "中路", "发育路", "游走"}
EVENT_GUESTS = {"632", "648", "633", "652", "630", "649", "631", "635", "640"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url, *, missing=False, method="GET"):
    """Refuse redirects; retry transient failures without retrying access denials."""
    for attempt in range(3):
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT}, method=method)
            with build_opener(NoRedirect()).open(request, timeout=18) as response:
                data = response.read(12_000_001)
                if len(data) > 12_000_000:
                    raise ValueError(f"Unexpected response size for {url}")
                return data, dict(response.headers.items())
        except HTTPError as exc:
            if missing and exc.code in (404, 410):
                return None, {}
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise
            delay = exc.headers.get("Retry-After")
            if delay:
                seconds = int(delay) if delay.isdigit() else (
                    parsedate_to_datetime(delay) - datetime.now(UTC)
                ).total_seconds()
                if seconds > 60:
                    raise RuntimeError(f"Retry {url} after {delay}") from exc
                time.sleep(max(0, seconds))
        except (TimeoutError, URLError, ConnectionError):
            if attempt == 2:
                raise
        time.sleep(2**attempt)
    raise AssertionError("Unreachable")


def permissions(host):
    url = f"https://{host}/robots.txt"
    data, _ = download(url, missing=True)
    rules = RobotFileParser(url)
    rules.parse(data.decode("utf-8-sig").splitlines() if data else [])
    return rules


def read(url, policies, **kwargs):
    parts = urlsplit(url)
    policy = policies.get(parts.netloc)
    if parts.scheme != "https" or policy is None or not all(
        policy.can_fetch(agent, url) for agent in (USER_AGENT, "OpenAI", "GPTBot", "ChatGPT-User")
    ):
        raise ValueError(f"Access policy does not permit {url}")
    return download(url, **kwargs)


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def rows_by_id(rows, key):
    output = {}
    for row in rows:
        hero_id = str(row[key])
        if not re.fullmatch(r"[0-9]+", hero_id) or hero_id in output:
            raise ValueError(f"Invalid or duplicate ID: {hero_id}")
        output[hero_id] = row
    if not output:
        raise ValueError("Empty roster")
    return output


def attach_client_version(catalog, stage):
    body, _ = read(APPLE, {"itunes.apple.com": permissions("itunes.apple.com")})
    apps = [app for app in json.loads(body)["results"]
            if app.get("trackId") == 989673964 and app.get("trackName") == "王者荣耀"]
    if len(apps) != 1 or not re.fullmatch(r"\d+(?:\.\d+)+", apps[0]["version"]):
        raise ValueError("China App Store returned no verifiable client version")
    app = apps[0]
    catalog["clientVersion"] = app["version"]
    catalog["clientSourceUrl"] = APPLE
    catalog["clientCheckedAt"] = datetime.now(UTC).isoformat()
    catalog.pop("season", None)
    seasons = set(re.findall(r"(?<![A-Za-z0-9])(S\d+)赛季现已开启", app.get("releaseNotes", "")))
    if len(seasons) == 1:
        catalog["season"] = seasons.pop()
    (stage / "apple-client.json").write_bytes(body)


def announcement_day(article, now):
    # sIdxTime is the publication timestamp. The maintenance window is in the body.
    published = datetime.fromisoformat(article["sIdxTime"]).replace(tzinfo=CHINA)
    if published > now:
        return None
    paragraphs = re.sub(r"</(?:p|div|li)>|<br\s*/?>", "\n", article["sContent"], flags=re.I)
    content = html.unescape(re.sub(r"<[^>]+>", "", paragraphs))
    content = re.sub(r"[^\S\n]+", "", content)
    if not re.search(r"【更新范围】\s*(?:正式服)?全服(?:[。；;\n]|【|$)", content):
        return None
    match = re.search(
        r"【更新时间】\s*(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日([^【\n]{0,90})", content
    )
    if not match:
        return None
    year, month, day, window = match.groups()
    year = int(year) if year else published.year + (published.month == 12 and int(month) == 1)
    date = datetime(year, int(month), int(day), tzinfo=CHINA)
    hours = re.match(r"(\d{1,2})[:：](\d{2})[-–—~～至](\d{1,2})[:：](\d{2})", window)
    # For unrecognized times accept only once the entire announcement date is past.
    finished = date + timedelta(days=1)
    if hours:
        h1, m1, h2, m2 = map(int, hours.groups())
        started = date.replace(hour=h1, minute=m1)
        finished = date.replace(hour=h2, minute=m2)
        if finished < started:
            finished += timedelta(days=1)
    return date.date().isoformat() if finished <= now else None


def attach_game_version(catalog, stage):
    policies = {NEWS_HOST: permissions(NEWS_HOST)}
    listing, _ = read(ANNOUNCEMENTS, policies)
    response = json.loads(listing)
    if response.get("status") != 0:
        raise ValueError("Tencent announcement listing unavailable")
    now = datetime.now(CHINA)
    candidates = []
    for row in response["msg"]["result"]:
        title = row["sTitle"]
        if "更新公告" not in title or any(t in title for t in ("体验服", "抢先服", "测试服", "灰度", "前瞻", "预告")):
            continue
        doc_id = str(row["iNewsId"])
        if not doc_id.isascii() or not doc_id.isdecimal():
            raise ValueError("Unexpected announcement ID")
        detail = NEWS_API + f"public/searchNews.php?p0=18&source=web_pc&id={doc_id}"
        body, _ = read(detail, policies)
        wrapper = re.fullmatch(r"\s*var\s+searchObj\s*=\s*(\{.*\})\s*;?\s*",
                               body.decode("utf-8-sig"), re.DOTALL)
        if not wrapper:
            raise ValueError("Unrecognized Tencent article response")
        payload = json.loads(wrapper[1])
        article = payload.get("msg")
        if payload.get("status") != 0 or not isinstance(article, dict):
            raise ValueError("Tencent article unavailable")
        if str(article.get("iNewsId")) != doc_id or article.get("sTitle") != title:
            raise ValueError("Article does not match its list entry")
        version = article.get("sGameVersion") or ""
        if not re.fullmatch(r"V\d+(?:\.\d+)*", version):
            continue
        effective = announcement_day(article, now)
        if not effective or effective < catalog.get("gameVersionUpdatedAt", ""):
            continue
        candidates.append((effective, article))
    if not candidates:
        raise ValueError("No verified live game version in the latest 32 mainland announcements")
    effective, article = max(candidates, key=lambda item: (item[0], item[1]["sIdxTime"]))
    doc_id = article["iNewsId"]
    dump(stage / "game-version.json", {
        "listUrl": ANNOUNCEMENTS,
        "articleApiUrl": NEWS_API + f"public/searchNews.php?p0=18&source=web_pc&id={doc_id}",
        "checkedAt": now.isoformat(), "announcement": article,
    })
    catalog.update(gameVersion=article["sGameVersion"], gameVersionUpdatedAt=effective,
                   gameVersionSourceUrl=f"https://pvp.qq.com/web201706/newsdetail.shtml?tid={doc_id}")


def refresh_metadata_only(*, game):
    target = PUBLIC / "catalog.json"
    catalog = json.loads(target.read_bytes())
    history = RAW / ("version-updates" if game else "client-updates")
    history.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=history) as pending:
        stage = Path(pending)
        if game:
            attach_game_version(catalog, stage)
            receipt = stage / "game-version.json"
        else:
            attach_client_version(catalog, stage)
            receipt = stage / "apple-client.json"
        dest = history / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ.json")
        receipt.replace(dest)
        dump(stage / "catalog.json", catalog)
        (stage / "catalog.json").replace(target)
    print(f"Updated game version {catalog['gameVersion']}" if game
          else f"Updated iOS {catalog['clientVersion']} from the China App Store")


def export_pages_catalog():
    catalog = json.loads((PUBLIC / "catalog.json").read_bytes())
    fetched = datetime.fromisoformat(catalog["fetchedAt"]).astimezone(UTC)
    snapshot = fetched.strftime("%Y%m%dT%H%M%S%fZ")
    manifest = json.loads((RAW / snapshot / "manifest.json").read_bytes())
    portraits = rows_by_id(manifest["avatars"], "id")
    heroes = rows_by_id(catalog["heroes"], "id")
    if portraits.keys() != heroes.keys():
        raise ValueError("The catalog and portrait manifest have different hero IDs")
    for hero_id, hero in heroes.items():
        portrait = portraits[hero_id]
        parts = urlsplit(portrait["url"])
        stem = Path(hero["avatar"]).stem
        if parts.scheme != "https" or parts.netloc != IMAGE_HOST or stem != f"{hero_id}-{portrait['sha256'][:20]}":
            raise ValueError(f"Portrait source does not match the local catalog for {hero_id}")
        hero["avatar"] = portrait["url"]
    PAGES_CATALOG.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=PAGES_CATALOG.parent) as pending:
        target = Path(pending) / PAGES_CATALOG.name
        dump(target, catalog)
        target.replace(PAGES_CATALOG)
    print(f"Exported {len(heroes)} entries with official portrait URLs to {PAGES_CATALOG.relative_to(ROOT)}")


def desktop_detail_url(hero_id, name, pinyin, policies):
    slugs = [hero_id]
    if pinyin != hero_id and re.fullmatch(r"[a-z0-9_-]+", pinyin):
        slugs.append(pinyin)
    for slug in slugs:
        url = f"{DETAIL_ROOT}/{slug}.shtml"
        page, _ = read(url, policies, missing=True)
        if not page:
            continue
        charset = re.search(rb"""charset\s*=\s*["']?([\w-]+)""", page[:1024], re.I)
        encoding = "utf-8" if charset and charset[1].lower() in (b"utf-8", b"utf8") else "gb18030"
        content = page.decode(encoding, errors="replace")
        ename = re.search(r"""\bename\s*=\s*['"]?([0-9]+)""", content)
        if not ename or ename[1] != hero_id:
            continue
        cname = re.search(r"""\bcname\s*=\s*['"]([^'"]+)['"]""", content)
        cover = re.search(r"""<h2\b[^>]*class=["']cover-name["'][^>]*>(.*?)</h2>""", content, re.I)
        if any(match and html.unescape(match[1]).strip() == name for match in (cname, cover)):
            return url
    return None


# 官方分路字段分别为职业名“法师”“射手”和空值。只在没有有效分路时人工补充。
LANE_FALLBACKS = {
    ("138", "王维"): ["中路"],
    ("547", "卢雅那"): ["发育路"],
    ("549", "心魔六耳"): ["打野", "对抗路"],
}


def catalog_lanes(hero_id, name, raw):
    lanes = [x for x in (raw or "").split("/") if x in LANES]
    if not lanes and (hero_id, name) in LANE_FALLBACKS:
        return {"lanes": LANE_FALLBACKS[hero_id, name], "laneSource": "manual"}
    return {"lanes": lanes}


def collect(row, titles, policies, stage):
    from PIL import Image

    hero_id, name = str(row["yxid_a7"]), row["yxmclb_9965"].strip()
    if not name:
        raise ValueError(f"Empty name for {hero_id}")
    codes = [row["zzy_2397"], row.get("fzy_8576")]
    roles = list(dict.fromkeys(ROLES[str(code)] for code in codes if code))
    if not roles:
        raise ValueError(f"No role for {hero_id}")
    record = {"id": hero_id, "name": name, "roles": roles,
              **catalog_lanes(hero_id, name, row.get("fllb_2105"))}
    if row.get("yxpymc_4614"):
        record["pinyin"] = row["yxpymc_4614"]
    if row.get("sxsjlb_1516"):
        record["releasedOn"] = datetime.strptime(row["sxsjlb_1516"], "%Y%m%d").date().isoformat()
    if hero_id in EVENT_GUESTS:
        record["scopeNote"] = "2026 年全球英雄派对限时英雄，仅在活动指定模式开放。"
    if hero_id == "549" and row.get("ssbdyx_6269") == "167":
        record["note"] = "孙悟空的命格形态。正式服规则支持单独禁选，并可与孙悟空在同一局出现。"
    if hero_id in titles and titles[hero_id].get("cname") == name and titles[hero_id].get("title"):
        record["title"] = titles[hero_id]["title"]
    else:
        detail, _ = read(f"https://pvp.qq.com/zlkdatasys/zsbd_herolist/{hero_id}.json", policies, missing=True)
        if detail:
            profile = json.loads(detail)
            if str(profile["ename"]) != hero_id or profile["cname"] != name:
                raise ValueError(f"Profile identity mismatch for {hero_id}")
            if profile.get("title"):
                record["title"] = profile["title"]
            (stage / f"profile-{hero_id}.json").write_bytes(detail)

    detail_url = desktop_detail_url(hero_id, name, record.get("pinyin", ""), policies)
    if detail_url:
        record["detailUrl"] = detail_url
    url = row["yxtxlb_8443"]
    if urlsplit(url).netloc != IMAGE_HOST:
        raise ValueError(f"Unrecognized official portrait origin: {url}")
    data, _ = read(url, policies)

    with Image.open(io.BytesIO(data)) as portrait:
        extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[portrait.format]
        if not 0 < portrait.width * portrait.height <= 16_000_000:
            raise ValueError(f"Invalid portrait dimensions for {hero_id}")
        portrait.load()
        dimensions = list(portrait.size)
    digest = sha(data)
    filename = f"{hero_id}-{digest[:20]}.{extension}"
    (stage / "avatars" / filename).write_bytes(data)
    record["avatar"] = f"/hero-data/avatars/{filename}"
    return record, {"id": hero_id, "url": url, "sha256": digest, "size": dimensions}


def sync():
    policies = {host: permissions(host) for host in ("pvp.qq.com", IMAGE_HOST)}
    roster_data, headers = read(SOURCE, policies)
    title_data, title_headers = read(LEGACY, policies)
    roster = rows_by_id(json.loads(roster_data)["yxlb20_2489"], "yxid_a7")
    titles = rows_by_id(json.loads(title_data), "ename")
    fetched = datetime.now(UTC)
    snapshot = fetched.strftime("%Y%m%dT%H%M%S%fZ")
    # Stage on the project filesystem. Publish the index only after all assets exist.
    with TemporaryDirectory(dir=RAW) as temporary:
        stage = Path(temporary)
        (stage / "avatars").mkdir()
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda row: collect(row, titles, policies, stage), roster.values()))
        heroes, assets = zip(*results, strict=True)
        lower_headers = {k.lower(): v for k, v in headers.items()}
        catalog = {"fetchedAt": fetched.isoformat(), "sourceUrl": SOURCE, "heroes": heroes}
        old_index = PUBLIC / "catalog.json"
        if old_index.exists():
            old = json.loads(old_index.read_bytes())
            for key in ("gameVersion", "gameVersionUpdatedAt", "gameVersionSourceUrl"):
                if key in old:
                    catalog[key] = old[key]
        if lower_headers.get("last-modified"):
            catalog["sourceUpdatedAt"] = parsedate_to_datetime(lower_headers["last-modified"]).isoformat()
        try:
            attach_client_version(catalog, stage)
        except (OSError, ValueError) as exc:
            print(f"Optional App Store version unavailable: {exc}")
        try:
            attach_game_version(catalog, stage)
        except (OSError, ValueError) as exc:
            print(f"Game update announcement unavailable: {exc}")
        (stage / "roster.json").write_bytes(roster_data)
        (stage / "titles.json").write_bytes(title_data)
        dump(stage / "manifest.json", {
            "fetchedAt": catalog["fetchedAt"], "sourceUrl": SOURCE,
            "rosterSha256": sha(roster_data), "responseHeaders": headers,
            "titleUrl": LEGACY, "titleSha256": sha(title_data), "titleHeaders": title_headers,
            "avatars": assets,
        })
        dump(stage / "catalog.json", catalog)
        (PUBLIC / "avatars").mkdir(parents=True, exist_ok=True)
        for avatar in (stage / "avatars").iterdir():
            avatar.replace(PUBLIC / "avatars" / avatar.name)
        (stage / "avatars").rmdir()
        archive = RAW / snapshot
        stage.rename(archive)
        transient = archive / "catalog-public.tmp"
        transient.write_bytes((archive / "catalog.json").read_bytes())
        os.replace(transient, PUBLIC / "catalog.json")
        print(f"{len(heroes)} verified entries and portraits; snapshot {snapshot}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--client-only", action="store_true", help="Refresh only the China iOS app metadata")
    modes.add_argument("--version-only", action="store_true", help="Refresh only the live game version")
    modes.add_argument("--export-pages", action="store_true", help="Export the current catalog with official portrait URLs")
    args = parser.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    with (RAW / ".sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.export_pages:
            export_pages_catalog()
        elif args.client_only or args.version_only:
            refresh_metadata_only(game=args.version_only)
        else:
            sync()
