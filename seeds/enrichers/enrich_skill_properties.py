#!/usr/bin/env python3
from __future__ import annotations

import json
import re
from html import unescape
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_URL = "https://mobile-legends.fandom.com/api.php"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


def api_parse_text(page: str) -> str:
    query = urlencode(
        {
            "action": "parse",
            "page": page,
            "prop": "text",
            "format": "json",
            "formatversion": "2",
        }
    )
    req = Request(f"{API_URL}?{query}", headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("parse", {}).get("text", "")


def api_parse_wikitext(page: str) -> str:
    query = urlencode(
        {
            "action": "parse",
            "page": page,
            "prop": "wikitext",
            "format": "json",
            "formatversion": "2",
        }
    )
    req = Request(f"{API_URL}?{query}", headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("parse", {}).get("wikitext", "")


def clean_html(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|li|tr|dd|dt|h\d)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def extract_ability_tables(html_text: str) -> list[tuple[str, str]]:
    section_match = re.search(
        r'<h2><span class="mw-headline" id="Abilities">Abilities</span>.*?(?=<h2>)',
        html_text,
        flags=re.DOTALL,
    )
    if not section_match:
        return []

    section = section_match.group(0)
    pattern = re.compile(
        r'<h3><span class="mw-headline" id="[^"]+">([^<]+)</span>.*?</h3>\s*'
        r'(<table class="wikitable".*?</table>)',
        flags=re.DOTALL | re.IGNORECASE,
    )
    return [(clean_html(headline), table_html) for headline, table_html in pattern.findall(section)]


def extract_props_from_table(table_html: str) -> dict[str, str]:
    props = {"cooldown": "", "mana_cost": "", "base_dmg": ""}
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, flags=re.DOTALL | re.IGNORECASE)

    for row in rows:
        cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, flags=re.DOTALL | re.IGNORECASE)
        if len(cells) < 2:
            continue

        label = clean_html(cells[0]).lower()
        value = clean_html(" | ".join(cells[1:]))
        if not value:
            continue

        if "cooldown" in label and not props["cooldown"]:
            props["cooldown"] = value
        elif "mana cost" in label and not props["mana_cost"]:
            props["mana_cost"] = value
        elif ("base dmg" in label or "base damage" in label) and not props["base_dmg"]:
            props["base_dmg"] = value

    # Fallback: many heroes keep these properties in the skill header line,
    # not in dedicated table rows.
    fallback_patterns = {
        "cooldown": [
            r"Cooldown:\s*<small>(.*?)</small>",
            r"Cooldown:\s*([^|<\n]+)",
        ],
        "mana_cost": [
            r"Mana Cost:\s*<small>(.*?)</small>",
            r"Mana Cost:\s*([^|<\n]+)",
        ],
        "base_dmg": [
            r"Base Damage:\s*<small>(.*?)</small>",
            r"Base DMG:\s*<small>(.*?)</small>",
            r"Base Damage:\s*([^|<\n]+)",
            r"Base DMG:\s*([^|<\n]+)",
        ],
    }
    for key, patterns in fallback_patterns.items():
        if props[key]:
            continue
        for pattern in patterns:
            match = re.search(pattern, table_html, flags=re.DOTALL | re.IGNORECASE)
            if match:
                props[key] = clean_html(match.group(1))
                if props[key]:
                    break

    return props


def build_props_map(hero_name: str) -> dict[str, dict[str, str]]:
    html_text = api_parse_text(hero_name)
    mapping: dict[str, dict[str, str]] = {}
    for headline, table_html in extract_ability_tables(html_text):
        mapping[headline.lower()] = extract_props_from_table(table_html)
    return mapping


