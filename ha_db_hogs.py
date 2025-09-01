#!/usr/bin/env python3

"""
HA DB Hogs - Home Assistant Database Usage Analyzer
---------------------------------------------------
Analyzes Home Assistant's history database to find high-update entities
and suggest which to exclude from the recorder DB or include in InfluxDB.

Features:
- SQLite & MariaDB support
- Threshold-based classification
- Attribute size analysis
- Comparison against history file
- Recorder.yaml exclude list
- Influxdb.yaml include list

Author: richardoriginal
License: MIT
"""

import argparse
import os
import sys
import sqlite3
import json
import yaml
import mysql.connector
from datetime import datetime


def load_config(config_path):
    """Load YAML config file."""
    with open(config_path, "r") as f:
        return yaml.safe_load(f)


def connect_sqlite(path):
    """Connect to SQLite DB."""
    if not os.path.exists(path):
        print(f"❌ SQLite DB not found: {path}")
        sys.exit(1)
    return sqlite3.connect(path)


def connect_mariadb(cfg):
    """Connect to MariaDB."""
    try:
        return mysql.connector.connect(
            host=cfg.get("mariadb_host"),
            user=cfg.get("mariadb_user"),
            password=cfg.get("mariadb_password"),
            database=cfg.get("mariadb_database"),
        )
    except mysql.connector.Error as e:
        print(f"❌ MariaDB connection error: {e}")
        sys.exit(1)


def get_entity_stats(conn, limit):
    """Fetch top entities by update count & attribute size."""
    query = """
    SELECT sm.entity_id,
           COUNT(s.state_id) as cnt,
           ROUND(COUNT(s.state_id) / ((julianday('now') - julianday(MIN(s.last_updated))) * 24), 2) as upd_per_hr,
           ROUND(AVG(LENGTH(sa.shared_attrs_json))/1024, 2) as attr_kb
    FROM states s
    JOIN states_meta sm ON s.metadata_id = sm.metadata_id
    LEFT JOIN state_attributes sa ON s.attributes_id = sa.attributes_id
    GROUP BY sm.entity_id
    HAVING cnt > 0
    ORDER BY cnt DESC
    LIMIT ?
    """
    cur = conn.cursor()
    cur.execute(query, (limit,))
    return cur.fetchall()


def classify_entities(entities, cfg):
    """Classify entities into influxdb / exclude based on thresholds."""
    results = []
    for eid, cnt, upd_per_hr, attr_kb in entities:
        if eid is None:
            continue
        reason = ""
        category = ""
        if upd_per_hr >= cfg["thresholds"]["influxdb_updates_per_hour"]:
            category = "influxdb"
            if cfg["output"].get("show_reason", False):
                reason = f"↑ Updates/hr {upd_per_hr} ≥ {cfg['thresholds']['influxdb_updates_per_hour']}"
        elif upd_per_hr <= cfg["thresholds"]["exclude_updates_per_hour"]:
            category = "exclude"
            if cfg["output"].get("show_reason", False):
                reason = f"↓ Updates/hr {upd_per_hr} ≤ {cfg['thresholds']['exclude_updates_per_hour']}"
        results.append({
            "entity_id": eid,
            "count": cnt,
            "upd_per_hr": upd_per_hr,
            "attr_kb": attr_kb,
            "category": category,
            "reason": reason
        })
    return results


def compare_with_history(results, history_file):
    """Compare current results with previous run and return changes."""
    changes = []
    if os.path.exists(history_file):
        with open(history_file, "r") as f:
            old_results = json.load(f)
        old_map = {r["entity_id"]: r for r in old_results}
        for r in results:
            old = old_map.get(r["entity_id"])
            if not old or old["category"] != r["category"]:
                changes.append(r)
    return changes


def save_history(results, history_file):
    """Save current results to history file."""
    with open(history_file, "w") as f:
        json.dump(results, f, indent=2)


def print_results(results):
    """Pretty print results table."""
    print(f"{'Entity ID':<55} {'Count':>8} {'Upd/hr':>8} {'AttrKB':>8} {'Category':>10} {'Reason':>20}")
    print("-" * 110)
    for r in results:
        print(f"{r['entity_id']:<55} {r['count']:>8} {r['upd_per_hr']:>8} {r['attr_kb']:>8} {r['category'] or '-':>10} {r['reason']}")


def print_yaml_lists(results):
    """Generate recorder.yaml exclude and influxdb.yaml include lists."""
    exclude_list = [r["entity_id"] for r in results if r["category"] == "exclude"]
    influx_list = [r["entity_id"] for r in results if r["category"] == "influxdb"]

    print("\n# --- recorder.yaml exclude list ---")
    print("exclude:\n  entities:")
    for eid in exclude_list:
        print(f"  - {eid}")

    print("\n# --- influxdb.yaml include list ---")
    print("include:\n  entities:")
    for eid in influx_list:
        print(f"  - {eid}")


def main():
    parser = argparse.ArgumentParser(description="Home Assistant DB Hog Analyzer")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)

    # Connect DB
    if cfg["db_type"] == "sqlite":
        conn = connect_sqlite(cfg["sqlite_path"])
    elif cfg["db_type"] == "mariadb":
        conn = connect_mariadb(cfg)
    else:
        print("❌ Unsupported db_type in config")
        sys.exit(1)

    # Get stats
    entities = get_entity_stats(conn, cfg["limit"])
    results = classify_entities(entities, cfg)

    # Compare if enabled
    if cfg.get("compare_with_history", False):
        changes = compare_with_history(results, cfg["history_file"])
        if changes:
            print("🔄 Changes since last run:")
            print_results(changes)
        else:
            print("✅ No changes since last run.")

    # Always print full results
    print("\n📊 Top Entities by Updates & Attribute Size:")
    print_results(results)

    # YAML lists
    print_yaml_lists(results)

    # Save history
    save_history(results, cfg["history_file"])


if __name__ == "__main__":
    main()
