import pandas as pd
import json

def _adjust_hero_name(hero_name):
    return hero_name.lower()

def robust_division(numerator, denom, error_value=0):
    if denom == 0:
        return error_value
    else:
        return numerator/denom

def check_ban_pick_result(hero_name, t1_name, t1_side, t1_bans, t1_picks, t1_result, t2_name, t2_side, t2_bans, t2_picks, t2_result):
    if hero_name in t1_bans:
        ban_side = t1_side
        ban_against_team = t2_name
    elif hero_name in t2_bans:
        ban_side = t2_side
        ban_against_team = t1_name
    else:
        ban_side = None
        ban_against_team = None

    if hero_name in t1_picks:
        pick_side = t1_side
        pick_team = t1_name
        result = t1_result
    elif hero_name in t2_picks:
        pick_side = t2_side
        pick_team = t2_name
        result = t2_result
    else:
        pick_side = None
        pick_team = None
        result = None

    return ban_side, ban_against_team, pick_side, pick_team, result

def get_sides_bp_stats(bp_side_df):
    ban_counts = bp_side_df['ban_side'].value_counts()
    pick_counts = bp_side_df['pick_side'].value_counts()
    return {
        'blue_ban_num': ban_counts.get('blue', 0),
        'blue_pick_num': pick_counts.get('blue', 0),
        'red_ban_num': ban_counts.get('red', 0),
        'red_pick_num': pick_counts.get('red', 0),
    }

def get_win_lose_stats(res_gametime_df):
    win_games_df = res_gametime_df[res_gametime_df['result'] == 1]
    win_num = win_games_df.shape[0]
    win_avg_game_time_sec = win_games_df['game_time_sec'].mean()
    if pd.isna(win_avg_game_time_sec):
        win_avg_game_time_sec = 0
    lose_games_df = res_gametime_df[res_gametime_df['result'] == 0]
    lose_num = lose_games_df.shape[0]
    lose_avg_game_time_sec = lose_games_df['game_time_sec'].mean()
    if pd.isna(lose_avg_game_time_sec):
        lose_avg_game_time_sec = 0

    return {
        'full_win_num': win_num,
        'full_lose_num': lose_num,
        'full_win_avg_game_time_sec': round(win_avg_game_time_sec),
        'full_lose_avg_game_time_sec': round(lose_avg_game_time_sec),
    }

def get_derived_stats(num_games, sides_bp_stats, win_lose_stats):
    full_ban_num = sides_bp_stats['red_ban_num'] + sides_bp_stats['blue_ban_num']
    full_ban_rate = robust_division(full_ban_num, num_games, 0)
    full_pick_num = sides_bp_stats['red_pick_num'] + sides_bp_stats['blue_pick_num']
    full_pick_rate = robust_division(full_pick_num, num_games-full_ban_num, 0)
    full_bp_num = full_ban_num + full_pick_num
    full_bp_rate = robust_division(full_bp_num, num_games, 0)
    full_win_rate = robust_division(win_lose_stats['full_win_num'], full_pick_num, 0)

    blue_ban_ratio = robust_division(sides_bp_stats['blue_ban_num'], full_ban_num, 0)
    red_ban_ratio = robust_division(sides_bp_stats['red_ban_num'], full_ban_num, 0)
    blue_pick_rate = robust_division(sides_bp_stats['blue_pick_num'], num_games - full_ban_num - sides_bp_stats['red_pick_num'], 0)
    red_pick_rate = robust_division(sides_bp_stats['red_pick_num'], num_games - full_ban_num - sides_bp_stats['blue_pick_num'], 0)

    return {
        'blue_ban_ratio': round(blue_ban_ratio, 4),
        'red_ban_ratio': round(red_ban_ratio, 4),
        'blue_pick_rate': round(blue_pick_rate, 4),
        'red_pick_rate': round(red_pick_rate, 4),
        'full_ban_num': full_ban_num,
        'full_ban_rate': round(full_ban_rate, 4),
        'full_pick_num': full_pick_num,
        'full_pick_rate': round(full_pick_rate, 4),
        'full_bp_num': full_bp_num,
        'full_bp_rate': round(full_bp_rate, 4),
        'full_win_rate': round(full_win_rate, 4)
    }

