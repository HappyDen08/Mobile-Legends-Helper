import json
import time
import os
import urllib.request
import urllib.parse
from playwright.sync_api import sync_playwright

def scrape_items():
    # Load unique items from mlbb_gg_hero_builds.json
    try:
        with open("mlbb_gg_hero_builds.json", "r", encoding="utf-8") as f:
            builds_data = json.load(f)
    except Exception as e:
        print(f"Error loading builds: {e}")
        return

    required_items = set()
    for hero, items in builds_data.items():
        for item in items:
            name = item.get("name")
            if name:
                required_items.add(name.strip())

    print(f"Loaded {len(required_items)} unique items to scrape from mlbb_gg_hero_builds.json")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        url = "https://mlbb.io/items"
        print(f"Navigating to {url} ...")
        page.goto(url, wait_until="networkidle", timeout=30000)
        
        print("Clicking 'Show more' buttons...")
        page.evaluate('''() => {
            let spans = document.querySelectorAll("span.flex.items-center.space-x-1");
            for (let s of spans) {
                if (s.innerText.toLowerCase().includes("show more")) {
                    s.click();
                }
            }
        }''')
        
        # Wait for description animations
        time.sleep(3)

        print("Extracting items and image URLs...")
        extracted_items = page.evaluate('''(requiredKeys) => {
            let data = {};
            let h3s = document.querySelectorAll("h3.font-bold.text-xl.leading-tight");
            
            for (let h3 of h3s) {
                let name = h3.innerText.trim();
                
                // Item Card is the bg-charcoal div
                let card = h3.closest("div.bg-charcoal");
                if (!card) continue;
                
                // Find image url
                let imgUrl = "";
                let img = card.querySelector("img");
                if (img) {
                    imgUrl = img.src; // Playwright will return absolute URL resolving /_next/image...
                }
                
                // Stats
                let stats = [];
                let spaceY1 = card.querySelector(".space-y-1");
                if (spaceY1) {
                    let statTags = spaceY1.querySelectorAll("p");
                    for (let p of statTags) {
                        let text = p.innerText.trim();
                        if (text) stats.push(text);
                    }
                }
                
                // Description (Unique Passives, etc.)
                let description = [];
                let descContainers = card.querySelectorAll("div.pt-2.border-t.border-rich-black");
                for (let container of descContainers) {
                    let pTags = container.querySelectorAll("p");
                    for (let p of pTags) {
                        let text = p.innerText.trim();
                        if (text) description.push(text);
                    }
                }
                
                data[name] = {
                    "name": name,
                    "stats": stats,
                    "description": description,
                    "img_url": imgUrl
                };
            }
            return data;
        }''', list(required_items))

        browser.close()

    normalized_req = {k.lower(): k for k in required_items}
    final_data = {}
    
    for ext_name, item_data in extracted_items.items():
        ext_lower = ext_name.lower()
        if ext_lower in normalized_req:
            final_data[ext_name] = item_data
        else:
            for req_lower, req_orig in normalized_req.items():
                if req_lower in ext_lower or ext_lower in req_lower:
                    final_data[req_orig] = item_data
                    break

    print(f"Extracted {len(final_data)} required items successfully out of {len(extracted_items)} total found on page.")

    # Now download the images
    base_images_dir = "item_images"
    if not os.path.exists(base_images_dir):
        os.makedirs(base_images_dir)
        
    print(f"Downloading {len(final_data)} item images...")
    
    for original_name, item_info in final_data.items():
        img_url = item_info.get("img_url")
        if not img_url:
            print(f"  [X] No image URL found for {original_name}")
            continue
            
        # Clean folder name just in case of weird characters
        clean_name = original_name.replace("/", "_").replace("\\\\", "_").replace(":", "")
        item_dir = os.path.join(base_images_dir, clean_name)
        if not os.path.exists(item_dir):
            os.makedirs(item_dir)
            
        img_path = os.path.join(item_dir, f"{clean_name}.png")
        
        try:
            req = urllib.request.Request(
                img_url, 
                headers={'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
            )
            with urllib.request.urlopen(req) as response, open(img_path, 'wb') as out_file:
                out_file.write(response.read())
            print(f"  -> Saved {original_name} image to {img_path}")
        except Exception as e:
            print(f"  [X] Failed to download image for {original_name}: {e}")

    out_file = "mlbb_io_items_details.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(final_data, f, ensure_ascii=False, indent=4)
    print(f"Saved to {out_file}")

if __name__ == "__main__":
    scrape_items()
