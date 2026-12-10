#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import html
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlparse, unquote
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MLBB_API_BASE = "https://api.mlbb.io/api"
LIQUIPEDIA_API = "https://liquipedia.net/mobilelegends/api.php"
MLBB_CLIENT_SECRET = "259009191be734535393edc59e865dce"
USER_AGENT = "MobileLegendsBot/1.0 (contact: test@example.com) Mozilla/5.0"


def api_get_json(
    url: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    retries: int = 5,
) -> dict:
    if params:
        url = f"{url}?{urlencode(params, doseq=True)}"
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "gzip",
    }
    if headers:
        req_headers.update(headers)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = Request(url, headers=req_headers)
            with urlopen(req, timeout=90) as resp:
                raw = resp.read()
                if "gzip" in str(resp.headers.get("Content-Encoding", "")).lower():
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        except HTTPError as exc:
            last_exc = exc
            if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                time.sleep(min(20.0, 0.8 * (2**attempt)))
                continue
            raise
        except URLError as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(min(20.0, 0.8 * (2**attempt)))
                continue
            raise
    assert last_exc is not None
    raise last_exc


def mlbb_get(path: str, params: dict[str, Any] | None = None) -> dict:
    return api_get_json(
        f"{MLBB_API_BASE}{path}",
        params=params,
        headers={"X-Client-Secret": MLBB_CLIENT_SECRET},
    )

_last_liquipedia_parse = 0.0


def liquipedia_parse_page(page: str, prop: str = "wikitext") -> dict:
    global _last_liquipedia_parse
    now = time.time()
    sleep_time = 30.0 - (now - _last_liquipedia_parse)
    if sleep_time > 0:
        print(f"  -> Liquipedia API rate limit: sleeping for {sleep_time:.1f}s (action=parse 30s limit)")
        time.sleep(sleep_time)

    res = api_get_json(
        LIQUIPEDIA_API,
        params={
            "action": "parse",
            "page": page,
            "prop": prop,
            "formatversion": 2,
            "format": "json",
        },
    )
    _last_liquipedia_parse = time.time()
    return res


def liquipedia_parse_text(text: str, prop: str = "text") -> dict:
    global _last_liquipedia_parse
    now = time.time()
    sleep_time = 30.0 - (now - _last_liquipedia_parse)
    if sleep_time > 0:
        print(f"  -> Liquipedia API rate limit: sleeping for {sleep_time:.1f}s (action=parse 30s limit)")
        time.sleep(sleep_time)

    res = api_get_json(
        LIQUIPEDIA_API,
        params={
            "action": "parse",
            "text": text,
            "contentmodel": "wikitext",
            "prop": prop,
            "formatversion": 2,
            "format": "json",
        },
    )
    _last_liquipedia_parse = time.time()
    return res