def get_notable_teams_stats(expanded_game_data_df):
    pick_games_df = expanded_game_data_df[expanded_game_data_df['pick_side'].notna()]
    pick_team_summary = pick_games_df.groupby('pick_team').agg(
        pick_num = ('pick_team', 'size'),
        win_num = ('result', 'sum')
    )
    if pick_team_summary.empty:
        pick_notable_teams_dict = {
            'mpnt_team_name': "", 'mpnt_pick_num': 0, 'mpnt_win_num': 0, 'mpnt_win_rate': 0,
            'mwrt_team_name': "", 'mwrt_pick_num': 0, 'mwrt_win_num': 0, 'mwrt_win_rate': 0,
        }
    else:
        pick_team_summary.reset_index(inplace=True)
        pick_team_summary['win_rate'] = pick_team_summary['win_num'] / pick_team_summary['pick_num']
        mpnt = pick_team_summary.sort_values(by = ['pick_num', 'win_rate'], ascending=False).head(1)
        mwrt = pick_team_summary.sort_values(by = ['win_rate', 'pick_num'], ascending=False).head(1)
        pick_notable_teams_dict = {
            'mpnt_team_name': mpnt['pick_team'].iloc[0],
            'mpnt_pick_num': mpnt['pick_num'].iloc[0],
            'mpnt_win_num': mpnt['win_num'].iloc[0],
            'mpnt_win_rate': round(mpnt['win_rate'].iloc[0], 4),
            'mwrt_team_name': mwrt['pick_team'].iloc[0],
            'mwrt_pick_num': mwrt['pick_num'].iloc[0],
            'mwrt_win_num': mwrt['win_num'].iloc[0],
            'mwrt_win_rate': round(mwrt['win_rate'].iloc[0], 4),
        }

    ban_games_df = expanded_game_data_df[expanded_game_data_df['ban_side'].notna()]
    ban_team_summary = ban_games_df.groupby('ban_against_team').agg(
        ban_num = ('ban_against_team', 'size'),
    )
    if ban_team_summary.empty:
        ban_notable_teams_dict =  {'mbat_team_name': "", 'mbat_ban_num': 0}
    else:
        ban_team_summary.reset_index(inplace=True)
        mbat = ban_team_summary.sort_values(by = ['ban_num'], ascending=False).head(1)
        ban_notable_teams_dict = {
            'mbat_team_name': mbat['ban_against_team'].iloc[0],
            'mbat_ban_num':  mbat['ban_num'].iloc[0],
        }

    notable_teams_dict = {}
    notable_teams_dict.update(pick_notable_teams_dict)
    notable_teams_dict.update(ban_notable_teams_dict)
    return notable_teams_dict

def get_all_stats(num_games, expanded_game_data_df):
    sides_bp_stats = get_sides_bp_stats(expanded_game_data_df[['ban_side', 'pick_side']])
    win_lose_stats = get_win_lose_stats(expanded_game_data_df[['result', 'game_time_sec']])
    derived_stats = get_derived_stats(num_games, sides_bp_stats, win_lose_stats)
    notable_team_stats = get_notable_teams_stats(expanded_game_data_df)
    mbat_ban_ratio = robust_division(notable_team_stats['mbat_ban_num'], derived_stats['full_ban_num'], 0)
    all_stats = {'mbat_ban_ratio': mbat_ban_ratio}
    all_stats.update(sides_bp_stats)
    all_stats.update(win_lose_stats)
    all_stats.update(derived_stats)
    all_stats.update(notable_team_stats)
    return all_stats

