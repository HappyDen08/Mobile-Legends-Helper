import requests
import json
from time import sleep

BASE_LIST_URL = "https://mapi.mobilelegends.com/hero/list"
BASE_DETAIL_URL = "https://mapi.mobilelegends.com/hero/detail"

OUTPUT_FILE = "mlbb_heroes_full.json"


def fetch_hero_list():
    resp = requests.get(BASE_LIST_URL, timeout=10)
    resp.raise_for_status()
    return resp.json()["data"]


def fetch_hero_detail(hero_id: int):
    resp = requests.get(f"{BASE_DETAIL_URL}?id={hero_id}", timeout=10)
    resp.raise_for_status()

    data = resp.json()

    if "data" not in data:
        print("API ERROR:", data)
        return {}

    return data["data"]


def fix_image_url(url: str):
    if url.startswith("//"):
        return "https:" + url
    return url


def skill_to_json(skill):

    if not skill:
        return {"name": "", "description": ""}

    # якщо skill це список
    if isinstance(skill, list):
        skill = skill[0] if skill else {}

    name = skill.get("name", "")
    desc = skill.get("description", "")
    effect = skill.get("effect", "")

    if effect:
        desc = f"{desc} {effect}"

    return {
        "name": name,
        "description": desc
    }


def build_hero(hero_meta, hero_detail):


    skills_raw = hero_detail.get("skill", {})
    skills = list(skills_raw.values()) if isinstance(skills_raw, dict) else skills_raw

    passive = skills[0] if len(skills) > 0 else None
    skill1 = skills[1] if len(skills) > 1 else None
    skill2 = skills[2] if len(skills) > 2 else None
    ultimate = skills[3] if len(skills) > 3 else None

    hero = {
        "name": hero_meta.get("name"),
        "image_url": fix_image_url(hero_meta.get("key", "")),
        "role": hero_detail.get("role"),
        "specialty": hero_detail.get("specialty"),
        "difficulty": hero_detail.get("difficulty"),
        "skills": {
            "passive": skill_to_json(passive),
            "skill_1": skill_to_json(skill1),
            "skill_2": skill_to_json(skill2),
            "ultimate": skill_to_json(ultimate)
        }
    }

    return hero


def main():

    heroes_meta = fetch_hero_list()

    result = []

    for hero in heroes_meta:

        hero_id = hero["heroid"]

        print("Fetching", hero["name"])

        detail = fetch_hero_detail(hero_id)

        hero_json = build_hero(hero, detail)

        result.append(hero_json)

        sleep(0.25)

    result.sort(key=lambda x: x["name"])

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print("Saved", len(result), "heroes")


if __name__ == "__main__":
    main()