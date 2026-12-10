import json
import os
import urllib.request
import urllib.parse

# Paths
base_dir = "/Users/happy/Python Projects/MobileLegendsBot"
json_path = os.path.join(base_dir, "data/raw/mlbb_io_items_details.json")
output_dir = os.path.join(base_dir, "assets/items_images")

os.makedirs(output_dir, exist_ok=True)

with open(json_path, "r", encoding="utf-8") as f:
    data = json.load(f)

print(f"Loaded {len(data)} items to download.")

for item_name, details in data.items():
    img_url = details.get("img_url")
    if not img_url:
        continue
    
    # img_url example: https://mlbb.io/_next/image?url=%2Fimages%2Fitems%2FAntique%20Cuirass.png&w=128&q=75
    # The image returned will be webp or png depending on the server, but let's save them as .png since the original extension in URL is .png
    # But wait, Next.js image endpoint usually returns WebP. Let's just save as .webp or .png. We'll use .png for simplicity.
    safe_name = item_name.replace("/", "_").replace(":", "")
    output_file = os.path.join(output_dir, f"{safe_name}.png")
    
    if os.path.exists(output_file):
        continue
    
    try:
        # We need a user-agent
        req = urllib.request.Request(
            img_url, 
            headers={'User-Agent': 'Mozilla/5.0'}
        )
        with urllib.request.urlopen(req) as response, open(output_file, 'wb') as out_file:
            out_file.write(response.read())
        print(f"Downloaded: {safe_name}.png")
    except Exception as e:
        print(f"Failed to download {safe_name}: {e}")

print("Done downloading all item icons.")
