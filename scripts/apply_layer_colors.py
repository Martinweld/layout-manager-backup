"""Apply a list of default layer colours to zone database(s).

Usage:
  python scripts/apply_layer_colors.py         # applies to all .db files in cwd
  python scripts/apply_layer_colors.py --db path/to/project.zones.db
"""
import os
import argparse
from managers.zone_manager import ZoneManager

COLORS = [
    "#4CAF50",  # Green
    "#2196F3",  # Blue
    "#9C27B0",  # Purple
    "#00BCD4",  # Cyan
    "#009688",  # Teal
    "#3F51B5",  # Indigo
    "#673AB7",  # Deep Purple
    "#E91E63",  # Pink
    "#AB47BC",  # Magenta
    "#D32F2F",  # Red
    "#FF5722",  # Orange
    "#FFC107",  # Amber
    "#FBC02D",  # Gold
    "#CDDC39",  # Lime
    "#8BC34A",  # Light Green
    "#2E7D32",  # Dark Green
    "#00A86B",  # Emerald
    "#1976D2",  # Sky Blue
    "#1E88E5",  # Royal Blue
    "#0D47A1",  # Navy
    "#B39DDB",  # Lavender
    "#7E57C2",  # Violet
    "#FF8A65",  # Coral
    "#F06292",  # Salmon
    "#795548",  # Brown
    "#5D4037",  # Maroon
    "#455A64",  # Slate
    "#607D8B",  # Blue-Grey
    "#4DB6AC",  # Aquamarine
    "#FFB300",  # Yellow-Gold
]


def find_db_files(paths=None):
    if paths:
        return paths
    files = [f for f in os.listdir('.') if f.endswith('.db') or f.endswith('.zones.db')]
    return files


def apply_colors_to_db(db_path, colors):
    print(f"Applying colors to: {db_path}")
    zm = ZoneManager(db_path=db_path)
    updated = zm.set_default_layer_colors(colors)
    print(f"Updated {updated} layers in {db_path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', action='append', help='Path to a zones DB file (can be given multiple times)')
    args = parser.parse_args()

    dbs = find_db_files(args.db)
    if not dbs:
        print('No DB files found in current directory.')
        return

    for db in dbs:
        apply_colors_to_db(os.path.abspath(db), COLORS)


if __name__ == '__main__':
    main()
