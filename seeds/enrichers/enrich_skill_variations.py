#!/usr/bin/env python3
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_URL = "https://mobile-legends.fandom.com/api.php"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


def api_parse_wikitext(page: str) -> str:
    q = urlencode(
        {
            "action": "parse",
            "page": page,
            "prop": "wikitext",
            "format": "json",
            "formatversion": "2",
        }
    )
    req = Request(f"{API_URL}?{q}", headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=45) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload.get("parse", {}).get("wikitext", "")


def clean_plain(text: str) -> str:
    text = text or ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</?[^>]+>", " ", text)
    text = re.sub(r"\[\[([^|\]]+)\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def parse_template_params(template_text: str) -> dict[str, str]:
    params: dict[str, str] = {}
    current_key: str | None = None
    for raw in template_text.splitlines():
        line = raw.rstrip()
        m = re.match(r"^\|\s*([a-zA-Z0-9_-]+)\s*=\s*(.*)$", line)
        if m:
            current_key = m.group(1).strip().lower()
            params[current_key] = m.group(2).strip()
            continue
        if current_key and not line.lstrip().startswith("|"):
            params[current_key] = (params[current_key] + "\n" + line.strip()).strip()
    return params


def extract_balanced_template(text: str, start_idx: int) -> tuple[str, int] | None:
    depth = 0
    i = start_idx
    n = len(text)
    while i < n - 1:
        pair = text[i : i + 2]
        if pair == "{{":
            depth += 1
            i += 2
            continue
        if pair == "}}":
            depth -= 1
            i += 2
            if depth == 0:
                return text[start_idx:i], i
            continue
        i += 1
    return None


def first_ability_template(section: str) -> str | None:
    m = re.search(r"\{\{[Aa]bility\b", section)
    if not m:
        return None
    out = extract_balanced_template(section, m.start())
    return out[0] if out else None


def parse_variant_list_from_tabber(section: str) -> list[dict[str, str]]:
    tabber_match = re.search(r"<tabber>(.*?)</tabber>", section, flags=re.DOTALL | re.IGNORECASE)
    if not tabber_match:
        return []
    tabber = tabber_match.group(1)
    markers = list(re.finditer(r"\|-\|([^=\n]+)=", tabber))
    variants: list[dict[str, str]] = []
    for idx, mark in enumerate(markers):
        label = clean_plain(mark.group(1))
        start = mark.end()
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(tabber)
        block = tabber[start:end]
        tpl = first_ability_template(block)
        if not tpl:
            continue
        params = parse_template_params(tpl)
        variants.append(build_skill_payload(label, params))
    return variants


def extract_base_dmg(params: dict[str, str]) -> str:
    level_scaling = params.get("level-scaling", "") or params.get("level_scaling", "")
    properties = params.get("properties", "")
    for source in [level_scaling, properties]:
        if not source:
            continue
        m = re.search(r"Base\s*Damage\s*:\s*(.+)", source, flags=re.IGNORECASE)
        if m:
            return clean_plain(m.group(1))
    return ""


def build_skill_payload(label: str, params: dict[str, str]) -> dict[str, str]:
    mana = (
        params.get("mana-cost", "")
        or params.get("mana_cost", "")
        or params.get("energy-cost", "")
        or params.get("energy_cost", "")
    )
    return {
        "label": clean_plain(label),
        "skill_name": clean_plain(params.get("name", "")),
        "description": clean_plain(params.get("description", "")),
        "cooldown": clean_plain(params.get("cooldown", "")),
        "mana_cost": clean_plain(mana),
        "base_dmg": extract_base_dmg(params),
    }


def parse_abilities_from_wikitext(wikitext: str) -> list[dict[str, object]]:
    m = re.search(r"==\s*Abilities\s*==(.*?)(?=\n==[^=])", wikitext, flags=re.DOTALL | re.IGNORECASE)
    if not m:
        return []
    abilities = m.group(1)
    parts = re.split(r"===\s*([^=]+?)\s*===", abilities)
    out: list[dict[str, object]] = []
    for i in range(1, len(parts), 2):
        headline = clean_plain(parts[i])
        section = parts[i + 1] if i + 1 < len(parts) else ""
        variants = parse_variant_list_from_tabber(section)

        if variants:
            default_variant = next((v for v in variants if v["label"].lower() == "default"), variants[0])
        else:
            tpl = first_ability_template(section)
            if not tpl:
                continue
            default_variant = build_skill_payload("Default", parse_template_params(tpl))

        out.append(
            {
                "mw_headline": headline,
                "default": default_variant,
                "variations": variants,
            }
        )
    return out


def merge_skills(hero: dict, ability_data: list[dict[str, object]]) -> None:
    existing = {str(s.get("mw_headline", "")).lower(): s for s in hero.get("skills", [])}
    merged: list[dict] = []

    for item in ability_data:
        headline = str(item["mw_headline"])
        key = headline.lower()
        default = item["default"]  # type: ignore[assignment]
        variations = item["variations"]  # type: ignore[assignment]
        skill = dict(existing.get(key, {}))

        skill["mw_headline"] = headline
        if not skill.get("skill_name"):
            skill["skill_name"] = default.get("skill_name", "")
        if not skill.get("text_between_hr_and_skill_terms"):
            skill["text_between_hr_and_skill_terms"] = default.get("description", "")

        skill["cooldown"] = skill.get("cooldown") or default.get("cooldown", "")
        skill["mana_cost"] = skill.get("mana_cost") or default.get("mana_cost", "")
        skill["base_dmg"] = skill.get("base_dmg") or default.get("base_dmg", "")
        skill["variations"] = variations
        merged.append(skill)

    known = {s["mw_headline"].lower() for s in merged if s.get("mw_headline")}
    for s in hero.get("skills", []):
        if str(s.get("mw_headline", "")).lower() not in known:
            merged.append(s)

    hero["skills"] = merged


def main() -> None:
    path = Path(__file__).parent.parent.parent / "data" / "raw" / "heroes.json"
    heroes = json.loads(path.read_text(encoding="utf-8"))
    total = len(heroes)
    for idx, hero in enumerate(heroes, start=1):
        name = hero.get("name", "")
        if not name:
            continue
        try:
            wikitext = api_parse_wikitext(name)
            ability_data = parse_abilities_from_wikitext(wikitext)
            if ability_data:
                merge_skills(hero, ability_data)
            print(f"[{idx}/{total}] {name}: OK")
        except Exception as exc:  # noqa: BLE001
            print(f"[{idx}/{total}] {name}: FAIL ({exc})")

    path.write_text(json.dumps(heroes, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Updated {path}")


if __name__ == "__main__":
    main()