def main():
    with open("heroes.json", encoding="utf-8") as f:
        hero_data = json.load(f)
    hero_info_df = pd.DataFrame([{"Name": h["name"], "Hero Code": h.get("hero_id", 0)} for h in hero_data if "name" in h])
    hero_info_df['Name'] = hero_info_df['Name'].apply(_adjust_hero_name)

    print("Loading JSON matches data...")
    with open("mlbb_io_tournament_matches_2025_2026.json", encoding="utf-8") as f:
        data = json.load(f)

    tournaments = data.get("tournaments", [])
    rows = []
    
    for t in tournaments:
        t_code = str(t.get("tournament_id"))
        for m in t.get("matches", []):
            try:
                t1_name = m["team1"]["name"]
                t1_side = "blue"
                t2_name = m["team2"]["name"]
                t2_side = "red"
                
                t1_picks = [p["hero"].lower().strip() for p in m["draft"]["team1"].get("picks", []) if isinstance(p, dict) and "hero" in p]
                t1_bans = [b.lower().strip() for b in m["draft"]["team1"].get("bans", []) if isinstance(b, str)]
                
                t2_picks = [p["hero"].lower().strip() for p in m["draft"]["team2"].get("picks", []) if isinstance(p, dict) and "hero" in p]
                t2_bans = [b.lower().strip() for b in m["draft"]["team2"].get("bans", []) if isinstance(b, str)]
                
                winner_side = m["winner"]["side"]
                t1_result = 1 if winner_side == "team1" else 0
                t2_result = 1 if winner_side == "team2" else 0
                
                length_str = m.get("length", "00:00")
                if not length_str: length_str = "00:00"
                parts = length_str.split(":")
                game_time_sec = 0
                if len(parts) == 2:
                    game_time_sec = int(parts[0]) * 60 + int(parts[1])
                elif len(parts) == 3:
                    game_time_sec = int(parts[0])*3600 + int(parts[1])*60 + int(parts[2])
                
                rows.append({
                    "tournament_code": t_code,
                    "date": m.get("date"),
                    "t1_name": t1_name,
                    "t1_side": t1_side,
                    "t1_bans": t1_bans,
                    "t1_picks": t1_picks,
                    "t1_result": t1_result,
                    "t2_name": t2_name,
                    "t2_side": t2_side,
                    "t2_bans": t2_bans,
                    "t2_picks": t2_picks,
                    "t2_result": t2_result,
                    "game_time_sec": game_time_sec
                })
            except Exception as e:
                continue

    filtered_game_data_df = pd.DataFrame(rows)
    print(f"Total valid matches extracted from JSON: {len(filtered_game_data_df)}")
    
    if filtered_game_data_df.shape[0] == 0:
        print("Filtration rule leads to no game data, please reset them.")
        return

    num_games = filtered_game_data_df.shape[0]
    stats_dict_list = []
    
    for i, row in hero_info_df.iterrows():
        hero_code = row['Hero Code']
        hero_name = row['Name']
        if i % 20 == 0:
            print(f"Processing Hero {i+1}/{len(hero_info_df)}: {hero_name}")

        temp_game_data_df = filtered_game_data_df.copy(deep=True)
        temp_game_data_df[['ban_side', 'ban_against_team', 'pick_side', 'pick_team', 'result']] = temp_game_data_df.apply(
            lambda r: check_ban_pick_result(hero_name,
                r['t1_name'], r['t1_side'], r['t1_bans'], r['t1_picks'], r['t1_result'],
                r['t2_name'], r['t2_side'], r['t2_bans'], r['t2_picks'], r['t2_result'],
            ),
            axis=1, result_type='expand'
        )

        all_stats = get_all_stats(num_games, temp_game_data_df)
        final_dict = {"hero_name": hero_name, "num_games": num_games}
        final_dict.update(all_stats)
        stats_dict_list.append(final_dict)

    full_stats_dict = {}
    for key in stats_dict_list[0].keys():
        full_stats_dict[key] = [d[key] for d in stats_dict_list]

    full_stats_df = pd.DataFrame(full_stats_dict)
    full_stats_df.sort_values(by = ['full_bp_rate', 'full_ban_rate', 'full_win_rate'], ascending=False, inplace=True)
    full_stats_df = full_stats_df[[
        'hero_name', 'num_games',
        'blue_ban_num', 'red_ban_num', 'full_ban_num', 'full_ban_rate', 'blue_ban_ratio', 'red_ban_ratio',
        'mbat_team_name', 'mbat_ban_num', 'mbat_ban_ratio',
        'blue_pick_num', 'blue_pick_rate',
        'red_pick_num', 'red_pick_rate',
        'full_pick_num', 'full_pick_rate',
        'mpnt_team_name', 'mpnt_pick_num', 'mpnt_win_num', 'mpnt_win_rate',
        'full_bp_num', 'full_bp_rate',
        'full_win_num', 'full_lose_num', 'full_win_rate',
        'full_win_avg_game_time_sec', 'full_lose_avg_game_time_sec',
        'mwrt_team_name', 'mwrt_pick_num', 'mwrt_win_num', 'mwrt_win_rate',
    ]]

    analysis_result_name = "JSON_parsed_hero_bpw_table.csv"
    full_stats_df.to_csv(analysis_result_name, index=False)
    print(f"\nAnalysis results saved as '{analysis_result_name}'")

if __name__ == "__main__":
    main()