def norm_key(s: str) -> str:
    s = html.unescape(s).lower()
    s = s.replace("&", "and")
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def strip_tags(raw: str) -> str:
    raw = re.sub(r"<br\s*/?>", " ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = html.unescape(raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw


def first_href(cell_html: str) -> str | None:
    m = re.search(r'href="([^"]+)"', cell_html, flags=re.IGNORECASE)
    if not m:
        return None
    return html.unescape(m.group(1))


def extract_page_from_href(href: str | None) -> str | None:
    if not href:
        return None
    if href.startswith("/mobilelegends/"):
        return unquote(href.split("/mobilelegends/", 1)[1])
    if href.startswith("https://liquipedia.net/mobilelegends/"):
        return unquote(href.split("/mobilelegends/", 1)[1])
    return None


def extract_team_title(cell_html: str) -> str | None:
    for candidate in re.findall(r'<a[^>]*title="([^"]+)"', cell_html, flags=re.IGNORECASE):
        title = html.unescape(candidate).strip()
        if title and not title.lower().startswith("file:"):
            return title
    text = strip_tags(cell_html)
    return text or None


def extract_img_alts(raw_html: str) -> list[str]:
    out: list[str] = []
    for alt in re.findall(r'<img[^>]*alt="([^"]*)"', raw_html, flags=re.IGNORECASE):
        name = html.unescape(alt).strip()
        if name:
            out.append(name)
    return out


def extract_draft(cell_html: str) -> tuple[list[str], list[str]]:
    bans_match = re.search(
        r'<div[^>]*class="[^"]*bans-filter[^"]*"[^>]*>(.*?)</div>',
        cell_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    bans_html = bans_match.group(1) if bans_match else ""
    picks_zone = re.sub(
        r'<div[^>]*class="[^"]*bans-filter[^"]*"[^>]*>.*?</div>',
        "",
        cell_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    picks_match = re.search(r"<div[^>]*>(.*?)</div>", picks_zone, flags=re.IGNORECASE | re.DOTALL)
    picks_html = picks_match.group(1) if picks_match else picks_zone
    return extract_img_alts(picks_html), extract_img_alts(bans_html)


def normalize_page_name_from_link(stats_link: str) -> str | None:
    parsed = urlparse(stats_link)
    if "/mobilelegends/" not in parsed.path:
        return None
    page = parsed.path.split("/mobilelegends/", 1)[1]
    return unquote(page)


def extract_tournament_pages_from_stats_wikitext(wikitext: str) -> list[str]:
    pages: list[str] = []
    seen: set[str] = set()
    for line in wikitext.splitlines():
        m = re.match(r"^\|\s*tournament\d*\s*=\s*(.+?)\s*$", line, flags=re.IGNORECASE)
        if not m:
            continue
        value = m.group(1).strip()
        if not value:
            continue
        value = value.replace(" ", "_")
        if value not in seen:
            seen.add(value)
            pages.append(value)
    return pages


def parse_game_history_table(html_table: str, lane_by_hero_key: dict[str, list[str]]) -> list[dict]:
    matches: list[dict] = []
    rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", html_table, flags=re.IGNORECASE | re.DOTALL)
    for row_html in rows:
        if "<th" in row_html.lower():
            continue
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row_html, flags=re.IGNORECASE | re.DOTALL)
        if len(cells) < 9:
            continue

        date = strip_tags(cells[0])
        tournament_label = strip_tags(cells[1])
        tournament_page = extract_page_from_href(first_href(cells[1]))

        team1_title = extract_team_title(cells[2])
        team2_title = extract_team_title(cells[4])
        team1_short = strip_tags(cells[2])
        team2_short = strip_tags(cells[4])

        picks1, bans1 = extract_draft(cells[3])
        picks2, bans2 = extract_draft(cells[5])

        winner_title = extract_team_title(cells[6])
        length = strip_tags(cells[7])
        patch = strip_tags(cells[8])
        vod_url = None
        if len(cells) >= 10:
            for href in re.findall(r'href="([^"]+)"', cells[9], flags=re.IGNORECASE):
                href_dec = html.unescape(href)
                if href_dec.startswith("http"):
                    vod_url = href_dec
                    break

        def attach_lane(hero_name: str) -> dict:
            lane = lane_by_hero_key.get(norm_key(hero_name))
            return {
                "hero": hero_name,
                "lane_recc": lane if lane else None,
            }

        winner_side = None
        if winner_title and team1_title and norm_key(winner_title) == norm_key(team1_title):
            winner_side = "team1"
        elif winner_title and team2_title and norm_key(winner_title) == norm_key(team2_title):
            winner_side = "team2"

        matches.append(
            {
                "date": date,
                "tournament_label": tournament_label,
                "tournament_page": tournament_page,
                "team1": {"name": team1_title, "short": team1_short},
                "team2": {"name": team2_title, "short": team2_short},
                "draft": {
                    "team1": {
                        "picks": [attach_lane(h) for h in picks1],
                        "bans": bans1,
                    },
                    "team2": {
                        "picks": [attach_lane(h) for h in picks2],
                        "bans": bans2,
                    },
                },
                "winner": {
                    "side": winner_side,
                    "name": winner_title,
                },
                "length": length,
                "patch": patch or None,
                "vod_url": vod_url,
            }
        )
    return matches


def load_lane_map(heroes_json_path: Path) -> dict[str, list[str]]:
    data = json.loads(heroes_json_path.read_text(encoding="utf-8"))
    lane_map: dict[str, list[str]] = {}
    for hero in data:
        name = str(hero.get("name", "")).strip()
        if not name:
            continue
        lanes = hero.get("lane_recc") or hero.get("line_recc") or []
        if isinstance(lanes, str):
            lanes = [lanes]
        lanes = [str(x).strip() for x in lanes if str(x).strip()]
        lane_map[norm_key(name)] = lanes
    return lane_map


def extract_tournament_stage_pages(stats_page: str) -> list[str]:
    payload = liquipedia_parse_page(stats_page, prop="wikitext")
    wikitext = payload.get("parse", {}).get("wikitext", "")
    pages = extract_tournament_pages_from_stats_wikitext(wikitext)
    if pages:
        return pages
    if stats_page.endswith("/Statistics"):
        base = stats_page[: -len("/Statistics")]
        return [f"{base}/Group_Stage", f"{base}/Playoffs"]
    return [stats_page]


def fetch_matches_for_stage_pages(stage_pages: list[str], lane_map: dict[str, list[str]], per_tournament_limit: int) -> list[dict]:
    invoke_text = "{{#invoke:Game history|create|tournaments=" + ", ".join(stage_pages) + f"|limit={per_tournament_limit}" + "}}"
    payload = liquipedia_parse_text(invoke_text, prop="text")
    html_text = payload.get("parse", {}).get("text", "")
    return parse_game_history_table(html_text, lane_map)


def default_stage_pages_from_stats_page(stats_page: str) -> list[str]:
    if stats_page.endswith("/Statistics"):
        base = stats_page[: -len("/Statistics")]
        return [f"{base}/Group_Stage", f"{base}/Playoffs"]
    return [stats_page]


def parse_year(date_iso: str | None) -> int | None:
    if not date_iso:
        return None
    try:
        return dt.datetime.fromisoformat(date_iso.replace("Z", "+00:00")).year
    except ValueError:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Parse MLBB pro tournament matches (picks/bans/winner) for selected years."
    )
    parser.add_argument(
        "--years",
        default="2025,2026",
        help="Comma-separated years (default: 2025,2026)",
    )
    parser.add_argument(
        "--heroes-json",
        default="../../data/raw/heroes.json",
        help="Path to heroes.json (for lane inference)",
    )
    parser.add_argument(
        "--per-tournament-limit",
        type=int,
        default=2000,
        help="Limit for Game history query per tournament (default: 2000)",
    )
    parser.add_argument(
        "--output",
        default="../../data/raw/mlbb_io_tournament_matches_2025_2026.json",
        help="Output JSON file",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=2.0,
        help="Delay between tournaments in seconds (default: 2.0)",
    )
    args = parser.parse_args()

    years = {int(y.strip()) for y in args.years.split(",") if y.strip()}
    lane_map = load_lane_map(Path(args.heroes_json))

    tournaments_payload = mlbb_get("/tournament/all")
    tournaments = tournaments_payload.get("data", []) if tournaments_payload.get("success") else []

    selected = []
    for t in tournaments:
        y = parse_year(t.get("start_date")) or parse_year(t.get("end_date"))
        if y in years:
            selected.append(t)
    selected.sort(key=lambda x: x.get("start_date") or "")

    out_tournaments: list[dict] = []
    all_matches: list[dict] = []

    for idx, t in enumerate(selected, start=1):
        t_id = t.get("id")
        name = t.get("name")
        link = t.get("link")
        print(f"[{idx}/{len(selected)}] {name}")

        stats_page = normalize_page_name_from_link(link or "")
        if not stats_page:
            print("  -> skip: no valid liquipedia stats page in link")
            continue

        try:
            stage_pages = default_stage_pages_from_stats_page(stats_page)
            matches = fetch_matches_for_stage_pages(stage_pages, lane_map, args.per_tournament_limit)
            if not matches:
                # Fallback path: discover exact stage pages via HeroStats template.
                stage_pages = extract_tournament_stage_pages(stats_page)
                matches = fetch_matches_for_stage_pages(stage_pages, lane_map, args.per_tournament_limit)
        except Exception as exc:
            print(f"  -> error: {exc}")
            if args.sleep > 0:
                time.sleep(args.sleep)
            continue

        record = {
            "tournament_id": t_id,
            "tournament_name": name,
            "date_range": t.get("date"),
            "start_date": t.get("start_date"),
            "end_date": t.get("end_date"),
            "statistics_link": link,
            "stage_pages": stage_pages,
            "matches_count": len(matches),
            "matches": matches,
        }
        out_tournaments.append(record)

        for m in matches:
            flat = dict(m)
            flat["tournament_id"] = t_id
            flat["tournament_name"] = name
            flat["statistics_link"] = link
            all_matches.append(flat)

        if args.sleep > 0:
            time.sleep(args.sleep)

    out = {
        "generated_at_utc": dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source": {
            "mlbb_api_tournaments": "/tournament/all",
            "liquipedia_game_history_module": "#invoke:Game history|create",
        },
        "filters": {"years": sorted(years)},
        "lane_note": "lane_recc is inferred from local heroes.json (recommended lane), not exact in-match lane.",
        "tournaments_count": len(out_tournaments),
        "matches_count": len(all_matches),
        "tournaments": out_tournaments,
        "matches": all_matches,
    }

    out_path = Path(args.output)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(all_matches)} matches from {len(out_tournaments)} tournaments -> {out_path}")


if __name__ == "__main__":
    main()
