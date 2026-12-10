import json
import os
import urllib.request
import re

# Paths
base_dir = "/Users/happy/Python Projects/MobileLegendsBot"
json_path = os.path.join(base_dir, "data/raw/heroes.json")
output_dir = os.path.join(base_dir, "assets/heroes_icons")

os.makedirs(output_dir, exist_ok=True)

with open(json_path, "r", encoding="utf-8") as f:
    heroes = json.load(f)

print(f"Loaded {len(heroes)} heroes to download icons for.")

for hero in heroes:
    hero_name = hero.get("name")
    icon_url = hero.get("icon")
    
    if not hero_name or not icon_url:
        continue
    
    # URL example: https://static.wikia.nocookie.net/mobile-legends/images/8/8c/Hero011-icon.png/revision/latest/scale-to-width-down/56?cb=20241021145035
    # We want to remove /revision/latest... to get the original image.
    clean_url = icon_url.split('/revision/')[0]
    
    safe_name = hero_name.replace("/", "_").replace(":", "")
    output_file = os.path.join(output_dir, f"{safe_name}.png")
    
    if os.path.exists(output_file):
        continue
    
    try:
        req = urllib.request.Request(
            clean_url, 
            headers={'User-Agent': 'Mozilla/5.0'}
        )
        with urllib.request.urlopen(req) as response, open(output_file, 'wb') as out_file:
            out_file.write(response.read())
        print(f"Downloaded: {safe_name}.png")
    except Exception as e:
        print(f"Failed to download {safe_name}: {e}")

print("Done downloading all hero icons.")