def parse_wiki_template_params(section: str) -> dict[str, str]:
    params: dict[str, str] = {}
    current_key: str | None = None

    for raw_line in section.splitlines():
        line = raw_line.rstrip()
        if line.strip().startswith("}}"):
            current_key = None
            continue

        match = re.match(r"^\|\s*([a-zA-Z0-9_-]+)\s*=\s*(.*)$", line)
        if match:
            current_key = match.group(1).strip().lower()
            params[current_key] = match.group(2).strip()
            continue

        if current_key is not None and not line.lstrip().startswith("|"):
            params[current_key] = (params[current_key] + "\n" + line.strip()).strip()

    return params


def build_props_map_from_wikitext(hero_name: str) -> dict[str, dict[str, str]]:
    wikitext = api_parse_wikitext(hero_name)
    abilities_match = re.search(r"==\s*Abilities\s*==(.*?)(?=\n==[^=])", wikitext, flags=re.DOTALL | re.IGNORECASE)
    if not abilities_match:
        return {}

    abilities = abilities_match.group(1)
    parts = re.split(r"===\s*([^=]+?)\s*===", abilities)
    # parts: [prefix, headline1, section1, headline2, section2, ...]
    result: dict[str, dict[str, str]] = {}
    for i in range(1, len(parts), 2):
        headline = clean_html(parts[i]).lower()
        section = parts[i + 1] if i + 1 < len(parts) else ""
        params = parse_wiki_template_params(section)

        cooldown = clean_html(params.get("cooldown", ""))
        mana_cost = clean_html(params.get("mana-cost", ""))
        if not mana_cost:
            mana_cost = clean_html(params.get("mana_cost", ""))
        if not mana_cost:
            mana_cost = clean_html(params.get("energy-cost", ""))
        if not mana_cost:
            mana_cost = clean_html(params.get("energy_cost", ""))

        level_scaling = clean_html(params.get("level-scaling", ""))
        if not level_scaling:
            level_scaling = clean_html(params.get("level_scaling", ""))
        base_dmg_match = re.search(r"Base\s*Damage\s*:\s*(.+)", level_scaling, flags=re.IGNORECASE)
        base_dmg = clean_html(base_dmg_match.group(1)) if base_dmg_match else ""
        result[headline] = {"cooldown": cooldown, "mana_cost": mana_cost, "base_dmg": base_dmg}
    return result


def main() -> None:
    path = Path(__file__).parent.parent.parent / "data" / "raw" / "heroes.json"
    heroes = json.loads(path.read_text(encoding="utf-8"))

    for idx, hero in enumerate(heroes, start=1):
        name = hero.get("name", "")
        if not name:
            continue

        try:
            props_map = build_props_map(name)
        except Exception as exc:  # noqa: BLE001
            print(f"[{idx}/{len(heroes)}] {name}: FAIL ({exc})")
            continue

        # Fallback from source template params for heroes where HTML table
        # doesn't expose cooldown/mana/base damage as separate rows.
        try:
            wiki_props_map = build_props_map_from_wikitext(name)
        except Exception:
            wiki_props_map = {}

        for skill in hero.get("skills", []):
            key = str(skill.get("mw_headline", "")).strip().lower()
            props = props_map.get(key, {"cooldown": "", "mana_cost": "", "base_dmg": ""})
            fallback_props = wiki_props_map.get(key, {"cooldown": "", "mana_cost": "", "base_dmg": ""})
            if not props.get("cooldown"):
                props["cooldown"] = fallback_props.get("cooldown", "")
            if not props.get("mana_cost"):
                props["mana_cost"] = fallback_props.get("mana_cost", "")
            if not props.get("base_dmg"):
                props["base_dmg"] = fallback_props.get("base_dmg", "")
            skill["cooldown"] = props.get("cooldown", "")
            skill["mana_cost"] = props.get("mana_cost", "")
            skill["base_dmg"] = props.get("base_dmg", "")

        print(f"[{idx}/{len(heroes)}] {name}: OK")

    path.write_text(json.dumps(heroes, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Updated {path}")


if __name__ == "__main__":
    main()
