from PIL import Image
import os
import shutil

INPUT_DIR = "/Users/happy/output"
OUTPUT_DIR = "/Users/happy/heroes_final_icons_2"

os.makedirs(OUTPUT_DIR, exist_ok=True)

count = 0

for file in os.listdir(INPUT_DIR):
    path = os.path.join(INPUT_DIR, file)

    try:
        size_kb = os.path.getsize(path) / 1024

        # 🎯 твій кейс
        if not (size_kb >= 200):
            continue

        img = Image.open(path)
        w, h = img.size

        # тільки квадратні
        if w == h and w in (128, 256, 512):
            shutil.copy(path, os.path.join(OUTPUT_DIR, file))
            count += 1

    except:
        continue

print("Hero icons found:", count)