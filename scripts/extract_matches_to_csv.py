import json
import pandas as pd

def _format_list_to_tuple_str(lst):
    # Convert list of strings to like: "('Hero1', 'Hero2')"
    if not lst:
        return "()"
    return "(" + ", ".join(f"'{item}'" for item in lst) + ")"

def extract_matches():
    print("Loading mlbb_io_tournament_matches_2025_2026.json...")
    with open("mlbb_io_tournament_matches_2025_2026.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    rows = []
    
    for t in data.get("tournaments", []):
        t_code = str(t.get("tournament_id"))
        for m in t.get("matches", []):
            try:
                date = m.get("date", "")
                t1_name = m["team1"]["name"]
                t1_side = "blue" # usually t1 is blue
                t2_name = m["team2"]["name"]
                t2_side = "red" # usually t2 is red
                
                # Picks
                t1_picks = [p["hero"].strip() for p in m.get("draft", {}).get("team1", {}).get("picks", []) if isinstance(p, dict) and "hero" in p]
                t2_picks = [p["hero"].strip() for p in m.get("draft", {}).get("team2", {}).get("picks", []) if isinstance(p, dict) and "hero" in p]
                
                # Bans
                t1_bans = [b.strip() for b in m.get("draft", {}).get("team1", {}).get("bans", []) if isinstance(b, str)]
                t2_bans = [b.strip() for b in m.get("draft", {}).get("team2", {}).get("bans", []) if isinstance(b, str)]
                
                # Winner
                winner_side = m.get("winner", {}).get("side", "")
                t1_result = 1.0 if winner_side == "team1" else 0.0
                t2_result = 1.0 if winner_side == "team2" else 0.0
                
                # Match Length
                length_str = m.get("length", "00:00")
                if not length_str: length_str = "00:00"
                parts = length_str.split(":")
                game_time_sec = 0.0
                if len(parts) == 2:
                    game_time_sec = float(int(parts[0]) * 60 + int(parts[1]))
                elif len(parts) == 3:
                    game_time_sec = float(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
                
                # Basic matching of columns from consolidated_game_data.csv
                rows.append({
                    "tournament_code": t_code,
                    "date": date,
                    "t1_name": t1_name,
                    "t1_side": t1_side,
                    "t1_picks": _format_list_to_tuple_str(t1_picks),
                    "t1_bans": _format_list_to_tuple_str(t1_bans),
                    "t1_result": t1_result,
                    "t2_name": t2_name,
                    "t2_side": t2_side,
                    "t2_picks": _format_list_to_tuple_str(t2_picks),
                    "t2_bans": _format_list_to_tuple_str(t2_bans),
                    "t2_result": t2_result,
                    "game_time_str": length_str,
                    "game_time_sec": game_time_sec,
                    "match_format_BON": 3, # Hardcoded default or extract if available
                    "game_no": 1, 
                    "t1_points": 0.0,
                    "t2_points": 0.0,
                    "tournament_stage": "bracket"
                })
            except Exception as e:
                continue

    df = pd.DataFrame(rows)
    output_filename = "test_parse_match/data/parsed_matches.csv"
    df.to_csv(output_filename, index=False)
    print(f"Successfully extracted {len(df)} matches into {output_filename}!")
    print("Columns:", df.columns.tolist())

if __name__ == "__main__":
    extract_matches()
