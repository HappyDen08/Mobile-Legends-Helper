#!/usr/bin/env python3
"""
Scrape MLBB hero data from Fandom (via MediaWiki API) into one JSON file.

Targets requested fields:
- Hero title
- Full hero photo URL
- Hero icon URL
- Hero stats table (Level 1 / Level 15 / Growth)
- Skill sections (Passive / Skill 1 / Skill 2 / Ultimate) with text between <hr> and "Skill terms"
"""

from __future__ import annotations

import argparse
import html
import json
import re
import time
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://mobile-legends.fandom.com/api.php"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


def api_get(params: dict[str, Any]) -> dict[str, Any]:
    query = urlencode(params)
    req = Request(f"{API_URL}?{query}", headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def clean_html(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|li|tr|dd|dt|h\d)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def normalize_key(name: str) -> str:
    key = clean_html(name).lower()
    key = re.sub(r"\([^)]*\)", "", key)
    key = key.replace("%", "percent")
    key = re.sub(r"[^a-z0-9]+", "_", key)
    key = re.sub(r"_+", "_", key).strip("_")
    return key


def parse_hero_links_from_miya(html_text: str) -> list[str]:
    # "Next hero" link style requested by user:
    # span[typeof="mw:File"] ... HeroXXX-icon ... <a href="/wiki/HeroName"...>
    pattern = re.compile(
        r'data-image-name="Hero\d+[^"]*-icon\.png".*?'
        r'<span style="white-space:normal"><a href="/wiki/([^"]+)" title="([^"]+)">',
        flags=re.DOTALL,
    )
    titles: list[str] = ["Miya"]
    seen = {"Miya"}

    for match in pattern.finditer(html_text):
        title = html.unescape(match.group(2)).strip()
        if title and title not in seen:
            seen.add(title)
            titles.append(title)
    return titles


def extract_full_photo(html_text: str) -> str | None:
    match = re.search(
        r'<figure class="pi-item pi-image"[^>]*>.*?<a href="([^"]+)"',
        html_text,
        flags=re.DOTALL,
    )
    return html.unescape(match.group(1)) if match else None


def extract_hero_icon(html_text: str, full_photo_url: str | None) -> str | None:
    def pick_src_from_img_tag(img_tag: str) -> str | None:
        data_src = re.search(r'data-src="([^"]+)"', img_tag)
        if data_src:
            return html.unescape(data_src.group(1))
        src = re.search(r'src="([^"]+)"', img_tag)
        if src:
            value = html.unescape(src.group(1))
            if not value.startswith("data:image/"):
                return value
        return None

    hero_num = None
    if full_photo_url:
        m = re.search(r"Hero(\d+)-portrait", full_photo_url)
        if m:
            hero_num = m.group(1)

    if hero_num:
        icon_match = re.search(
            rf"<img[^>]*data-image-name=\"Hero{hero_num}[^\"]*-icon\.png\"[^>]*>",
            html_text,
            flags=re.DOTALL,
        )
        if icon_match:
            picked = pick_src_from_img_tag(icon_match.group(0))
            if picked:
                return picked

    fallback = re.search(
        r'<img[^>]*data-image-name="Hero\d+[^"]*-icon\.png"[^>]*>',
        html_text,
        flags=re.DOTALL,
    )
    if not fallback:
        return None
    return pick_src_from_img_tag(fallback.group(0))


def extract_stats(html_text: str) -> dict[str, dict[str, str]]:
    table_match = re.search(
        r'<table class="wikitable"[^>]*>.*?Hero stats.*?</table>',
        html_text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not table_match:
        return {"1lvl": {}, "15lvl": {}, "boost_per_level": {}}

    table_html = table_match.group(0)
    rows = re.findall(r"<tr>(.*?)</tr>", table_html, flags=re.DOTALL | re.IGNORECASE)

    lvl1: dict[str, str] = {}
    lvl15: dict[str, str] = {}
    growth: dict[str, str] = {}

    for row in rows:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.DOTALL | re.IGNORECASE)
        if len(cells) < 2:
            continue

        attr = normalize_key(cells[0])
        if not attr or attr == "hero_stats":
            continue

        c1 = clean_html(cells[1]) if len(cells) > 1 else ""
        c2 = clean_html(cells[2]) if len(cells) > 2 else c1
        c3 = clean_html(cells[3]) if len(cells) > 3 else ""

        lvl1[attr] = c1
        lvl15[attr] = c2
        growth[attr] = c3

    return {"1lvl": lvl1, "15lvl": lvl15, "boost_per_level": growth}


def extract_ability_blocks(html_text: str) -> list[tuple[str, str]]:
    sec = re.search(
        r'<h2><span class="mw-headline" id="Abilities">Abilities</span>.*?(?=<h2>)',
        html_text,
        flags=re.DOTALL,
    )
    if not sec:
        return []

    section = sec.group(0)
    pattern = re.compile(
        r'<h3><span class="mw-headline" id="[^"]+">([^<]+)</span>.*?</h3>\s*'
        r"(<table class=\"wikitable\".*?</table>)",
        flags=re.DOTALL | re.IGNORECASE,
    )
    return [(clean_html(h), t) for h, t in pattern.findall(section)]


def extract_skill_text_from_table(table_html: str) -> str:
    desc_match = re.search(
        r"<hr\s*/?>(.*?)(?:<hr\s*/?>\s*<b>\s*Skill terms\s*</b>|</td>\s*</tr>)",
        table_html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not desc_match:
        return ""
    return clean_html(desc_match.group(1))


def extract_skill_name_from_table(table_html: str) -> str:
    name_match = re.search(r"<b[^>]*>(.*?)</b>", table_html, flags=re.DOTALL | re.IGNORECASE)
    return clean_html(name_match.group(1)) if name_match else ""


def extract_skills(html_text: str) -> list[dict[str, str]]:
    skills: list[dict[str, str]] = []
    for headline, table_html in extract_ability_blocks(html_text):
        skills.append(
            {
                "mw_headline": headline,
                "skill_name": extract_skill_name_from_table(table_html),
                "text_between_hr_and_skill_terms": extract_skill_text_from_table(table_html),
            }
        )
    return skills


def parse_hero_page(title: str) -> dict[str, Any]:
    payload = api_get(
        {
            "action": "parse",
            "page": title,
            "prop": "text",
            "format": "json",
            "formatversion": "2",
        }
    )

    parsed = payload.get("parse", {})
    html_text = parsed.get("text", "")
    page_title = parsed.get("title", title)

    full_photo = extract_full_photo(html_text)
    icon = extract_hero_icon(html_text, full_photo)
    stats = extract_stats(html_text)
    skills = extract_skills(html_text)

    return {
        "name": page_title,
        "full_photo": full_photo,
        "icon": icon,
        "stats": stats,
        "skills": skills,
    }


def build_hero_list() -> list[str]:
    miya = api_get(
        {
            "action": "parse",
            "page": "Miya",
            "prop": "text",
            "format": "json",
            "formatversion": "2",
        }
    )
    miya_html = miya.get("parse", {}).get("text", "")
    titles = parse_hero_links_from_miya(miya_html)

    # User requested total 132 heroes.
    if len(titles) > 132:
        return titles[:132]
    return titles


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape MLBB heroes from Fandom wiki.")
    parser.add_argument(
        "--output",
        default="mlbb_heroes_fandom_132.json",
        help="Output JSON path",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.15,
        help="Delay between requests in seconds",
    )
    args = parser.parse_args()

    titles = build_hero_list()
    print(f"Hero pages discovered: {len(titles)}")

    result: list[dict[str, Any]] = []
    for i, title in enumerate(titles, start=1):
        print(f"[{i}/{len(titles)}] Parsing {title}")
        try:
            result.append(parse_hero_page(title))
        except Exception as exc:  # noqa: BLE001
            print(f"  ! Failed for {title}: {exc}")
        time.sleep(args.sleep)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"Saved {len(result)} heroes -> {args.output}")


if __name__ == "__main__":
    main()
