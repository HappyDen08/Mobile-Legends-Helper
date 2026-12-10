import json
import time
from playwright.sync_api import sync_playwright

def scrape_builds():
    all_data = {}
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        
        for hero_id in range(1, 133):
            if hero_id == 130:
                continue
                
            url = f"https://mlbb.gg/heroes/{hero_id}?rank_filter=Mythic&mode=pro"
            print(f"Scraping hero {hero_id}/132...")
            
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=20000)
                
                try:
                    builds_btn = page.locator("button:has-text('Builds')").first
                    builds_btn.wait_for(state="visible", timeout=5000)
                    builds_btn.click(timeout=5000)
                    time.sleep(1)
                except Exception as e:
                    print(f"  [!] Could not click 'Builds' button for hero {hero_id}: {type(e).__name__}")
                    continue
                
                extracted = page.evaluate('''() => {
                    let heroName = "Unknown";
                    let h1 = document.querySelector("h1.text-xl.font-medium.break-words.text-white");
                    if (h1) {
                        heroName = h1.innerText.trim();
                    }
                    
                    let data = [];
                    // Look for the parent container housing the recommended builds
                    let parents = document.getElementsByClassName("mt-4 w-full space-y-3 md:space-y-4");
                    if (parents.length > 0) {
                        let firstParent = parents[0];
                        
                        // The primary build includes EXACTLY 6 items. They appear FIRST within the tooltips array.
                        // Anything after index 5 is Emblems or Spells.
                        let allTooltips = firstParent.querySelectorAll("div[class*='pointer-events-none absolute']");
                        let itemTooltips = Array.from(allTooltips).slice(0, 6);
                        
                        for (let t of itemTooltips) {
                            let itemData = {};
                            let hName = t.querySelector("h3, h4");
                            if (hName) {
                                itemData["name"] = hName.innerText.trim();
                            }
                            let pTags = t.querySelectorAll("p");
                            let stats = [];
                            for (let p of pTags) {
                                let text = p.innerText.trim();
                                let textLower = text.toLowerCase();
                                if (!textLower.includes("price") && !textLower.includes("sell") && text !== "") {
                                    stats.push(text);
                                }
                            }
                            itemData["stats"] = stats;
                            if (Object.keys(itemData).length > 0) {
                                data.push(itemData);
                            }
                        }
                    }
                    return {
                        hero_name: heroName,
                        builds: data
                    };
                }''')
                
                hero_name = extracted.get("hero_name", f"Hero_{hero_id}")
                all_data[hero_name] = extracted.get("builds", [])
                
                print(f"  -> Extracted {len(extracted.get('builds', []))} items for hero {hero_name} (ID: {hero_id})")
                
            except Exception as e:
                print(f"  [X] Failed on hero {hero_id}: {type(e).__name__}")
                
        browser.close()
        
    with open("mlbb_gg_hero_builds.json", "w", encoding="utf-8") as f:
        json.dump(all_data, f, ensure_ascii=False, indent=4)
        
    print("Done! All extracted data saved to mlbb_gg_hero_builds.json")

if __name__ == "__main__":
    scrape_builds()
