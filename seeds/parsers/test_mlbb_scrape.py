import json
import time
from playwright.sync_api import sync_playwright

def test_scrape_builds():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        url = "https://mlbb.gg/heroes/1?rank_filter=Mythic&mode=pro"
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        
        builds_btn = page.locator("button:has-text('Builds')").first
        builds_btn.wait_for(state="visible", timeout=5000)
        builds_btn.click()
        time.sleep(2)
        
        extracted = page.evaluate('''() => {
            let data = [];
            
            // Look for "Equipment" or "Pro Builds" and get the 6 item tooltips underneath it
            let parents = document.getElementsByClassName("mt-4 w-full space-y-3 md:space-y-4");
            if (parents.length > 0) {
                let firstParent = parents[0];
                
                // Emblems are in a grid with 3 items usually, spells are 1 item.
                // The main build is always a list of 6 items.
                // Let's grab all tooltip divs inside the first parent.
                let allTooltips = firstParent.querySelectorAll("div[class*='pointer-events-none absolute']");
                
                // The first 6 are ALWAYS the items! The 7th+ are the emblems and spells visually.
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
            return data;
        }''')
        
        print("Extracted Data:", json.dumps(extracted, indent=2))
        browser.close()

if __name__ == "__main__":
    test_scrape_builds()
