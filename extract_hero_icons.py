import UnityPy
import os
import glob

ASSETS_DIR = "/Users/happy/Python Projects/MobileLegendsBot/assets copy/UI/android"
OUTPUT_DIR = "/Users/happy/Python Projects/MobileLegendsBot/hero_portraits_output"

os.makedirs(OUTPUT_DIR, exist_ok=True)

# Hero portrait bundles: Hero000.unity3d, Hero011_add.unity3d, etc.
patterns = [
    os.path.join(ASSETS_DIR, "Hero*.unity3d"),
]

count = 0
for pattern in patterns:
    for filepath in sorted(glob.glob(pattern)):
        basename = os.path.basename(filepath)
        # Skip non-hero files (like HeroShowAnim, HeroTextureDepend, etc.)
        name_part = basename.replace(".unity3d", "").replace("_add", "")
        if not name_part.replace("Hero", "").isdigit():
            continue

        try:
            env = UnityPy.load(filepath)
            for obj in env.objects:
                if obj.type.name == "Texture2D":
                    data = obj.read()
                    # Only 256x512 portraits, skip masks
                    if data.m_Width == 256 and data.m_Height == 512:
                        name = data.m_Name
                        if "mask" in name.lower():
                            continue
                        out_path = os.path.join(OUTPUT_DIR, f"{name}.png")
                        data.image.save(out_path)
                        count += 1
        except Exception as e:
            print(f"Error {basename}: {e}")

print(f"Extracted {count} hero portraits to {OUTPUT_DIR}")
