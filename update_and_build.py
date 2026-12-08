#!/usr/bin/env python3
"""
Vietlott 5/35, 6/45, 6/55 Data Updater & TradingView-Style Prediction Terminal Builder.

Fetches historical Vietlott draw results from vietvudanh/vietlott-data (with local JSONL
fallback), strictly validates every draw against official game rules, persists cleaned
JSONL files, and builds a self-contained zero-dependency HTML terminal:
`vietlott_trading_predictor.html`.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
GITHUB_RAW_BASE = "https://raw.githubusercontent.com/vietvudanh/vietlott-data/main/data"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

GAME_SPECS: dict[str, dict[str, Any]] = {
    "535": {
        "name": "Lotto 5/35",
        "remote_file": "power535.jsonl",
        "local_file": "lotto535.jsonl",
        "main_count": 5,
        "main_max": 35,
        "special_max": 12,
        "special_can_equal_main": True,
    },
    "645": {
        "name": "Mega 6/45",
        "remote_file": "power645.jsonl",
        "local_file": "mega645.jsonl",
        "main_count": 6,
        "main_max": 45,
        "special_max": 0,
        "special_can_equal_main": False,
    },
    "655": {
        "name": "Power 6/55",
        "remote_file": "power655.jsonl",
        "local_file": "power655.jsonl",
        "main_count": 6,
        "main_max": 55,
        "special_max": 55,
        "special_can_equal_main": False,
    },
}


def fetch_text_with_retry(url: str, retries: int = 3, timeout: int = 20) -> str:
    """Download UTF-8 text from URL with retry & backoff."""
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8")
        except Exception as exc:  # noqa: BLE001 - network errors vary widely
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * attempt)
    assert last_err is not None
    raise last_err


def parse_sort_key(row: dict[str, Any]) -> tuple[str, int, str]:
    """Chronological sort key by (date, numeric_id, raw_id)."""
    raw_id = str(row["id"]).strip()
    try:
        num_id = int(raw_id)
    except ValueError:
        num_id = 0
    return (str(row["date"]), num_id, raw_id)


def validate_and_clean_rows(raw_lines: list[str], spec: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int]:
    """
    Parse JSONL lines, strictly validate game rules, deduplicate, and sort chronologically.
    Returns (cleaned_rows, dropped_invalid_count, dropped_dup_count).
    """
    main_count: int = spec["main_count"]
    main_max: int = spec["main_max"]
    special_max: int = spec["special_max"]
    special_can_equal: bool = spec["special_can_equal_main"]
    expected_len = main_count + (1 if special_max > 0 else 0)

    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    dropped_invalid = 0
    total_parsed = 0

    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        total_parsed += 1
        try:
            obj = json.loads(stripped)
            date_str = str(obj.get("date", "")).strip()
            draw_id = str(obj.get("id", "")).strip().zfill(5)
            result = obj.get("result")
            if len(date_str) != 10 or date_str[4] != "-" or date_str[7] != "-":
                dropped_invalid += 1
                continue
            if not isinstance(result, list) or len(result) != expected_len:
                dropped_invalid += 1
                continue

            nums = [int(x) for x in result]
            main_nums = nums[:main_count]
            if len(set(main_nums)) != main_count:
                dropped_invalid += 1
                continue
            if any(not (1 <= x <= main_max) for x in main_nums):
                dropped_invalid += 1
                continue

            sorted_main = sorted(main_nums)
            if special_max > 0:
                sp = nums[main_count]
                if not (1 <= sp <= special_max):
                    dropped_invalid += 1
                    continue
                if not special_can_equal and sp in sorted_main:
                    dropped_invalid += 1
                    continue
                clean_result = sorted_main + [sp]
            else:
                clean_result = sorted_main

            cleaned = {
                "date": date_str,
                "id": draw_id,
                "result": clean_result,
            }
            if "page" in obj:
                cleaned["page"] = obj["page"]
            if "process_time" in obj:
                cleaned["process_time"] = obj["process_time"]

            dedup[(date_str, draw_id)] = cleaned
        except (ValueError, TypeError, json.JSONDecodeError):
            dropped_invalid += 1
            continue

    valid_before_dedup = total_parsed - dropped_invalid
    dropped_dup = valid_before_dedup - len(dedup)
    cleaned_rows = sorted(dedup.values(), key=parse_sort_key)
    return cleaned_rows, dropped_invalid, dropped_dup


def sync_all_datasets() -> dict[str, list[list[Any]]]:
    """Fetch, validate, save JSONL files, and return compact dataset dictionary."""
    compact_data: dict[str, list[list[Any]]] = {}

    for key, spec in GAME_SPECS.items():
        local_path = BASE_DIR / spec["local_file"]
        local_lines = local_path.read_text(encoding="utf-8").splitlines() if local_path.exists() else []
        remote_url = f"{GITHUB_RAW_BASE}/{spec['remote_file']}"
        source_label = "remote+local" if local_lines else "remote"
        try:
            raw_text = fetch_text_with_retry(remote_url, retries=3, timeout=20)
            remote_lines = raw_text.splitlines()
            raw_lines = local_lines + remote_lines
        except Exception as exc:  # noqa: BLE001
            if local_lines:
                source_label = f"local fallback ({exc})"
                raw_lines = local_lines
            else:
                raise RuntimeError(
                    f"Failed to download {remote_url} and no local fallback exists at {local_path}: {exc}"
                ) from exc

        rows, dropped_invalid, dropped_dup = validate_and_clean_rows(raw_lines, spec)
        if not rows:
            raise RuntimeError(f"Dataset for {spec['name']} is empty after validation.")

        # Persist cleaned JSONL locally
        with local_path.open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

        compact_data[key] = [[r["date"], r["id"], r["result"]] for r in rows]
        print(
            f"[{key}] {spec['name']:10s} | source={source_label} | "
            f"valid={len(rows):4d} | dropped_invalid={dropped_invalid} | dedup={dropped_dup} | "
            f"range={rows[0]['date']} (#{rows[0]['id']}) -> {rows[-1]['date']} (#{rows[-1]['id']})"
        )

    return compact_data


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>VIETLOTT QUANT TERMINAL • 5/35 • 6/45 • 6/55</title>
<style>
  :root {
    --bg-canvas: #0b0e11;
    --bg-panel: #131722;
    --bg-card: #1a1f2e;
    --bg-elev: #1e2536;
    --bg-hover: #252d42;
    --border: #242b3d;
    --border-bright: #333e59;
    --text-primary: #e6ebf5;
    --text-secondary: #8c96ad;
    --text-muted: #5d677e;
    --bull: #26a69a;
    --bull-bright: #00c087;
    --bull-bg: rgba(38, 166, 154, 0.14);
    --bear: #ef5350;
    --bear-bright: #f6465d;
    --bear-bg: rgba(239, 83, 80, 0.14);
    --gold: #f0b90b;
    --gold-bg: rgba(240, 185, 11, 0.14);
    --blue: #2962ff;
    --blue-bg: rgba(41, 98, 255, 0.16);
    --cyan: #00bcd4;
    --amber: #ffb74d;
    --purple: #ab47bc;
    --font-sans: 'Inter', 'Segoe UI', system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
    --font-mono: 'JetBrains Mono', 'Cascadia Mono', 'SFMono-Regular', 'Consolas', monospace;
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }

  html, body {
    background: var(--bg-canvas);
    color: var(--text-primary);
    font-family: var(--font-sans);
    font-size: 13px;
    line-height: 1.4;
    -webkit-font-smoothing: antialiased;
    overflow-x: hidden;
  }

  .mono {
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
  }

  /* Scrollbar */
  ::-webkit-scrollbar { width: 7px; height: 7px; }
  ::-webkit-scrollbar-track { background: var(--bg-canvas); }
  ::-webkit-scrollbar-thumb { background: #2c344a; border-radius: 4px; }
  ::-webkit-scrollbar-thumb:hover { background: #3d4866; }

  /* 1. Top Multi-Market Ticker Tape */
  .ticker-tape {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    background: #0e121a;
    border-bottom: 1px solid var(--border);
    min-height: 38px;
  }

  .ticker-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 6px 12px;
    border-right: 1px solid var(--border);
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease;
    position: relative;
    overflow: hidden;
  }
  .ticker-item:last-child { border-right: none; }
  .ticker-item:hover { background: var(--bg-card); }
  .ticker-item.active {
    background: linear-gradient(180deg, rgba(41,98,255,0.14) 0%, rgba(19,23,34,0.9) 100%);
  }
  .ticker-item.active::after {
    content: "";
    position: absolute;
    left: 0; right: 0; bottom: 0; height: 2px;
    background: var(--gold);
  }

  .ticker-left {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .ticker-sym {
    font-family: var(--font-mono);
    font-weight: 700;
    font-size: 11px;
    padding: 2px 6px;
    border-radius: 4px;
    background: var(--bg-elev);
    border: 1px solid var(--border-bright);
    color: var(--gold);
    white-space: nowrap;
  }
  .ticker-item.active .ticker-sym {
    background: var(--blue);
    border-color: var(--blue);
    color: #fff;
  }
  .ticker-draw {
    font-size: 11px;
    color: var(--text-secondary);
    white-space: nowrap;
  }
  .ticker-balls {
    display: flex;
    align-items: center;
    gap: 3px;
    flex-wrap: nowrap;
    overflow: hidden;
  }
  .mini-ball {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    font-family: var(--font-mono);
    font-size: 10px;
    font-weight: 700;
    background: #1f273b;
    border: 1px solid #35415e;
    color: var(--text-primary);
    flex-shrink: 0;
  }
  .mini-ball.sp {
    background: var(--gold-bg);
    border-color: var(--gold);
    color: var(--gold);
  }
  .ticker-right {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 1px;
    flex-shrink: 0;
  }
  .ticker-sum-row {
    display: flex;
    align-items: center;
    gap: 6px;
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 700;
  }
  .ticker-pred-preview {
    font-family: var(--font-mono);
    font-size: 10px;
    color: var(--text-secondary);
    white-space: nowrap;
  }
  .ticker-pred-preview span { color: var(--gold); font-weight: 600; }

  .up { color: var(--bull-bright); }
  .down { color: var(--bear-bright); }
  .neutral { color: var(--text-secondary); }

  /* 2. Toolbar */
  .toolbar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding: 6px 12px;
    background: var(--bg-panel);
    border-bottom: 1px solid var(--border);
  }

  .tb-group {
    display: flex;
    align-items: center;
    gap: 4px;
    padding-right: 10px;
    border-right: 1px solid var(--border);
  }
  .tb-group:last-child { border-right: none; padding-right: 0; }

  .game-tabs {
    display: flex;
    gap: 4px;
  }
  .btn-tab {
    background: transparent;
    border: 1px solid var(--border);
    color: var(--text-secondary);
    padding: 5px 10px;
    border-radius: 5px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.3px;
    cursor: pointer;
    transition: all 0.14s ease;
  }
  .btn-tab:hover { background: var(--bg-card); color: var(--text-primary); }
  .btn-tab.active {
    background: var(--blue);
    border-color: var(--blue);
    color: #fff;
    box-shadow: 0 0 12px rgba(41, 98, 255, 0.35);
  }

  .symbol-badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 9px;
    background: var(--bg-card);
    border: 1px solid var(--border-bright);
    border-radius: 5px;
    font-weight: 700;
    font-size: 12px;
  }
  .symbol-badge .dot {
    width: 8px; height: 8px; border-radius: 50%;
    background: var(--bull-bright);
    box-shadow: 0 0 6px var(--bull-bright);
  }
  .symbol-badge.ball-mode .dot {
    background: var(--gold);
    box-shadow: 0 0 6px var(--gold);
  }

  .btn-back-idx {
    display: none;
    background: var(--gold-bg);
    border: 1px solid var(--gold);
    color: var(--gold);
    padding: 4px 8px;
    border-radius: 5px;
    font-size: 11px;
    font-weight: 700;
    cursor: pointer;
  }
  .btn-back-idx.visible { display: inline-flex; align-items: center; gap: 4px; }
  .btn-back-idx:hover { background: rgba(240, 185, 11, 0.25); }

  .tb-label {
    font-size: 10px;
    text-transform: uppercase;
    color: var(--text-muted);
    letter-spacing: 0.5px;
    margin-right: 2px;
  }

  .btn-pill {
    background: transparent;
    border: 1px solid transparent;
    color: var(--text-secondary);
    padding: 4px 7px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.12s ease;
    white-space: nowrap;
  }
  .btn-pill:hover { background: var(--bg-hover); color: var(--text-primary); }
  .btn-pill.active {
    background: var(--blue-bg);
    border-color: rgba(41, 98, 255, 0.5);
    color: #70a5ff;
  }
  .btn-pill.ind-active {
    background: var(--bull-bg);
    border-color: rgba(38, 166, 154, 0.5);
    color: var(--bull-bright);
  }

  /* 3. Main Terminal Layout */
  .terminal-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 396px;
    gap: 8px;
    padding: 8px;
    align-items: start;
  }

  .left-column {
    display: flex;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
  }

  /* Chart Card */
  .chart-card {
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 6px;
    position: relative;
    overflow: hidden;
  }

  .chart-wrap {
    position: relative;
    width: 100%;
    height: 520px;
    user-select: none;
    cursor: crosshair;
    touch-action: pan-y;
  }
  .chart-wrap.grabbing { cursor: grabbing; }

  #mainChart {
    display: block;
    width: 100%;
    height: 100%;
  }

  .chart-hud {
    position: absolute;
    top: 8px;
    left: 10px;
    right: 78px;
    pointer-events: none;
    display: flex;
    flex-direction: column;
    gap: 3px;
    z-index: 3;
  }
  .hud-row {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    font-size: 11px;
    background: rgba(11, 14, 17, 0.72);
    backdrop-filter: blur(4px);
    padding: 3px 8px;
    border-radius: 4px;
    border: 1px solid rgba(36, 43, 61, 0.75);
    width: fit-content;
    max-width: 100%;
  }
  .hud-kv { display: inline-flex; align-items: center; gap: 3px; }
  .hud-k { color: var(--text-muted); }
  .hud-v { font-family: var(--font-mono); font-weight: 600; }

  .chart-help-chip {
    position: absolute;
    bottom: 28px;
    left: 10px;
    pointer-events: none;
    font-size: 10px;
    color: var(--text-muted);
    background: rgba(11, 14, 17, 0.65);
    padding: 2px 7px;
    border-radius: 3px;
  }

  /* 4. Right Sidebar */
  .sidebar {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .panel-box {
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px 12px;
  }

  .panel-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
    padding-bottom: 6px;
    border-bottom: 1px solid var(--border);
  }
  .panel-title {
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.4px;
    text-transform: uppercase;
    color: var(--text-primary);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .badge-live {
    font-size: 9px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 3px;
    background: var(--bull-bg);
    color: var(--bull-bright);
    border: 1px solid rgba(0, 192, 135, 0.35);
  }

  /* Next Draw Banner */
  .next-draw-banner {
    background: linear-gradient(135deg, #171e2e 0%, #111622 100%);
    border: 1px solid var(--border-bright);
    border-radius: 6px;
    padding: 9px 11px;
    margin-bottom: 9px;
  }
  .nd-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .nd-id {
    font-family: var(--font-mono);
    font-size: 14px;
    font-weight: 800;
    color: var(--gold);
  }
  .nd-schedule {
    font-size: 11px;
    font-weight: 600;
    color: var(--text-primary);
  }
  .nd-sub {
    margin-top: 3px;
    font-size: 11px;
    color: var(--text-secondary);
    display: flex;
    justify-content: space-between;
    gap: 6px;
    flex-wrap: wrap;
  }

  /* Strategy Tabs */
  .strategy-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 4px;
    margin-bottom: 9px;
  }
  .btn-strat {
    background: var(--bg-card);
    border: 1px solid var(--border);
    color: var(--text-secondary);
    padding: 6px 8px;
    border-radius: 5px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    text-align: left;
    transition: all 0.14s ease;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .btn-strat small {
    font-size: 9px;
    font-weight: 400;
    color: var(--text-muted);
  }
  .btn-strat:hover { background: var(--bg-hover); color: var(--text-primary); }
  .btn-strat.active {
    background: var(--blue-bg);
    border-color: var(--blue);
    color: #fff;
  }
  .btn-strat.active small { color: #a7c4ff; }

  /* Target Band Selector */
  .band-bar {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 4px;
    margin-bottom: 9px;
  }
  .btn-band {
    background: var(--bg-canvas);
    border: 1px solid var(--border);
    color: var(--text-secondary);
    padding: 4px 5px;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 700;
    cursor: pointer;
    text-align: center;
    transition: all 0.12s ease;
    white-space: nowrap;
  }
  .btn-band:hover { border-color: var(--border-bright); color: var(--text-primary); }
  .btn-band.active {
    background: var(--gold-bg);
    border-color: var(--gold);
    color: var(--gold);
  }

  .sc-pill {
    font-family: var(--font-mono);
    font-size: 9px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 3px;
    letter-spacing: 0.2px;
  }
  .sc-breakout { background: rgba(0, 192, 135, 0.18); color: var(--bull-bright); border: 1px solid rgba(0, 192, 135, 0.35); }
  .sc-up { background: rgba(0, 188, 212, 0.16); color: var(--cyan); border: 1px solid rgba(0, 188, 212, 0.32); }
  .sc-mid { background: rgba(41, 98, 255, 0.16); color: #70a5ff; border: 1px solid rgba(41, 98, 255, 0.32); }
  .sc-down { background: rgba(255, 183, 77, 0.16); color: var(--amber); border: 1px solid rgba(255, 183, 77, 0.32); }
  .sc-bottom { background: rgba(246, 70, 93, 0.18); color: var(--bear-bright); border: 1px solid rgba(246, 70, 93, 0.35); }
  .sc-free { background: rgba(171, 71, 188, 0.18); color: #d88ce5; border: 1px solid rgba(171, 71, 188, 0.35); }

  /* Action buttons */
  .pred-actions {
    display: flex;
    gap: 6px;
    margin-bottom: 9px;
  }
  .btn-action {
    flex: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    padding: 7px 10px;
    border-radius: 5px;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    border: 1px solid transparent;
    transition: all 0.14s ease;
  }
  .btn-primary {
    background: var(--bull);
    color: #071312;
  }
  .btn-primary:hover { background: var(--bull-bright); }
  .btn-secondary {
    background: var(--bg-card);
    border-color: var(--border-bright);
    color: var(--text-primary);
  }
  .btn-secondary:hover { background: var(--bg-hover); }

  /* Collapsible Advanced Settings */
  .adv-settings {
    background: var(--bg-canvas);
    border: 1px solid var(--border);
    border-radius: 6px;
    margin-bottom: 9px;
  }
  .adv-settings > summary {
    list-style: none;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 7px 10px;
    font-size: 11px;
    font-weight: 600;
    color: var(--text-secondary);
    cursor: pointer;
    user-select: none;
  }
  .adv-settings > summary::-webkit-details-marker { display: none; }
  .adv-settings > summary:hover { color: var(--text-primary); }
  .adv-summary-val {
    font-family: var(--font-mono);
    font-size: 10px;
    color: var(--gold);
  }
  .adv-settings[open] > summary {
    border-bottom: 1px solid var(--border);
    color: var(--text-primary);
  }
  .adv-body {
    padding: 8px;
  }
  .adv-body .band-bar { margin-bottom: 0; }

  /* Predicted Sets */
  .pred-sets-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .pred-card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 9px;
    cursor: pointer;
    transition: all 0.15s ease;
  }
  .pred-card.hero-pick {
    border-color: rgba(0, 192, 135, 0.45);
    background: linear-gradient(135deg, rgba(0, 192, 135, 0.10) 0%, rgba(26, 31, 46, 0.96) 100%);
    padding: 10px 10px;
  }
  .pred-card.hero-pick .ball {
    width: 31px;
    height: 31px;
    font-size: 13px;
  }
  .pred-card:hover { border-color: var(--border-bright); background: var(--bg-elev); }
  .pred-card.selected {
    border-color: var(--gold);
    background: linear-gradient(90deg, rgba(240, 185, 11, 0.12) 0%, rgba(26, 31, 46, 0.95) 100%);
    box-shadow: 0 0 0 1px rgba(240, 185, 11, 0.25);
  }
  .btn-copy-one {
    background: transparent;
    border: 1px solid var(--border-bright);
    color: var(--text-secondary);
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 10px;
    cursor: pointer;
    line-height: 1.3;
  }
  .btn-copy-one:hover {
    background: var(--bg-hover);
    color: var(--text-primary);
    border-color: var(--gold);
  }
  .pred-card.flash {
    animation: cardFlash 0.35s ease;
  }
  @keyframes cardFlash {
    0% { transform: scale(0.985); border-color: var(--bull-bright); }
    100% { transform: scale(1); }
  }

  .pred-card-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 6px;
  }
  .pred-label {
    font-size: 11px;
    font-weight: 700;
    color: var(--text-secondary);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .pred-card.selected .pred-label { color: var(--gold); }
  .pred-score-pill {
    font-family: var(--font-mono);
    font-size: 10px;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 3px;
    background: var(--bull-bg);
    color: var(--bull-bright);
  }

  .balls-row {
    display: flex;
    align-items: center;
    gap: 5px;
    flex-wrap: wrap;
    margin-bottom: 6px;
  }
  .ball {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    border-radius: 50%;
    font-family: var(--font-mono);
    font-size: 12px;
    font-weight: 800;
    background: radial-gradient(circle at 32% 28%, #34415e, #182032);
    border: 1px solid #435275;
    color: #fff;
    box-shadow: inset 0 1px 2px rgba(255,255,255,0.12), 0 1px 3px rgba(0,0,0,0.4);
  }
  .ball.sp {
    background: radial-gradient(circle at 32% 28%, #ffd24c, #b57e00);
    border-color: #ffe07d;
    color: #141002;
  }
  .ball.pw {
    background: radial-gradient(circle at 32% 28%, #ff6b6b, #b71c1c);
    border-color: #ff9e9e;
    color: #fff;
  }
  .ball-sep {
    color: var(--text-muted);
    font-weight: 700;
    font-size: 11px;
    margin: 0 1px;
  }

  .pred-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    font-size: 10px;
    color: var(--text-secondary);
    font-family: var(--font-mono);
    flex-wrap: wrap;
  }
  .bb-tag {
    padding: 1px 5px;
    border-radius: 3px;
    font-size: 9px;
    font-weight: 700;
  }
  .bb-in { background: var(--bull-bg); color: var(--bull-bright); }
  .bb-hi { background: var(--gold-bg); color: var(--gold); }
  .bb-lo { background: var(--blue-bg); color: #70a5ff; }

  /* Technical Gauge */
  .gauge-wrap {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .gauge-svg {
    width: 132px;
    height: 76px;
    flex-shrink: 0;
  }
  .gauge-info {
    flex: 1;
    min-width: 0;
  }
  .gauge-verdict {
    font-size: 12px;
    font-weight: 800;
    margin-bottom: 3px;
  }
  .gauge-stats {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 4px;
    margin-top: 5px;
  }
  .gs-box {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 3px 5px;
    text-align: center;
  }
  .gs-box span { display: block; font-size: 9px; color: var(--text-muted); }
  .gs-box strong { font-family: var(--font-mono); font-size: 11px; }

  /* Quick Watchlist */
  .watchlist-grid {
    display: flex;
    flex-direction: column;
    gap: 3px;
    max-height: 240px;
    overflow-y: auto;
  }
  .wl-row {
    display: grid;
    grid-template-columns: 58px 1fr 42px 42px 72px;
    align-items: center;
    gap: 6px;
    padding: 5px 6px;
    border-radius: 4px;
    background: var(--bg-card);
    border: 1px solid transparent;
    cursor: pointer;
    font-size: 11px;
    transition: all 0.12s ease;
  }
  .wl-row:hover { background: var(--bg-hover); border-color: var(--border-bright); }
  .wl-row.active-ticker { border-color: var(--blue); background: var(--blue-bg); }
  .wl-row.in-pred { border-left: 3px solid var(--gold); }
  .wl-header {
    display: grid;
    grid-template-columns: 58px 1fr 42px 42px 72px;
    gap: 6px;
    padding: 2px 6px 4px;
    font-size: 10px;
    color: var(--text-muted);
    text-transform: uppercase;
  }
  .sig-pill {
    font-size: 9px;
    font-weight: 700;
    padding: 2px 5px;
    border-radius: 3px;
    text-align: center;
    white-space: nowrap;
  }
  .sig-buy { background: var(--bull-bg); color: var(--bull-bright); }
  .sig-os { background: var(--gold-bg); color: var(--gold); }
  .sig-sell { background: var(--bear-bg); color: var(--bear-bright); }
  .sig-neu { background: rgba(140, 150, 173, 0.14); color: var(--text-secondary); }

  /* Disclaimer */
  .disclaimer-box {
    background: rgba(240, 185, 11, 0.08);
    border: 1px solid rgba(240, 185, 11, 0.35);
    border-radius: 6px;
    padding: 9px 11px;
    font-size: 11px;
    line-height: 1.45;
    color: #e5d293;
  }
  .disclaimer-box strong { color: var(--gold); }

  /* 5. Lower Analytical Drawer */
  .drawer-card {
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
  }
  .drawer-tabs {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 6px;
    padding: 0 10px;
    background: #0f131c;
    border-bottom: 1px solid var(--border);
  }
  .drawer-tab-list {
    display: flex;
    gap: 2px;
    flex-wrap: wrap;
  }
  .drawer-tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: var(--text-secondary);
    padding: 10px 12px;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.14s ease;
  }
  .drawer-tab:hover { color: var(--text-primary); }
  .drawer-tab.active {
    color: var(--gold);
    border-bottom-color: var(--gold);
  }

  .drawer-body {
    padding: 12px;
  }
  .drawer-pane { display: none; }
  .drawer-pane.active { display: block; }

  /* Filter Bar & Screener Table */
  .filter-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
  }
  .chip-group { display: flex; gap: 5px; flex-wrap: wrap; }
  .chip {
    background: var(--bg-card);
    border: 1px solid var(--border);
    color: var(--text-secondary);
    padding: 4px 9px;
    border-radius: 14px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
  }
  .chip:hover { border-color: var(--border-bright); color: var(--text-primary); }
  .chip.active {
    background: var(--blue-bg);
    border-color: var(--blue);
    color: #fff;
  }

  .search-input {
    background: var(--bg-canvas);
    border: 1px solid var(--border-bright);
    color: var(--text-primary);
    padding: 5px 10px;
    border-radius: 5px;
    font-size: 12px;
    outline: none;
    min-width: 190px;
  }
  .search-input:focus { border-color: var(--blue); }

  .table-scroll {
    max-height: 390px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 5px;
  }
  table.data-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
  }
  table.data-table th {
    position: sticky;
    top: 0;
    background: #161b28;
    color: var(--text-secondary);
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.4px;
    padding: 8px 8px;
    text-align: left;
    border-bottom: 1px solid var(--border-bright);
    cursor: pointer;
    user-select: none;
    white-space: nowrap;
    z-index: 2;
  }
  table.data-table th:hover { color: var(--text-primary); }
  table.data-table td {
    padding: 6px 8px;
    border-bottom: 1px solid rgba(36, 43, 61, 0.55);
    vertical-align: middle;
    white-space: nowrap;
  }
  table.data-table tbody tr {
    cursor: pointer;
    transition: background 0.1s ease;
  }
  table.data-table tbody tr:hover { background: var(--bg-hover); }
  table.data-table tbody tr.row-pred { background: rgba(240, 185, 11, 0.06); }
  table.data-table tbody tr.row-active { background: var(--blue-bg); }

  /* Quant Charts Tab */
  .quant-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
  .q-card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px;
  }
  .q-card-title {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    color: var(--text-secondary);
    margin-bottom: 8px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .q-canvas-box {
    width: 100%;
    height: 210px;
    position: relative;
  }
  .q-canvas-box canvas {
    display: block;
    width: 100%;
    height: 100%;
  }

  .dist-bars { display: flex; flex-direction: column; gap: 6px; }
  .dist-row {
    display: grid;
    grid-template-columns: 64px 1fr 64px;
    align-items: center;
    gap: 8px;
    font-size: 11px;
  }
  .dist-track {
    height: 10px;
    background: #10141d;
    border-radius: 5px;
    overflow: hidden;
  }
  .dist-fill {
    height: 100%;
    background: linear-gradient(90deg, var(--blue), var(--cyan));
    border-radius: 5px;
  }
  .pairs-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 6px;
  }
  .pair-chip {
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 6px 8px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-family: var(--font-mono);
    font-size: 11px;
  }

  /* Overview 3 Games Tab */
  .overview-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 10px;
    flex-wrap: wrap;
    gap: 8px;
  }
  .overview-3col {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
  .ov-col {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }
  .ov-col-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-bottom: 6px;
    border-bottom: 1px solid var(--border);
  }
  .ov-set {
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 6px 8px;
  }

  /* Toast */
  .toast {
    position: fixed;
    bottom: 18px;
    right: 18px;
    background: #1c2436;
    border: 1px solid var(--bull);
    color: #fff;
    padding: 9px 14px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 600;
    box-shadow: 0 8px 24px rgba(0,0,0,0.55);
    opacity: 0;
    transform: translateY(10px);
    pointer-events: none;
    transition: all 0.2s ease;
    z-index: 99;
  }
  .toast.show { opacity: 1; transform: translateY(0); }

  /* Backtest & Ticket Ledger Tab */
  .bt-kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
    margin-bottom: 10px;
  }
  .bt-kpi-card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 10px;
  }
  .bt-kpi-card span {
    display: block;
    font-size: 10px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.3px;
    margin-bottom: 2px;
  }
  .bt-kpi-card strong {
    font-family: var(--font-mono);
    font-size: 15px;
    font-weight: 800;
  }
  .bt-kpi-card small {
    display: block;
    font-size: 10px;
    color: var(--text-secondary);
    margin-top: 2px;
  }
  .mini-ball.hit {
    background: var(--bull-bg);
    border-color: var(--bull-bright);
    color: var(--bull-bright);
    box-shadow: 0 0 6px rgba(0, 192, 135, 0.35);
  }
  .bt-pill {
    font-size: 10px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 3px;
    white-space: nowrap;
  }
  .bt-win { background: var(--bull-bg); color: var(--bull-bright); border: 1px solid rgba(0, 192, 135, 0.35); }
  .bt-wait { background: var(--gold-bg); color: var(--gold); border: 1px solid rgba(240, 185, 11, 0.35); }
  .bt-loss { background: rgba(140, 150, 173, 0.14); color: var(--text-secondary); }
  .bt-section-title {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    color: var(--text-secondary);
    margin: 12px 0 6px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .bt-add-box {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 6px;
    margin-bottom: 10px;
  }
  .bt-add-box > summary {
    list-style: none;
    padding: 7px 10px;
    font-size: 11px;
    font-weight: 700;
    color: var(--gold);
    cursor: pointer;
    user-select: none;
  }
  .bt-add-box > summary::-webkit-details-marker { display: none; }
  .bt-add-form {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    padding: 8px 10px 10px;
    border-top: 1px solid var(--border);
    align-items: center;
  }
  .bt-input, .bt-select {
    background: var(--bg-canvas);
    border: 1px solid var(--border-bright);
    color: var(--text-primary);
    padding: 5px 8px;
    border-radius: 4px;
    font-size: 11px;
    font-family: var(--font-mono);
    outline: none;
  }
  .bt-input:focus, .bt-select:focus { border-color: var(--blue); }

  /* Responsive */
  @media (max-width: 1160px) {
    .terminal-grid { grid-template-columns: 1fr; }
    .ticker-tape { grid-template-columns: 1fr; }
    .ticker-item { border-right: none; border-bottom: 1px solid var(--border); }
    .overview-3col { grid-template-columns: 1fr; }
    .quant-grid { grid-template-columns: 1fr; }
    .bt-kpi-grid { grid-template-columns: repeat(2, 1fr); }
  }
  @media (max-width: 720px) {
    .toolbar {
      flex-wrap: nowrap;
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
      scrollbar-width: none;
      padding: 6px 8px;
    }
    .toolbar::-webkit-scrollbar { display: none; }
    .tb-group { flex-shrink: 0; }
    .terminal-grid { padding: 6px; gap: 6px; }
    .ticker-item { padding: 6px 8px; }
    .chart-wrap { height: 350px; }
    .chart-help-chip { display: none; }
    .table-scroll { -webkit-overflow-scrolling: touch; }
    .pairs-grid { grid-template-columns: repeat(2, 1fr); }
  }
</style>
</head>
<body>

  <!-- 1. Multi-Market Top Ticker Tape -->
  <header class="ticker-tape" id="tickerTape"></header>

  <!-- 2. TradingView-Style Toolbar -->
  <nav class="toolbar">
    <div class="tb-group game-tabs" id="gameTabs">
      <button class="btn-tab active" data-game="535">LOTTO 5/35</button>
      <button class="btn-tab" data-game="645">MEGA 6/45</button>
      <button class="btn-tab" data-game="655">POWER 6/55</button>
    </div>

    <div class="tb-group">
      <div class="symbol-badge" id="symbolBadge">
        <span class="dot"></span>
        <span id="symbolLabel">VL535-IDX • Tổng 5 số</span>
      </div>
      <button class="btn-back-idx" id="btnBackIndex" title="Quay lại biểu đồ chỉ số tổng">← Về Chỉ Số Tổng</button>
    </div>

    <div class="tb-group" id="tfGroup">
      <span class="tb-label">Khung nến:</span>
      <button class="btn-pill active" data-tf="1" title="Mỗi nến = 1 kỳ quay">1 Kỳ</button>
      <button class="btn-pill" data-tf="3" title="Mỗi nến = 3 kỳ quay">3 Kỳ</button>
      <button class="btn-pill" data-tf="5" title="Mỗi nến = 5 kỳ quay">5 Kỳ</button>
      <button class="btn-pill" data-tf="10" title="Mỗi nến = 10 kỳ quay">10 Kỳ</button>
      <button class="btn-pill" data-tf="30" title="Mỗi nến = 30 kỳ quay">30 Kỳ</button>
    </div>

    <div class="tb-group" id="chartTypeGroup">
      <span class="tb-label">Nến:</span>
      <button class="btn-pill active" data-ctype="candle">Nến Nhật</button>
      <button class="btn-pill" data-ctype="ha">Heikin-Ashi</button>
      <button class="btn-pill" data-ctype="area">Vùng</button>
    </div>

    <div class="tb-group" id="indGroup">
      <span class="tb-label">Chỉ báo:</span>
      <button class="btn-pill ind-active" data-ind="ma">MA (7/20/50)</button>
      <button class="btn-pill ind-active" data-ind="bb">Bollinger (20,2)</button>
      <button class="btn-pill ind-active" data-ind="forecast">Vùng Dự Báo</button>
      <button class="btn-pill ind-active" data-ind="signals">Tín Hiệu</button>
    </div>

    <div class="tb-group" id="oscGroup">
      <span class="tb-label">Dao động:</span>
      <button class="btn-pill active" data-osc="rsi">RSI (14)</button>
      <button class="btn-pill" data-osc="macd">MACD (12,26,9)</button>
    </div>

    <div class="tb-group">
      <button class="btn-pill" id="btnZoomIn" title="Phóng to">+</button>
      <button class="btn-pill" id="btnZoomOut" title="Thu nhỏ">−</button>
      <button class="btn-pill" id="btnZoom80">80 kỳ gần nhất</button>
      <button class="btn-pill" id="btnZoomAll">Toàn bộ</button>
      <button class="btn-pill" id="btnSyncNow" title="Tải kỳ quay mới nhất từ GitHub">🔄 Đồng bộ</button>
    </div>
  </nav>

  <!-- 3. Main Terminal Grid -->
  <main class="terminal-grid">
    <!-- Left Column: Multi-Pane Stock Chart + Lower Analytical Drawer -->
    <section class="left-column">
      <div class="chart-card">
        <div class="chart-wrap" id="chartWrap">
          <canvas id="mainChart"></canvas>
          <div class="chart-hud" id="chartHud"></div>
          <div class="chart-help-chip">Cuộn chuột: Zoom • Kéo ngang: Pan • Double-click: Mặc định 80 nến</div>
        </div>
      </div>

      <!-- Lower Analytical Drawer -->
      <div class="drawer-card">
        <div class="drawer-tabs">
          <div class="drawer-tab-list" id="drawerTabList">
            <button class="drawer-tab active" data-dtab="screener">Bảng Điện Tử Số (Screener)</button>
            <button class="drawer-tab" data-dtab="quant">Phân Bố &amp; Cặp Số (Quant Charts)</button>
            <button class="drawer-tab" data-dtab="history">Lịch Sử Kỳ Quay (Market Tape)</button>
            <button class="drawer-tab" data-dtab="overview">Tổng Hợp 3 Đài (5/35 • 6/45 • 6/55)</button>
            <button class="drawer-tab" data-dtab="backtest">Backtest &amp; Vé Đã Mua</button>
          </div>
          <span class="mono" style="font-size:11px;color:var(--text-muted);" id="drawerSummary"></span>
        </div>

        <div class="drawer-body">
          <!-- Tab 1: Screener -->
          <div class="drawer-pane active" id="pane-screener">
            <div class="filter-bar">
              <div class="chip-group" id="screenerChips">
                <button class="chip active" data-filter="all">Tất cả</button>
                <button class="chip" data-filter="main">Số Chính</button>
                <button class="chip" data-filter="special" id="chipSpecial">Số ĐB / Power</button>
                <button class="chip" data-filter="buy">MUA MẠNH (Hot)</button>
                <button class="chip" data-filter="oversold">QUÁ BÁN (Gan)</button>
              </div>
              <input class="search-input" id="screenerSearch" type="text" placeholder="Tìm số (vd: 09, 25, ĐB)..." />
            </div>
            <div class="table-scroll">
              <table class="data-table" id="screenerTable">
                <thead>
                  <tr>
                    <th data-sort="code">Mã Số</th>
                    <th data-sort="price">Chỉ Số Giá</th>
                    <th data-sort="total">Tổng Lần</th>
                    <th data-sort="recent">30K Gần</th>
                    <th data-sort="gap">Độ Gan (Kỳ)</th>
                    <th data-sort="rsi">RSI (14)</th>
                    <th>Xu Hướng 30K</th>
                    <th data-sort="signal">Tín Hiệu KT</th>
                  </tr>
                </thead>
                <tbody id="screenerBody"></tbody>
              </table>
            </div>
          </div>

          <!-- Tab 2: Quant Charts -->
          <div class="drawer-pane" id="pane-quant">
            <div class="quant-grid">
              <div class="q-card">
                <div class="q-card-title">
                  <span>Tần Suất Xuất Hiện Toàn Lịch Sử (Nổi Bật Bộ Chọn)</span>
                  <span class="mono" style="color:var(--gold);" id="qFreqSubtitle"></span>
                </div>
                <div class="q-canvas-box"><canvas id="freqCanvas"></canvas></div>
              </div>
              <div class="q-card">
                <div class="q-card-title">
                  <span>Phân Phối Tổng &amp; Vùng Bollinger ±1σ</span>
                  <span class="mono" style="color:var(--bull-bright);" id="qSumSubtitle"></span>
                </div>
                <div class="q-canvas-box"><canvas id="sumHistCanvas"></canvas></div>
              </div>
              <div class="q-card">
                <div class="q-card-title">
                  <span>Cấu Trúc Chẵn/Lẻ &amp; Cao/Thấp Lịch Sử</span>
                  <span class="mono" style="color:var(--text-muted);" id="qRatioSubtitle"></span>
                </div>
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
                  <div>
                    <div style="font-size:10px;color:var(--text-muted);margin-bottom:5px;">TỶ LỆ CHẴN / LẺ</div>
                    <div class="dist-bars" id="evenOddBars"></div>
                  </div>
                  <div>
                    <div style="font-size:10px;color:var(--text-muted);margin-bottom:5px;">TỶ LỆ THẤP / CAO</div>
                    <div class="dist-bars" id="lowHighBars"></div>
                  </div>
                </div>
              </div>
              <div class="q-card">
                <div class="q-card-title">
                  <span>Top 12 Cặp Số Đi Cùng Nhau Nhiều Nhất</span>
                  <span class="mono" style="color:var(--cyan);">Cặp Cộng Hưởng</span>
                </div>
                <div class="pairs-grid" id="pairsGrid"></div>
              </div>
            </div>
          </div>

          <!-- Tab 3: Market Tape -->
          <div class="drawer-pane" id="pane-history">
            <div class="filter-bar">
              <span style="font-size:11px;color:var(--text-secondary);">60 kỳ quay gần nhất (mới nhất ở trên cùng)</span>
              <input class="search-input" id="historySearch" type="text" placeholder="Lọc theo ngày, kỳ #ID hoặc số..." />
            </div>
            <div class="table-scroll">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Kỳ Quay</th>
                    <th>Ngày Quay</th>
                    <th>Bộ Số Trúng Thưởng</th>
                    <th>Tổng</th>
                    <th>Δ Tổng</th>
                    <th>Biên Độ</th>
                    <th>Chẵn / Lẻ</th>
                  </tr>
                </thead>
                <tbody id="historyBody"></tbody>
              </table>
            </div>
          </div>

          <!-- Tab 4: All 3 Games Overview -->
          <div class="drawer-pane" id="pane-overview">
            <div class="overview-header">
              <div>
                <strong style="font-size:13px;color:var(--gold);">Bảng Tổng Hợp Dự Đoán Đồng Thời 3 Đài (5/35 • 6/45 • 6/55)</strong>
                <div style="font-size:11px;color:var(--text-secondary);">Hiển thị 5 bộ số cho mỗi sản phẩm theo chiến lược đang chọn.</div>
              </div>
              <div style="display:flex;gap:6px;">
                <button class="btn-action btn-primary" style="flex:none;padding:6px 12px;" id="btnRegenAll3">⚡ Tạo lại cả 3 đài</button>
                <button class="btn-action btn-secondary" style="flex:none;padding:6px 12px;" id="btnCopyAll3">📋 Copy cả 3 đài</button>
              </div>
            </div>
            <div class="overview-3col" id="overview3Col"></div>
          </div>

          <!-- Tab 5: Backtest & Purchased Tickets -->
          <div class="drawer-pane" id="pane-backtest">
            <div class="bt-kpi-grid" id="btKpiGrid"></div>

            <div class="filter-bar">
              <div class="chip-group" id="btFilterChips">
                <button class="chip active" data-btfilter="all">Tất cả vé</button>
                <button class="chip" data-btfilter="535">Lotto 5/35</button>
                <button class="chip" data-btfilter="645">Mega 6/45</button>
                <button class="chip" data-btfilter="655">Power 6/55</button>
                <button class="chip" data-btfilter="settled">Đã xổ</button>
                <button class="chip" data-btfilter="pending">Chờ quay</button>
              </div>
              <span style="font-size:11px;color:var(--text-muted);" id="btCountLabel"></span>
            </div>

            <details class="bt-add-box" id="btAddBox">
              <summary>+ Ghi thêm vé mới trực tiếp trên trình duyệt (tự đối soát &amp; backtest)</summary>
              <form class="bt-add-form" id="btAddForm">
                <select class="bt-select" id="btGameIn">
                  <option value="535">5/35</option>
                  <option value="655">6/55</option>
                  <option value="645">6/45</option>
                </select>
                <input class="bt-input" id="btDrawIdIn" type="text" placeholder="Kỳ # (vd 01431)" style="width:105px;" required />
                <input class="bt-input" id="btDateIn" type="date" style="width:128px;" />
                <input class="bt-input" id="btMainIn" type="text" placeholder="Bộ số chính (vd: 11 18 22 32 41 51)" style="min-width:210px;flex:1;" required />
                <input class="bt-input" id="btSpIn" type="text" placeholder="ĐB (5/35)" style="width:74px;" />
                <button type="submit" class="btn-action btn-primary" style="flex:none;padding:5px 12px;">Lưu vé</button>
              </form>
            </details>

            <div class="bt-section-title">
              <span>1. Đối Soát Thực Tế Từng Vé Đã Mua (Xanh lá = Trùng số)</span>
              <span class="mono" style="color:var(--gold);font-size:10px;">Tự cập nhật khi có KQ mới</span>
            </div>
            <div class="table-scroll" style="max-height:260px;">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Mã</th>
                    <th>Đài &amp; Kỳ</th>
                    <th>Bộ Số Đã Mua</th>
                    <th>Kết Quả Mở Thưởng</th>
                    <th>Trạng Thái / Giải</th>
                    <th>Tiền Vé</th>
                    <th>Trúng</th>
                  </tr>
                </thead>
                <tbody id="btSettleBody"></tbody>
              </table>
            </div>

            <div class="bt-section-title">
              <span>2. Backtest Xuyên Suốt Lịch Sử Đài (Giả định mua 10.000đ/kỳ)</span>
              <span class="mono" style="color:var(--cyan);font-size:10px;">Toàn bộ lịch sử</span>
            </div>
            <div class="table-scroll" style="max-height:260px;">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Mã</th>
                    <th>Đài</th>
                    <th>Bộ Số</th>
                    <th>Số Kỳ Test</th>
                    <th>Trúng</th>
                    <th>Tỷ Lệ</th>
                    <th>Thành Tích Cao Nhất</th>
                    <th>ROI Lịch Sử</th>
                  </tr>
                </thead>
                <tbody id="btHistBody"></tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- 4. Right Sidebar: Prediction Signal Panel & Watchlist -->
    <aside class="sidebar">
      <!-- Prediction Panel -->
      <div class="panel-box">
        <div class="panel-header">
          <div class="panel-title">Gợi Ý Bộ Số <span class="badge-live">TỰ ĐỘNG</span></div>
          <span class="mono" style="font-size:10px;color:var(--text-secondary);" id="predGameTag">5/35</span>
        </div>

        <div class="next-draw-banner" id="nextDrawBanner"></div>

        <div class="pred-actions">
          <button class="btn-action btn-primary" id="btnRegen" title="Roll thêm 1 lượt (5 bộ)">⚡ Đổi bộ số <span id="rollCountBadge" class="mono" style="font-size:10px;opacity:0.88;margin-left:3px;">#1</span></button>
          <button class="btn-action btn-secondary" id="btnAutoRoll" title="Bật/tắt Auto Roll liên tục (bấm lại để dừng)">🔄 Auto Roll</button>
          <button class="btn-action btn-secondary" id="btnCopy5" style="flex:0 0 auto;padding:8px 10px;" title="Copy 5 bộ số">📋</button>
        </div>
        <div id="rollStatusBar" style="margin:6px 0 8px;padding:6px 10px;border-radius:6px;background:rgba(41,98,255,0.08);border:1px solid rgba(41,98,255,0.22);font-size:11px;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;"></div>

        <details class="adv-settings" id="advSettings">
          <summary>
            <span>⚙️ Tùy chỉnh cách lọc</span>
            <span class="adv-summary-val" id="advSummaryText">Tổng hợp • Đa vùng ▾</span>
          </summary>
          <div class="adv-body">
            <div class="strategy-grid" id="strategyGrid">
              <button class="btn-strat active" data-strat="hybrid">
                <span>Tổng hợp tự động</span>
                <small>Khuyên dùng • Nóng + Gan + Cặp số</small>
              </button>
              <button class="btn-strat" data-strat="hot">
                <span>Theo số nóng</span>
                <small>Ưu tiên số về nhiều 30 kỳ gần</small>
              </button>
              <button class="btn-strat" data-strat="gap">
                <span>Đón số gan</span>
                <small>Ưu tiên số lâu chưa xuất hiện</small>
              </button>
              <button class="btn-strat" data-strat="pair">
                <span>Theo cặp số</span>
                <small>Ghép từ cặp hay ra cùng nhau</small>
              </button>
            </div>

            <div class="band-bar" id="bandGroup" title="Chọn cách phân bổ vùng Tổng điểm giữa 5 bộ số">
              <button class="btn-band active" data-band="multi">Đa vùng</button>
              <button class="btn-band" data-band="free">Tự do</button>
              <button class="btn-band" data-band="high">Tổng cao</button>
              <button class="btn-band" data-band="low">Tổng thấp</button>
            </div>
          </div>
        </details>

        <div class="pred-sets-list" id="predSetsList"></div>
      </div>

      <!-- Technical Consensus Gauge -->
      <div class="panel-box">
        <div class="panel-header">
          <div class="panel-title">Đồng Hồ Đồng Thuận Kỹ Thuật</div>
          <span class="mono" style="font-size:10px;color:var(--text-muted);" id="gaugePeriod">MA20 • RSI14 • BB</span>
        </div>
        <div class="gauge-wrap" id="gaugeWrap"></div>
      </div>

      <!-- Quick Watchlist -->
      <div class="panel-box">
        <div class="panel-header">
          <div class="panel-title">Watchlist Số Nóng &amp; Quá Bán</div>
          <span style="font-size:10px;color:var(--text-muted);">Click để xem nến</span>
        </div>
        <div class="wl-header">
          <span>Mã</span>
          <span>Chỉ Số</span>
          <span style="text-align:right;">30K</span>
          <span style="text-align:right;">Gan</span>
          <span style="text-align:center;">Tín Hiệu</span>
        </div>
        <div class="watchlist-grid" id="watchlistGrid"></div>
      </div>

      <!-- Mandatory Disclaimer -->
      <div class="disclaimer-box">
        <strong>⚠️ Lưu ý bắt buộc:</strong> Xổ số là trò chơi hoàn toàn ngẫu nhiên. Không có phương pháp nào có thể dự đoán chính xác kết quả xổ số. Các gợi ý và biểu đồ kỹ thuật trên chỉ dựa trên phân tích thống kê lịch sử và <strong>KHÔNG</strong> đảm bảo trúng thưởng. Hãy chơi có trách nhiệm.
      </div>
    </aside>
  </main>

  <div class="toast" id="toast"></div>

<script>
const RAW_DATA = __VIETLOTT_DATA_JSON__;
const EMBEDDED_TICKETS = __VIETLOTT_TICKETS_JSON__;

const GAME_CONFIG = {
  '535': {
    code: 'VL535',
    name: 'Lotto 5/35',
    mainCount: 5,
    mainMax: 35,
    specialMax: 12,
    predictSpecial: true,
    specialLabel: 'ĐB',
    specialClass: 'sp',
    specialCanEqualMain: true,
    scheduleLabel: 'Hằng ngày (13:00 & 21:00)',
    indexTitle: 'VL535-IDX • Tổng 5 số chính',
    icon: '🎯'
  },
  '645': {
    code: 'VL645',
    name: 'Mega 6/45',
    mainCount: 6,
    mainMax: 45,
    specialMax: 0,
    predictSpecial: false,
    specialLabel: '',
    specialClass: '',
    specialCanEqualMain: false,
    scheduleLabel: 'Thứ 4, Thứ 6, Chủ Nhật (18:00)',
    indexTitle: 'VL645-IDX • Tổng 6 số chính',
    icon: '🎱'
  },
  '655': {
    code: 'VL655',
    name: 'Power 6/55',
    mainCount: 6,
    mainMax: 55,
    specialMax: 55,
    predictSpecial: false,
    specialLabel: 'PW',
    specialClass: 'pw',
    specialCanEqualMain: false,
    scheduleLabel: 'Thứ 3, Thứ 5, Thứ 7 (18:00)',
    indexTitle: 'VL655-IDX • Tổng 6 số chính',
    icon: '⚡'
  }
};

const pad2 = n => String(n).padStart(2, '0');
const pad5 = n => String(n).padStart(5, '0');
const fmtDateVN = iso => {
  const [y, m, d] = iso.split('-');
  return `${d}/${m}/${y}`;
};

const VN_DAYS = ['Chủ Nhật', 'Thứ 2', 'Thứ 3', 'Thứ 4', 'Thứ 5', 'Thứ 6', 'Thứ 7'];

function computeNextDrawInfo(gameKey, draws) {
  const last = draws[draws.length - 1];
  const nextId = pad5(parseInt(last[1], 10) + 1);
  const [y, m, d] = last[0].split('-').map(Number);
  const lastDateObj = new Date(Date.UTC(y, m - 1, d));

  if (gameKey === '535') {
    const sameDayCount = draws.filter(x => x[0] === last[0]).length;
    let nextDateObj = new Date(lastDateObj.getTime());
    let nextSession = '21:00';
    let lastSession = '13:00';
    if (sameDayCount >= 2) {
      nextDateObj.setUTCDate(nextDateObj.getUTCDate() + 1);
      nextSession = '13:00';
      lastSession = '21:00';
    }
    const ny = nextDateObj.getUTCFullYear();
    const nm = pad2(nextDateObj.getUTCMonth() + 1);
    const nd = pad2(nextDateObj.getUTCDate());
    const dow = VN_DAYS[nextDateObj.getUTCDay()];
    return {
      nextId,
      nextDateText: `${dow}, ${nd}/${nm}/${ny} • ${nextSession}`,
      nextDateShort: `${nd}/${nm}/${ny} (${nextSession})`,
      lastText: `#${last[1]} (${fmtDateVN(last[0])} • ${lastSession})`
    };
  }

  const allowedDays = gameKey === '645' ? new Set([3, 5, 0]) : new Set([2, 4, 6]);
  const nextDateObj = new Date(lastDateObj.getTime());
  for (let step = 1; step <= 7; step++) {
    nextDateObj.setUTCDate(nextDateObj.getUTCDate() + 1);
    if (allowedDays.has(nextDateObj.getUTCDay())) break;
  }
  const ny = nextDateObj.getUTCFullYear();
  const nm = pad2(nextDateObj.getUTCMonth() + 1);
  const nd = pad2(nextDateObj.getUTCDate());
  const dow = VN_DAYS[nextDateObj.getUTCDay()];
  return {
    nextId,
    nextDateText: `${dow}, ${nd}/${nm}/${ny} • 18:00`,
    nextDateShort: `${nd}/${nm}/${ny}`,
    lastText: `#${last[1]} (${fmtDateVN(last[0])})`
  };
}

/* ==================== TECHNICAL INDICATORS ==================== */

function calcSMA(values, period) {
  const out = new Array(values.length).fill(null);
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= period) sum -= values[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

function calcEMA(values, period) {
  const out = new Array(values.length).fill(null);
  if (values.length < period) return out;
  let sum = 0;
  for (let i = 0; i < period; i++) sum += values[i];
  let ema = sum / period;
  out[period - 1] = ema;
  const k = 2 / (period + 1);
  for (let i = period; i < values.length; i++) {
    ema = values[i] * k + ema * (1 - k);
    out[i] = ema;
  }
  return out;
}

function calcBollinger(values, period = 20, mult = 2) {
  const mid = calcSMA(values, period);
  const upper = new Array(values.length).fill(null);
  const lower = new Array(values.length).fill(null);
  for (let i = period - 1; i < values.length; i++) {
    let sq = 0;
    const mean = mid[i];
    for (let j = i - period + 1; j <= i; j++) {
      const diff = values[j] - mean;
      sq += diff * diff;
    }
    const sd = Math.sqrt(sq / period);
    upper[i] = mean + mult * sd;
    lower[i] = mean - mult * sd;
  }
  return { mid, upper, lower };
}

function calcRSI(values, period = 14) {
  const out = new Array(values.length).fill(null);
  if (values.length <= period) return out;
  let gainSum = 0;
  let lossSum = 0;
  for (let i = 1; i <= period; i++) {
    const chg = values[i] - values[i - 1];
    if (chg >= 0) gainSum += chg;
    else lossSum -= chg;
  }
  let avgGain = gainSum / period;
  let avgLoss = lossSum / period;
  out[period] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);

  for (let i = period + 1; i < values.length; i++) {
    const chg = values[i] - values[i - 1];
    const gain = chg > 0 ? chg : 0;
    const loss = chg < 0 ? -chg : 0;
    avgGain = (avgGain * (period - 1) + gain) / period;
    avgLoss = (avgLoss * (period - 1) + loss) / period;
    out[i] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  }
  return out;
}

function calcMACD(values, fast = 12, slow = 26, sigPeriod = 9) {
  const emaFast = calcEMA(values, fast);
  const emaSlow = calcEMA(values, slow);
  const macd = new Array(values.length).fill(null);
  const validMacd = [];
  const validIndices = [];
  for (let i = 0; i < values.length; i++) {
    if (emaFast[i] !== null && emaSlow[i] !== null) {
      macd[i] = emaFast[i] - emaSlow[i];
      validMacd.push(macd[i]);
      validIndices.push(i);
    }
  }
  const signal = new Array(values.length).fill(null);
  const hist = new Array(values.length).fill(null);
  const sigVals = calcEMA(validMacd, sigPeriod);
  for (let j = 0; j < validIndices.length; j++) {
    const idx = validIndices[j];
    if (sigVals[j] !== null) {
      signal[idx] = sigVals[j];
      hist[idx] = macd[idx] - signal[idx];
    }
  }
  return { macd, signal, hist };
}

/* ==================== GAME ANALYTICS ENGINE ==================== */

const ANALYTICS_CACHE = {};

function analyzeGame(gameKey) {
  if (ANALYTICS_CACHE[gameKey]) return ANALYTICS_CACHE[gameKey];

  const cfg = GAME_CONFIG[gameKey];
  const draws = RAW_DATA[gameKey];
  const nDraws = draws.length;
  const recentN = Math.min(30, nDraws);
  const recentStart = nDraws - recentN;

  const mainFreq = new Int32Array(cfg.mainMax + 1);
  const mainRecent = new Int32Array(cfg.mainMax + 1);
  const mainLastIdx = new Int32Array(cfg.mainMax + 1).fill(-1);

  const spFreq = cfg.specialMax ? new Int32Array(cfg.specialMax + 1) : null;
  const spRecent = cfg.specialMax ? new Int32Array(cfg.specialMax + 1) : null;
  const spLastIdx = cfg.specialMax ? new Int32Array(cfg.specialMax + 1).fill(-1) : null;

  const pairCounts = new Map();
  const sums = new Float64Array(nDraws);
  const spreads = new Int32Array(nDraws);
  const evenOddMap = new Map();
  const lowHighMap = new Map();
  const mid = Math.floor(cfg.mainMax / 2);

  // Momentum Price Index series for every main ball and special ball
  const pMain = cfg.mainCount / cfg.mainMax;
  const mainPrices = Array.from({ length: cfg.mainMax + 1 }, () => new Float64Array(nDraws));
  const mainHits = Array.from({ length: cfg.mainMax + 1 }, () => new Uint8Array(nDraws));
  const curMainPrice = new Float64Array(cfg.mainMax + 1).fill(100.0);

  let pSp = 0;
  let spPrices = null;
  let spHits = null;
  let curSpPrice = null;
  if (cfg.specialMax > 0) {
    pSp = 1 / cfg.specialMax;
    spPrices = Array.from({ length: cfg.specialMax + 1 }, () => new Float64Array(nDraws));
    spHits = Array.from({ length: cfg.specialMax + 1 }, () => new Uint8Array(nDraws));
    curSpPrice = new Float64Array(cfg.specialMax + 1).fill(100.0);
  }

  for (let i = 0; i < nDraws; i++) {
    const res = draws[i][2];
    const main = res.slice(0, cfg.mainCount);
    const sp = cfg.specialMax > 0 ? res[cfg.mainCount] : null;
    const hitSet = new Set(main);

    let s = 0;
    let evens = 0;
    let lows = 0;
    for (let j = 0; j < main.length; j++) {
      const v = main[j];
      s += v;
      if (v % 2 === 0) evens++;
      if (v <= mid) lows++;
      mainFreq[v]++;
      if (i >= recentStart) mainRecent[v]++;
      mainLastIdx[v] = i;

      for (let k = j + 1; k < main.length; k++) {
        const pk = `${main[j]}-${main[k]}`;
        pairCounts.set(pk, (pairCounts.get(pk) || 0) + 1);
      }
    }
    sums[i] = s;
    spreads[i] = main[main.length - 1] - main[0];

    const eoKey = `${evens}C - ${cfg.mainCount - evens}L`;
    evenOddMap.set(eoKey, (evenOddMap.get(eoKey) || 0) + 1);

    const lhKey = `${lows}T - ${cfg.mainCount - lows}C`;
    lowHighMap.set(lhKey, (lowHighMap.get(lhKey) || 0) + 1);

    for (let num = 1; num <= cfg.mainMax; num++) {
      const hit = hitSet.has(num) ? 1 : 0;
      mainHits[num][i] = hit;
      curMainPrice[num] += hit ? (1 - pMain) * 10 : -pMain * 10;
      mainPrices[num][i] = curMainPrice[num];
    }

    if (cfg.specialMax > 0 && sp !== null) {
      spFreq[sp]++;
      if (i >= recentStart) spRecent[sp]++;
      spLastIdx[sp] = i;

      for (let num = 1; num <= cfg.specialMax; num++) {
        const hit = sp === num ? 1 : 0;
        spHits[num][i] = hit;
        curSpPrice[num] += hit ? (1 - pSp) * 10 : -pSp * 10;
        spPrices[num][i] = curSpPrice[num];
      }
    }
  }

  // Sum stats
  const sumArr = Array.from(sums);
  const sumMean = sumArr.reduce((a, b) => a + b, 0) / nDraws;
  const sumVar = sumArr.reduce((a, b) => a + (b - sumMean) ** 2, 0) / nDraws;
  const sumStd = Math.sqrt(sumVar);

  // Top pairs
  const topPairs = Array.from(pairCounts.entries())
    .sort((a, b) => b[1] - a[1])
    .slice(0, 25)
    .map(([k, count]) => {
      const [a, b] = k.split('-').map(Number);
      return { a, b, count };
    });

  const pairAffinity = new Float64Array(cfg.mainMax + 1);
  let maxPairSum = 1;
  for (const [k, cnt] of pairCounts.entries()) {
    const [a, b] = k.split('-').map(Number);
    pairAffinity[a] += cnt;
    pairAffinity[b] += cnt;
  }
  for (let i = 1; i <= cfg.mainMax; i++) {
    if (pairAffinity[i] > maxPairSum) maxPairSum = pairAffinity[i];
  }

  // Build Screener entries
  const maxTotalMain = Math.max(...Array.from(mainFreq.slice(1)), 1);
  const maxRecentMain = Math.max(...Array.from(mainRecent.slice(1)), 1);
  const screenerRows = [];

  function classifySignal(rsiVal, gap, recent, avgRecent) {
    if (gap >= Math.max(8, Math.round(1.6 / (cfg.mainCount / cfg.mainMax)))) {
      return { label: 'QUÁ BÁN (HỒI)', cls: 'sig-os', rank: 2 };
    }
    if (rsiVal !== null && rsiVal >= 63 || recent >= avgRecent * 1.45) {
      return { label: 'MUA MẠNH', cls: 'sig-buy', rank: 3 };
    }
    if (rsiVal !== null && rsiVal <= 35) {
      return { label: 'QUÁ BÁN', cls: 'sig-os', rank: 2 };
    }
    if (recent <= Math.max(1, avgRecent * 0.45)) {
      return { label: 'TÍCH LŨY', cls: 'sig-sell', rank: 0 };
    }
    return { label: 'TRUNG TÍNH', cls: 'sig-neu', rank: 1 };
  }

  const avgRecentMain = (recentN * cfg.mainCount) / cfg.mainMax;
  for (let num = 1; num <= cfg.mainMax; num++) {
    const prices = Array.from(mainPrices[num]);
    const rsiSeries = calcRSI(prices, 14);
    const rsiNow = rsiSeries[nDraws - 1] ?? 50;
    const gap = mainLastIdx[num] >= 0 ? nDraws - 1 - mainLastIdx[num] : nDraws;
    const total = mainFreq[num];
    const recent = mainRecent[num];
    const price = prices[nDraws - 1];
    const prevPrice = nDraws > 1 ? prices[nDraws - 2] : 100;
    const sig = classifySignal(rsiNow, gap, recent, avgRecentMain);

    const freqScore = total / maxTotalMain;
    const recentScore = recent / maxRecentMain;
    const gapScore = gap === 0 ? 0.35 : Math.min(gap / Math.max(15, Math.round(cfg.mainMax / 2)), 1.0);
    const hybridScore = freqScore * 0.30 + recentScore * 0.40 + gapScore * 0.30;

    screenerRows.push({
      id: `B-${pad2(num)}`,
      code: pad2(num),
      num,
      isSpecial: false,
      price,
      delta: price - prevPrice,
      total,
      recent,
      gap,
      rsi: rsiNow,
      signal: sig,
      spark: prices.slice(-30),
      prices,
      hits: mainHits[num],
      hybridScore,
      pairScore: pairAffinity[num] / maxPairSum
    });
  }

  if (cfg.specialMax > 0) {
    const avgRecentSp = recentN / cfg.specialMax;
    const maxTotalSp = Math.max(...Array.from(spFreq.slice(1)), 1);
    const maxRecentSp = Math.max(...Array.from(spRecent.slice(1)), 1);
    for (let num = 1; num <= cfg.specialMax; num++) {
      const prices = Array.from(spPrices[num]);
      const rsiSeries = calcRSI(prices, 14);
      const rsiNow = rsiSeries[nDraws - 1] ?? 50;
      const gap = spLastIdx[num] >= 0 ? nDraws - 1 - spLastIdx[num] : nDraws;
      const total = spFreq[num];
      const recent = spRecent[num];
      const price = prices[nDraws - 1];
      const prevPrice = nDraws > 1 ? prices[nDraws - 2] : 100;

      let sig;
      if (gap >= Math.round(cfg.specialMax * 1.8)) {
        sig = { label: 'QUÁ BÁN (HỒI)', cls: 'sig-os', rank: 2 };
      } else if (rsiNow >= 62 || recent >= avgRecentSp * 1.55) {
        sig = { label: 'MUA MẠNH', cls: 'sig-buy', rank: 3 };
      } else if (rsiNow <= 36) {
        sig = { label: 'QUÁ BÁN', cls: 'sig-os', rank: 2 };
      } else {
        sig = { label: 'TRUNG TÍNH', cls: 'sig-neu', rank: 1 };
      }

      const freqScore = total / maxTotalSp;
      const recentScore = recent / maxRecentSp;
      const gapScore = gap === 0 ? 0.35 : Math.min(gap / (cfg.specialMax * 2), 1.0);
      const hybridScore = freqScore * 0.30 + recentScore * 0.40 + gapScore * 0.30;

      screenerRows.push({
        id: `${cfg.specialLabel}-${pad2(num)}`,
        code: `${cfg.specialLabel}-${pad2(num)}`,
        num,
        isSpecial: true,
        price,
        delta: price - prevPrice,
        total,
        recent,
        gap,
        rsi: rsiNow,
        signal: sig,
        spark: prices.slice(-30),
        prices,
        hits: spHits[num],
        hybridScore,
        pairScore: hybridScore
      });
    }
  }

  const indexBB = calcBollinger(sumArr, 20, 2);
  const indexRSI = calcRSI(sumArr, 14);

  const result = {
    key: gameKey,
    cfg,
    draws,
    nDraws,
    sums: sumArr,
    spreads: Array.from(spreads),
    sumMean,
    sumStd,
    indexBB,
    indexRSI,
    mainFreq,
    mainRecent,
    mainLastIdx,
    spFreq,
    spRecent,
    spLastIdx,
    topPairs,
    pairCounts,
    evenOddDist: Array.from(evenOddMap.entries()).sort((a, b) => b[1] - a[1]),
    lowHighDist: Array.from(lowHighMap.entries()).sort((a, b) => b[1] - a[1]),
    screenerRows,
    nextInfo: computeNextDrawInfo(gameKey, draws)
  };
  ANALYTICS_CACHE[gameKey] = result;
  return result;
}

/* ==================== QUANT PREDICTION ENGINE ==================== */

function weightedPickOne(candidates, weights, rng = Math.random) {
  let total = 0;
  for (let i = 0; i < weights.length; i++) total += Math.max(weights[i], 0.0001);
  let r = rng() * total;
  for (let i = 0; i < candidates.length; i++) {
    r -= Math.max(weights[i], 0.0001);
    if (r <= 0) return candidates[i];
  }
  return candidates[candidates.length - 1];
}

function weightedSampleWithoutReplacement(pool, weightFn, count, rng = Math.random) {
  const remaining = pool.slice();
  const picked = [];
  while (picked.length < count && remaining.length > 0) {
    const ws = remaining.map(weightFn);
    const chosen = weightedPickOne(remaining, ws, rng);
    picked.push(chosen);
    const idx = remaining.indexOf(chosen);
    remaining.splice(idx, 1);
  }
  return picked;
}

function makeSeededRng(seed) {
  let s = seed >>> 0;
  return function () {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function generatePredictions(gameKey, strategy, nSets = 5, deterministicSeed = null, targetBand = 'multi') {
  const data = analyzeGame(gameKey);
  const cfg = data.cfg;
  const rng = deterministicSeed !== null ? makeSeededRng(deterministicSeed) : Math.random;

  const mainRows = data.screenerRows.filter(r => !r.isSpecial);
  const spRows = data.screenerRows.filter(r => r.isSpecial);
  const scoreByNum = new Map(mainRows.map(r => [r.num, r]));

  const mid = Math.floor(cfg.mainMax / 2);
  const maxHotMain = Math.max(...mainRows.map(r => r.total + 2.5 * r.recent), 1);
  const maxHotSp = spRows.length ? Math.max(...spRows.map(r => r.total + 2.5 * r.recent), 1) : 1;
  const maxPairCount = data.topPairs.length ? data.topPairs[0].count : 1;

  function ballStrategyScore(row, isSp = false) {
    if (strategy === 'hot') {
      return (row.total + 2.5 * row.recent) / (isSp ? maxHotSp : maxHotMain);
    }
    if (strategy === 'gap') {
      const denom = isSp ? Math.max(15, cfg.specialMax * 2) : Math.max(16, Math.round(cfg.mainMax * 0.6));
      return Math.min(row.gap / denom, 1.0);
    }
    if (strategy === 'pair' && !isSp) {
      return row.hybridScore * 0.55 + row.pairScore * 0.45;
    }
    return row.hybridScore;
  }

  // Assign 3 Hybrid Tiers (1=Top 1/3, 2=Mid 1/3, 3=Low 1/3) so roll covers full board
  const sortedByHybrid = mainRows.slice().sort((a, b) => b.hybridScore - a.hybridScore);
  const tierByNum = new Map();
  const t1Cut = Math.floor(cfg.mainMax / 3);
  const t2Cut = Math.floor((2 * cfg.mainMax) / 3);
  sortedByHybrid.forEach((r, idx) => {
    tierByNum.set(r.num, idx < t1Cut ? 1 : (idx < t2Cut ? 2 : 3));
  });

  function mainWeight(num, zCenter = 0, tiltStrength = 0) {
    const row = scoreByNum.get(num);
    const inPrev3 = row.gap <= 2 ? 1.0 : 0.0;
    let baseW;
    if (strategy === 'hot') {
      const sHot = (row.total + 2.5 * row.recent) / maxHotMain;
      baseW = 0.80 + 0.45 * sHot + 0.08 * inPrev3;
    } else if (strategy === 'gap') {
      const sGap = Math.min(row.gap / Math.max(16, Math.round(cfg.mainMax * 0.6)), 1.0);
      baseW = 0.80 + 0.50 * sGap;
    } else if (strategy === 'pair') {
      const sPair = row.hybridScore * 0.55 + row.pairScore * 0.45;
      baseW = 0.85 + 0.30 * sPair + 0.08 * inPrev3;
    } else {
      // Calibrated Lesson-Learned Balanced Weight (verified on 50-Jackpot walk-forward backtest)
      baseW = 0.88 + 0.20 * row.hybridScore + 0.08 * inPrev3;
    }
    if (tiltStrength !== 0 && zCenter !== 0) {
      const normPos = (num - (cfg.mainMax + 1) / 2) / Math.max((cfg.mainMax - 1) / 2, 1);
      baseW *= Math.exp(tiltStrength * 0.55 * zCenter * normPos);
    }
    return baseW;
  }

  function spWeight(num, forbiddenSet) {
    if (forbiddenSet && forbiddenSet.has(num)) return 0;
    const row = spRows[num - 1];
    if (strategy === 'hot') return 0.82 + 0.42 * ((row.total + 2.5 * row.recent) / maxHotSp);
    if (strategy === 'gap') return 0.82 + 0.45 * Math.min(row.gap / Math.max(15, cfg.specialMax * 2), 1.0);
    return 0.90 + 0.20 * row.hybridScore;
  }

  const BAND_PLANS = {
    multi: [
      { zLo: 0.85, zHi: 1.90, zCenter: 1.30, tilt: 0.78, label: 'BỨT PHÁ ↑', cls: 'sc-breakout' },
      { zLo: 0.30, zHi: 0.90, zCenter: 0.58, tilt: 0.72, label: 'TĂNG +', cls: 'sc-up' },
      { zLo: -0.35, zHi: 0.35, zCenter: 0.00, tilt: 0.00, label: 'CÂN BẰNG', cls: 'sc-mid' },
      { zLo: -0.95, zHi: -0.30, zCenter: -0.58, tilt: 0.72, label: 'ĐIỀU CHỈNH -', cls: 'sc-down' },
      { zLo: -1.90, zHi: -0.85, zCenter: -1.30, tilt: 0.78, label: 'BẮT ĐÁY ↓', cls: 'sc-bottom' }
    ],
    high: [
      { zLo: 0.45, zHi: 0.90, zCenter: 0.68, tilt: 0.72, label: 'CAO +0.7σ', cls: 'sc-up' },
      { zLo: 0.75, zHi: 1.20, zCenter: 0.98, tilt: 0.75, label: 'CAO +1.0σ', cls: 'sc-up' },
      { zLo: 1.00, zHi: 1.45, zCenter: 1.22, tilt: 0.78, label: 'BỨT PHÁ ↑', cls: 'sc-breakout' },
      { zLo: 1.25, zHi: 1.75, zCenter: 1.48, tilt: 0.82, label: 'ĐỈNH +1.5σ', cls: 'sc-breakout' },
      { zLo: 1.45, zHi: 2.05, zCenter: 1.70, tilt: 0.85, label: 'SIÊU CAO ↑', cls: 'sc-breakout' }
    ],
    low: [
      { zLo: -0.90, zHi: -0.45, zCenter: -0.68, tilt: 0.72, label: 'THẤP -0.7σ', cls: 'sc-down' },
      { zLo: -1.20, zHi: -0.75, zCenter: -0.98, tilt: 0.75, label: 'THẤP -1.0σ', cls: 'sc-down' },
      { zLo: -1.45, zHi: -1.00, zCenter: -1.22, tilt: 0.78, label: 'BẮT ĐÁY ↓', cls: 'sc-bottom' },
      { zLo: -1.75, zHi: -1.25, zCenter: -1.48, tilt: 0.82, label: 'ĐÁY -1.5σ', cls: 'sc-bottom' },
      { zLo: -2.05, zHi: -1.45, zCenter: -1.70, tilt: 0.85, label: 'SIÊU THẤP ↓', cls: 'sc-bottom' }
    ],
    free: [
      { zLo: -9, zHi: 9, zCenter: 0, tilt: 0, label: 'TỰ DO', cls: 'sc-free' },
      { zLo: -9, zHi: 9, zCenter: 0, tilt: 0, label: 'TỰ DO', cls: 'sc-free' },
      { zLo: -9, zHi: 9, zCenter: 0, tilt: 0, label: 'TỰ DO', cls: 'sc-free' },
      { zLo: -9, zHi: 9, zCenter: 0, tilt: 0, label: 'TỰ DO', cls: 'sc-free' },
      { zLo: -9, zHi: 9, zCenter: 0, tilt: 0, label: 'TỰ DO', cls: 'sc-free' }
    ]
  };

  const planList = BAND_PLANS[targetBand] || BAND_PLANS.multi;
  const allMainNums = Array.from({ length: cfg.mainMax }, (_, i) => i + 1);
  const seenSignatures = new Set();
  const usedMainFreqAcrossSets = new Map();
  const sets = [];

  for (let sIdx = 0; sIdx < nSets; sIdx++) {
    const slot = planList[sIdx % planList.length];
    let bestInBand = null;
    let bestInBandScore = -Infinity;
    let bestFallback = null;
    let bestFallbackDist = Infinity;

    const attempts = targetBand === 'free' ? 5 : 9;
    const weightFn = num => mainWeight(num, slot.zCenter, slot.tilt);

    for (let att = 0; att < attempts; att++) {
      let chosen = [];
      if (strategy === 'pair' && data.topPairs.length > 0) {
        const pairPool = data.topPairs.slice(0, 18);
        let seedPair = pairPool[Math.floor(rng() * pairPool.length)];
        if (slot.zCenter > 0.6) {
          const hiPairs = pairPool.filter(p => (p.a + p.b) >= cfg.mainMax + 2);
          if (hiPairs.length) seedPair = hiPairs[Math.floor(rng() * hiPairs.length)];
        } else if (slot.zCenter < -0.6) {
          const loPairs = pairPool.filter(p => (p.a + p.b) <= cfg.mainMax);
          if (loPairs.length) seedPair = loPairs[Math.floor(rng() * loPairs.length)];
        }
        chosen.push(seedPair.a, seedPair.b);
        const avail = allMainNums.filter(n => n !== seedPair.a && n !== seedPair.b);
        const rest = weightedSampleWithoutReplacement(avail, weightFn, cfg.mainCount - 2, rng);
        chosen.push(...rest);
      } else {
        chosen = weightedSampleWithoutReplacement(allMainNums, weightFn, cfg.mainCount, rng);
      }
      chosen.sort((a, b) => a - b);

      const sum = chosen.reduce((a, b) => a + b, 0);
      const evens = chosen.filter(n => n % 2 === 0).length;
      const lows = chosen.filter(n => n <= mid).length;
      const zSigned = (sum - data.sumMean) / Math.max(data.sumStd, 1);

      let sp = null;
      if (cfg.specialMax > 0 && cfg.predictSpecial) {
        const spPool = Array.from({ length: cfg.specialMax }, (_, i) => i + 1);
        const forbidden = cfg.specialCanEqualMain ? null : new Set(chosen);
        const availSp = forbidden ? spPool.filter(x => !forbidden.has(x)) : spPool;
        const spWs = availSp.map(x => spWeight(x, null));
        sp = weightedPickOne(availSp, spWs, rng);
      }

      const sig = chosen.join('-') + (sp !== null ? `|${sp}` : '');
      if (seenSignatures.has(sig)) continue;

      // Lesson-Learned structural quality: 3-tier spread + 1..2 repeat from last 3 draws + anti-split + set diversity
      const avgMainTech = chosen.reduce((acc, n) => acc + ballStrategyScore(scoreByNum.get(n), false), 0) / cfg.mainCount;
      const spTech = sp !== null ? ballStrategyScore(spRows[sp - 1], true) : avgMainTech;

      let pairSum = 0;
      let pairTotal = 0;
      for (let i = 0; i < chosen.length; i++) {
        for (let j = i + 1; j < chosen.length; j++) {
          pairSum += data.pairCounts.get(`${chosen[i]}-${chosen[j]}`) || 0;
          pairTotal++;
        }
      }
      const pairSynergy = pairTotal > 0 ? Math.min(1, (pairSum / pairTotal) / Math.max(maxPairCount * 0.72, 1)) : 0;

      const tiersCovered = new Set(chosen.map(n => tierByNum.get(n))).size;
      const tierBonus = tiersCovered >= 3 ? 0.18 : (tiersCovered === 2 ? 0.08 : 0);
      const prev3Hits = chosen.filter(n => scoreByNum.get(n).gap <= 2).length;
      const prev3Bonus = (prev3Hits >= 1 && prev3Hits <= 2) ? 0.14 : (prev3Hits >= 3 ? 0.05 : 0);
      const antiSplitCut = cfg.mainMax === 35 ? 25 : 31;
      const needHigh = cfg.mainMax === 35 ? 1 : 2;
      const antiSplitBonus = chosen.filter(n => n > antiSplitCut).length >= needHigh ? 0.08 : 0;

      // Diversity reward across the 5 displayed sets so sets don't repeat identical balls
      const overlapCount = chosen.reduce((acc, n) => acc + (usedMainFreqAcrossSets.get(n) || 0), 0);
      const diversityFactor = Math.max(0, 1 - overlapCount / (cfg.mainCount * 1.6));

      const pureTech = avgMainTech * 0.42 + spTech * 0.10 + pairSynergy * 0.10 + tierBonus + prev3Bonus + antiSplitBonus;
      const evalScore = tierBonus + prev3Bonus + antiSplitBonus + diversityFactor * 0.24 + rng() * 0.28;

      const ktScore = Math.min(98, Math.max(64, Math.round(58 + pureTech * 40)));
      let bbStatus = { text: 'Trong vùng BB', cls: 'bb-in' };
      if (zSigned > 1.0) bbStatus = { text: 'Vùng trên BB', cls: 'bb-hi' };
      else if (zSigned < -1.0) bbStatus = { text: 'Vùng dưới BB', cls: 'bb-lo' };

      const candidateObj = {
        main: chosen,
        sp,
        sum,
        evens,
        odds: cfg.mainCount - evens,
        lows,
        highs: cfg.mainCount - lows,
        ktScore,
        bbStatus,
        scenario: { label: slot.label, cls: slot.cls },
        sig,
        _rankScore: pureTech + rng() * 0.015
      };

      const inBand = zSigned >= slot.zLo && zSigned <= slot.zHi;
      if (inBand) {
        if (evalScore > bestInBandScore) {
          bestInBandScore = evalScore;
          bestInBand = candidateObj;
        }
      } else {
        const dist = Math.abs(zSigned - slot.zCenter);
        if (dist < bestFallbackDist) {
          bestFallbackDist = dist;
          bestFallback = candidateObj;
        }
      }
    }

    const picked = bestInBand || bestFallback;
    if (picked) {
      seenSignatures.add(picked.sig);
      picked.main.forEach(n => usedMainFreqAcrossSets.set(n, (usedMainFreqAcrossSets.get(n) || 0) + 1));
      sets.push(picked);
    }
  }

  // Order by pure strategy technical score (never biased toward sumMean)
  sets.sort((a, b) => b._rankScore - a._rankScore);
  sets.forEach(s => delete s._rankScore);
  return sets;
}

/* ==================== CANDLE AGGREGATION & CHART DATA ==================== */

function buildCandles(gameKey, tf, tickerId) {
  const data = analyzeGame(gameKey);
  const draws = data.draws;
  const n = draws.length;
  const cfg = data.cfg;
  const isIndex = !tickerId || tickerId === 'INDEX';

  let rowObj = null;
  if (!isIndex) {
    rowObj = data.screenerRows.find(r => r.id === tickerId) || null;
  }

  const candles = [];
  if (isIndex || !rowObj) {
    // Anchor chunks backward so the latest draw ALWAYS closes the final candle
    const chunks = [];
    for (let end = n; end > 0; end -= tf) {
      const start = Math.max(0, end - tf);
      chunks.push([start, end]);
    }
    chunks.reverse();

    for (const [start, end] of chunks) {
      if (tf === 1) {
        const idx = start;
        const res = draws[idx][2];
        const main = res.slice(0, cfg.mainCount);
        const s = data.sums[idx];
        const prevS = idx > 0 ? data.sums[idx - 1] : s;
        const meanBall = s / cfg.mainCount;
        const hiExt = Math.max(1, Math.round((main[main.length - 1] - meanBall) * 0.6));
        const loExt = Math.max(1, Math.round((meanBall - main[0]) * 0.6));
        const open = prevS;
        const close = s;
        const high = Math.max(open, close) + hiExt;
        const low = Math.min(open, close) - loExt;
        candles.push({
          startIdx: idx,
          endIdx: idx,
          drawId: draws[idx][1],
          date: draws[idx][0],
          open,
          high,
          low,
          close,
          vol: data.spreads[idx],
          result: res,
          drawCount: 1
        });
      } else {
        const open = data.sums[start];
        const close = data.sums[end - 1];
        let high = -Infinity;
        let low = Infinity;
        let volSum = 0;
        for (let i = start; i < end; i++) {
          if (data.sums[i] > high) high = data.sums[i];
          if (data.sums[i] < low) low = data.sums[i];
          volSum += data.spreads[i];
        }
        candles.push({
          startIdx: start,
          endIdx: end - 1,
          drawId: `${draws[start][1]}..${draws[end - 1][1]}`,
          date: draws[end - 1][0],
          open,
          high,
          low,
          close,
          vol: Math.round(volSum / (end - start)),
          result: draws[end - 1][2],
          drawCount: end - start
        });
      }
    }
  } else {
    // Individual Ball Momentum Price Index OHLC
    const prices = rowObj.prices;
    const hits = rowObj.hits;
    const chunks = [];
    for (let end = n; end > 0; end -= tf) {
      const start = Math.max(0, end - tf);
      chunks.push([start, end]);
    }
    chunks.reverse();

    for (const [start, end] of chunks) {
      const open = start > 0 ? prices[start - 1] : 100.0;
      const close = prices[end - 1];
      let high = Math.max(open, close);
      let low = Math.min(open, close);
      let hitCount = 0;
      for (let i = start; i < end; i++) {
        if (prices[i] > high) high = prices[i];
        if (prices[i] < low) low = prices[i];
        hitCount += hits[i];
      }
      if (tf === 1) {
        const hit = hits[start] === 1;
        high += hit ? 0.85 : 0.25;
        low -= hit ? 0.25 : 0.85;
      }
      candles.push({
        startIdx: start,
        endIdx: end - 1,
        drawId: start === end - 1 ? draws[start][1] : `${draws[start][1]}..${draws[end - 1][1]}`,
        date: draws[end - 1][0],
        open,
        high,
        low,
        close,
        vol: hitCount,
        result: draws[end - 1][2],
        drawCount: end - start,
        hitInPeriod: hitCount
      });
    }
  }

  return candles;
}

function toHeikinAshi(candles) {
  const ha = [];
  for (let i = 0; i < candles.length; i++) {
    const c = candles[i];
    const haC = (c.open + c.high + c.low + c.close) / 4;
    const haO = i === 0 ? (c.open + c.close) / 2 : (ha[i - 1].open + ha[i - 1].close) / 2;
    const haH = Math.max(c.high, haO, haC);
    const haL = Math.min(c.low, haO, haC);
    ha.push({ ...c, open: haO, high: haH, low: haL, close: haC });
  }
  return ha;
}

/* ==================== APPLICATION STATE ==================== */

const STATE = {
  game: '535',
  tf: 1,
  chartType: 'candle',
  ticker: 'INDEX', // 'INDEX' or 'B-09', 'ĐB-11', 'PW-39'
  indicators: { ma: true, bb: true, forecast: true, signals: true },
  oscillator: 'rsi', // 'rsi' | 'macd'
  strategy: 'hybrid',
  targetBand: 'multi', // 'multi' | 'free' | 'high' | 'low'
  predictions: { '535': [], '645': [], '655': [] },
  rollCounts: { '535': 1, '645': 1, '655': 1 },
  autoRolling: false,
  autoRollTimer: null,
  selectedSetIdx: 0,
  drawerTab: 'screener',
  btFilter: 'all',
  screenerFilter: 'all',
  screenerSearch: '',
  screenerSort: { col: 'recent', dir: 'desc' },
  historySearch: '',
  viewport: { start: 0, count: 80 },
  hoverIdx: null,
  hoverX: null,
  hoverY: null,
  isDragging: false,
  dragStartX: 0,
  dragStartOffset: 0
};

function getForecastSlots(isAtRight) {
  return (STATE.indicators.forecast && isAtRight) ? 6 : 0;
}

// Initialize predictions for all 3 games deterministically on load
function initAllPredictions(deterministic = true) {
  ['535', '645', '655'].forEach((g, idx) => {
    const seed = deterministic ? 20261123 + idx * 997 : null;
    STATE.predictions[g] = generatePredictions(g, STATE.strategy, 5, seed, STATE.targetBand);
  });
}

/* ==================== CHART RENDERER ==================== */

let chartSeriesCache = null;

function prepareChartSeries() {
  const rawCandles = buildCandles(STATE.game, STATE.tf, STATE.ticker);
  const plotCandles = STATE.chartType === 'ha' ? toHeikinAshi(rawCandles) : rawCandles;
  const closes = rawCandles.map(c => c.close);
  const ma7 = calcSMA(closes, 7);
  const ma20 = calcSMA(closes, 20);
  const ma50 = calcSMA(closes, 50);
  const bb = calcBollinger(closes, 20, 2);
  const rsi = calcRSI(closes, 14);
  const macd = calcMACD(closes, 12, 26, 9);

  chartSeriesCache = { rawCandles, plotCandles, closes, ma7, ma20, ma50, bb, rsi, macd };
  return chartSeriesCache;
}

function resetViewport(count = 80) {
  const s = chartSeriesCache || prepareChartSeries();
  const total = s.plotCandles.length;
  const c = count === 'all' ? total : Math.min(total, count);
  STATE.viewport.count = Math.max(15, c);
  STATE.viewport.start = Math.max(0, total - STATE.viewport.count);
}

function renderMainChart() {
  const canvas = document.getElementById('mainChart');
  const wrap = document.getElementById('chartWrap');
  if (!canvas || !wrap) return;

  const rect = wrap.getBoundingClientRect();
  if (rect.width < 40 || rect.height < 120) return;

  const dpr = window.devicePixelRatio || 1;
  const W = Math.floor(rect.width);
  const H = Math.floor(rect.height);
  if (canvas.width !== W * dpr || canvas.height !== H * dpr) {
    canvas.width = W * dpr;
    canvas.height = H * dpr;
  }

  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  // Background
  ctx.fillStyle = '#0b0e11';
  ctx.fillRect(0, 0, W, H);

  const series = chartSeriesCache || prepareChartSeries();
  const { rawCandles, plotCandles, ma7, ma20, ma50, bb, rsi, macd } = series;
  const total = plotCandles.length;
  if (total === 0) return;

  // Clamp viewport
  STATE.viewport.count = Math.max(15, Math.min(total, STATE.viewport.count));
  STATE.viewport.start = Math.max(0, Math.min(total - STATE.viewport.count, STATE.viewport.start));

  const startIdx = Math.floor(STATE.viewport.start);
  const endIdx = Math.min(total, startIdx + Math.ceil(STATE.viewport.count));
  const visCount = Math.max(1, endIdx - startIdx);

  const isAtRightEdge = endIdx >= total - 1;
  const forecastSlots = getForecastSlots(isAtRightEdge);

  const padLeft = 10;
  const axisRightW = 68;
  const axisBottomH = 24;
  const plotW = W - padLeft - axisRightW;
  const contentH = H - axisBottomH;

  // Pane Geometry
  const p1Top = 4;
  const p1H = Math.floor(contentH * 0.60);
  const p2Top = p1Top + p1H + 4;
  const p2H = Math.floor(contentH * 0.16);
  const p3Top = p2Top + p2H + 4;
  const p3H = contentH - p3Top - 2;

  const totalSlots = visCount + forecastSlots;
  const stepX = plotW / totalSlots;
  const candleW = Math.max(2, Math.min(18, stepX * 0.68));
  const xAt = visRelIdx => padLeft + (visRelIdx + 0.5) * stepX;

  // Compute Y range for Pane 1
  const isIndex = STATE.ticker === 'INDEX';
  const activePred = STATE.predictions[STATE.game][STATE.selectedSetIdx];
  const targetSum = activePred ? activePred.sum : null;

  let yMin = Infinity;
  let yMax = -Infinity;
  for (let i = startIdx; i < endIdx; i++) {
    const c = plotCandles[i];
    if (c.low < yMin) yMin = c.low;
    if (c.high > yMax) yMax = c.high;
    if (STATE.indicators.bb && bb.upper[i] !== null) {
      if (bb.upper[i] > yMax) yMax = bb.upper[i];
      if (bb.lower[i] < yMin) yMin = bb.lower[i];
    }
    if (STATE.indicators.ma) {
      if (ma7[i] !== null) { yMin = Math.min(yMin, ma7[i]); yMax = Math.max(yMax, ma7[i]); }
      if (ma20[i] !== null) { yMin = Math.min(yMin, ma20[i]); yMax = Math.max(yMax, ma20[i]); }
      if (ma50[i] !== null) { yMin = Math.min(yMin, ma50[i]); yMax = Math.max(yMax, ma50[i]); }
    }
  }
  if (isIndex && STATE.indicators.forecast) {
    const preds = STATE.predictions[STATE.game] || [];
    for (const p of preds) {
      if (p.sum < yMin) yMin = p.sum;
      if (p.sum > yMax) yMax = p.sum;
    }
  }
  if (!isFinite(yMin) || yMax <= yMin) { yMin = 0; yMax = 100; }
  const yPad = (yMax - yMin) * 0.11;
  yMin -= yPad;
  yMax += yPad;
  const yToPx1 = v => p1Top + ((yMax - v) / (yMax - yMin)) * p1H;
  const pxToY1 = py => yMax - ((py - p1Top) / p1H) * (yMax - yMin);

  // Subtle Grid & Right Axis Separator
  ctx.strokeStyle = 'rgba(36, 43, 61, 0.55)';
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(W - axisRightW, 0);
  ctx.lineTo(W - axisRightW, contentH);
  ctx.moveTo(0, contentH);
  ctx.lineTo(W, contentH);
  ctx.moveTo(0, p2Top - 2);
  ctx.lineTo(W - axisRightW, p2Top - 2);
  ctx.moveTo(0, p3Top - 2);
  ctx.lineTo(W - axisRightW, p3Top - 2);
  ctx.stroke();

  // Horizontal Grid + Price Labels on Pane 1
  ctx.font = '10px "JetBrains Mono", Consolas, monospace';
  ctx.textBaseline = 'middle';
  const gridLevels = 6;
  for (let g = 0; g <= gridLevels; g++) {
    const val = yMin + ((yMax - yMin) * g) / gridLevels;
    const py = Math.round(yToPx1(val)) + 0.5;
    if (py < p1Top + 8 || py > p1Top + p1H - 6) continue;
    ctx.strokeStyle = 'rgba(36, 43, 61, 0.45)';
    ctx.beginPath();
    ctx.moveTo(padLeft, py);
    ctx.lineTo(W - axisRightW, py);
    ctx.stroke();

    ctx.fillStyle = '#73809a';
    ctx.fillText(isIndex ? val.toFixed(0) : val.toFixed(1), W - axisRightW + 6, py);
  }

  // Vertical Date Gridlines
  const xStepGrid = Math.max(1, Math.floor(visCount / 7));
  ctx.textAlign = 'center';
  for (let r = 0; r < visCount; r += xStepGrid) {
    const idx = startIdx + r;
    const cx = Math.round(xAt(r)) + 0.5;
    ctx.strokeStyle = 'rgba(36, 43, 61, 0.35)';
    ctx.beginPath();
    ctx.moveTo(cx, p1Top);
    ctx.lineTo(cx, contentH);
    ctx.stroke();

    ctx.fillStyle = '#73809a';
    const dStr = rawCandles[idx].date;
    ctx.fillText(`${dStr.slice(8, 10)}/${dStr.slice(5, 7)}`, cx, contentH + 12);
  }
  ctx.textAlign = 'left';

  // Clip Pane 1
  ctx.save();
  ctx.beginPath();
  ctx.rect(padLeft, p1Top, plotW, p1H);
  ctx.clip();

  // Bollinger Bands Fill & Lines
  if (STATE.indicators.bb) {
    const validPts = [];
    for (let r = 0; r < visCount; r++) {
      const idx = startIdx + r;
      if (bb.upper[idx] !== null) validPts.push({ x: xAt(r), u: yToPx1(bb.upper[idx]), l: yToPx1(bb.lower[idx]) });
    }
    if (validPts.length > 1) {
      ctx.fillStyle = 'rgba(41, 98, 255, 0.08)';
      ctx.beginPath();
      ctx.moveTo(validPts[0].x, validPts[0].u);
      for (let k = 1; k < validPts.length; k++) ctx.lineTo(validPts[k].x, validPts[k].u);
      for (let k = validPts.length - 1; k >= 0; k--) ctx.lineTo(validPts[k].x, validPts[k].l);
      ctx.closePath();
      ctx.fill();

      ctx.strokeStyle = 'rgba(72, 130, 255, 0.48)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      validPts.forEach((p, k) => (k === 0 ? ctx.moveTo(p.x, p.u) : ctx.lineTo(p.x, p.u)));
      ctx.stroke();
      ctx.beginPath();
      validPts.forEach((p, k) => (k === 0 ? ctx.moveTo(p.x, p.l) : ctx.lineTo(p.x, p.l)));
      ctx.stroke();
    }
  }

  // Candles or Area
  if (STATE.chartType === 'area') {
    const grad = ctx.createLinearGradient(0, p1Top, 0, p1Top + p1H);
    grad.addColorStop(0, 'rgba(41, 98, 255, 0.36)');
    grad.addColorStop(1, 'rgba(41, 98, 255, 0.01)');
    ctx.beginPath();
    for (let r = 0; r < visCount; r++) {
      const cx = xAt(r);
      const cy = yToPx1(plotCandles[startIdx + r].close);
      if (r === 0) ctx.moveTo(cx, cy);
      else ctx.lineTo(cx, cy);
    }
    ctx.strokeStyle = '#4f8bff';
    ctx.lineWidth = 2;
    ctx.stroke();

    ctx.lineTo(xAt(visCount - 1), p1Top + p1H);
    ctx.lineTo(xAt(0), p1Top + p1H);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
  } else {
    for (let r = 0; r < visCount; r++) {
      const c = plotCandles[startIdx + r];
      const cx = xAt(r);
      const isBull = c.close >= c.open;
      const col = isBull ? '#26a69a' : '#ef5350';
      const yO = yToPx1(c.open);
      const yC = yToPx1(c.close);
      const yH = yToPx1(c.high);
      const yL = yToPx1(c.low);

      ctx.strokeStyle = col;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(cx) + 0.5, yH);
      ctx.lineTo(Math.round(cx) + 0.5, yL);
      ctx.stroke();

      const bodyTop = Math.min(yO, yC);
      const bodyH = Math.max(1.5, Math.abs(yO - yC));
      ctx.fillStyle = col;
      ctx.fillRect(cx - candleW / 2, bodyTop, candleW, bodyH);
    }
  }

  // MA Lines
  if (STATE.indicators.ma) {
    const drawMA = (arr, color) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.3;
      ctx.beginPath();
      let started = false;
      for (let r = 0; r < visCount; r++) {
        const v = arr[startIdx + r];
        if (v === null) continue;
        const x = xAt(r);
        const y = yToPx1(v);
        if (!started) { ctx.moveTo(x, y); started = true; }
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    };
    drawMA(ma7, '#00bcd4');
    drawMA(ma20, '#ffb74d');
    drawMA(ma50, '#ab47bc');
  }

  // RSI Extremes Signals on Chart
  if (STATE.indicators.signals) {
    for (let r = 0; r < visCount; r++) {
      const idx = startIdx + r;
      const rv = rsi[idx];
      if (rv === null) continue;
      const prevRv = idx > 0 ? rsi[idx - 1] : null;
      const cx = xAt(r);
      if (rv < 32 && (prevRv === null || prevRv >= 32)) {
        const py = Math.min(p1Top + p1H - 10, yToPx1(plotCandles[idx].low) + 12);
        ctx.fillStyle = '#00c087';
        ctx.beginPath();
        ctx.moveTo(cx, py - 6);
        ctx.lineTo(cx - 4, py + 2);
        ctx.lineTo(cx + 4, py + 2);
        ctx.closePath();
        ctx.fill();
      } else if (rv > 68 && (prevRv === null || prevRv <= 68)) {
        const py = Math.max(p1Top + 10, yToPx1(plotCandles[idx].high) - 12);
        ctx.fillStyle = '#f6465d';
        ctx.beginPath();
        ctx.moveTo(cx, py + 6);
        ctx.lineTo(cx - 4, py - 2);
        ctx.lineTo(cx + 4, py - 2);
        ctx.closePath();
        ctx.fill();
      }
    }
  }

  // Target Sum Horizontal Line & Multi-Target Analyst Forecast Fan
  if (STATE.indicators.forecast) {
    const lastIdx = total - 1;
    const lastClose = plotCandles[lastIdx].close;
    const lastX = xAt(visCount - 1);
    const lastY = yToPx1(lastClose);
    const preds = STATE.predictions[STATE.game] || [];

    if (isIndex && preds.length > 0) {
      if (targetSum !== null) {
        const ty = yToPx1(targetSum);
        ctx.save();
        ctx.setLineDash([5, 4]);
        ctx.strokeStyle = 'rgba(240, 185, 11, 0.78)';
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(padLeft, ty);
        ctx.lineTo(W - axisRightW, ty);
        ctx.stroke();
        ctx.restore();
      }

      if (forecastSlots > 0) {
        const endX = xAt(visCount - 1 + forecastSlots - 1.9);
        const minSum = Math.min(...preds.map(p => p.sum));
        const maxSum = Math.max(...preds.map(p => p.sum));
        const fanTop = yToPx1(maxSum);
        const fanBot = yToPx1(minSum);

        const coneGrad = ctx.createLinearGradient(lastX, 0, endX, 0);
        coneGrad.addColorStop(0, 'rgba(41, 98, 255, 0.22)');
        coneGrad.addColorStop(1, 'rgba(240, 185, 11, 0.06)');
        ctx.fillStyle = coneGrad;
        ctx.beginPath();
        ctx.moveTo(lastX, lastY);
        ctx.lineTo(endX, fanTop);
        ctx.lineTo(endX, fanBot);
        ctx.closePath();
        ctx.fill();

        // Prepare label positions sorted top-to-bottom with vertical collision spacing
        const nodes = preds.map((p, idx) => ({
          idx,
          sum: p.sum,
          y: yToPx1(p.sum),
          selected: idx === STATE.selectedSetIdx,
          bull: p.sum >= lastClose
        }));
        const placedYs = [];
        nodes
          .slice()
          .sort((a, b) => a.y - b.y)
          .forEach(node => {
            let ly = Math.max(p1Top + 10, Math.min(p1Top + p1H - 10, node.y));
            for (const py of placedYs) {
              if (Math.abs(ly - py) < 12) ly = py + 12;
            }
            node.labelY = Math.min(p1Top + p1H - 8, ly);
            placedYs.push(node.labelY);
          });

        // Draw non-selected rays first
        nodes.filter(n => !n.selected).forEach(node => {
          const rayCol = node.bull ? 'rgba(38, 166, 154, 0.72)' : 'rgba(239, 83, 80, 0.72)';
          ctx.save();
          ctx.setLineDash([3, 3]);
          ctx.strokeStyle = rayCol;
          ctx.lineWidth = 1.1;
          ctx.beginPath();
          ctx.moveTo(lastX, lastY);
          ctx.lineTo(endX, node.y);
          ctx.stroke();
          ctx.restore();

          ctx.fillStyle = rayCol;
          ctx.beginPath();
          ctx.arc(endX, node.y, 2.8, 0, Math.PI * 2);
          ctx.fill();

          ctx.font = 'bold 9px "JetBrains Mono", monospace';
          ctx.textBaseline = 'middle';
          ctx.fillStyle = node.bull ? '#26a69a' : '#ef5350';
          ctx.fillText(`B${node.idx + 1}`, endX + 5, node.labelY);
        });

        // Draw selected set gold ray on top
        const selNode = nodes.find(n => n.selected);
        if (selNode) {
          ctx.save();
          ctx.setLineDash([4, 3]);
          ctx.strokeStyle = '#f0b90b';
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.moveTo(lastX, lastY);
          ctx.lineTo(endX, selNode.y);
          ctx.stroke();
          ctx.restore();

          ctx.fillStyle = '#f0b90b';
          ctx.beginPath();
          ctx.arc(endX, selNode.y, 4.2, 0, Math.PI * 2);
          ctx.fill();

          ctx.font = 'bold 9px "JetBrains Mono", monospace';
          ctx.textBaseline = 'middle';
          ctx.fillStyle = '#f0b90b';
          ctx.fillText(`★B${selNode.idx + 1}`, endX + 5, selNode.labelY);
        }
      }
    } else if (!isIndex && forecastSlots > 0) {
      const maVal = ma20[lastIdx] ?? lastClose;
      const targetVal = lastClose + (maVal - lastClose) * 0.35;
      const endX = xAt(visCount - 1 + forecastSlots - 1.2);
      const bandHi = yToPx1(targetVal + 2.2);
      const bandLo = yToPx1(targetVal - 2.2);
      ctx.fillStyle = 'rgba(0, 192, 135, 0.14)';
      ctx.beginPath();
      ctx.moveTo(lastX, lastY);
      ctx.lineTo(endX, bandHi);
      ctx.lineTo(endX, bandLo);
      ctx.closePath();
      ctx.fill();

      ctx.save();
      ctx.setLineDash([4, 3]);
      ctx.strokeStyle = '#00c087';
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(lastX, lastY);
      ctx.lineTo(endX, yToPx1(targetVal));
      ctx.stroke();
      ctx.restore();
    }
  }

  ctx.restore(); // end Pane 1 clip

  // Current Close & Target Right-Axis Pills
  const latestC = plotCandles[total - 1];
  const isLatestBull = latestC.close >= latestC.open;
  const closeY = Math.max(p1Top + 8, Math.min(p1Top + p1H - 8, yToPx1(latestC.close)));
  drawAxisTag(ctx, W - axisRightW + 2, closeY, axisRightW - 4,
    isIndex ? latestC.close.toFixed(0) : latestC.close.toFixed(1),
    isLatestBull ? '#26a69a' : '#ef5350', '#fff');

  if (isIndex && targetSum !== null && STATE.indicators.forecast) {
    const targetY = Math.max(p1Top + 8, Math.min(p1Top + p1H - 8, yToPx1(targetSum)));
    if (Math.abs(targetY - closeY) > 16) {
      drawAxisTag(ctx, W - axisRightW + 2, targetY, axisRightW - 4,
        `M${targetSum}`, '#f0b90b', '#121004');
    }
  }

  // ==================== PANE 2: VOLUME / SPREAD HISTOGRAM ====================
  let volMax = 1;
  for (let i = startIdx; i < endIdx; i++) {
    if (rawCandles[i].vol > volMax) volMax = rawCandles[i].vol;
  }
  ctx.fillStyle = '#5d677e';
  ctx.font = '9px "JetBrains Mono", monospace';
  ctx.fillText(isIndex ? 'BIÊN ĐỘ' : 'SỐ LẦN VỀ', padLeft + 4, p2Top + 10);

  for (let r = 0; r < visCount; r++) {
    const idx = startIdx + r;
    const c = plotCandles[idx];
    const v = rawCandles[idx].vol;
    const barH = Math.max(1, (v / volMax) * (p2H - 14));
    const cx = xAt(r);
    ctx.fillStyle = c.close >= c.open ? 'rgba(38, 166, 154, 0.55)' : 'rgba(239, 83, 80, 0.55)';
    ctx.fillRect(cx - candleW / 2, p2Top + p2H - barH, candleW, barH);
  }
  ctx.fillStyle = '#73809a';
  ctx.fillText(String(volMax), W - axisRightW + 6, p2Top + 10);

  // ==================== PANE 3: RSI(14) OR MACD ====================
  ctx.save();
  ctx.beginPath();
  ctx.rect(padLeft, p3Top, plotW, p3H);
  ctx.clip();

  if (STATE.oscillator === 'rsi') {
    const yRsi = val => p3Top + 6 + ((100 - val) / 100) * (p3H - 12);
    const y70 = yRsi(70);
    const y30 = yRsi(30);
    ctx.fillStyle = 'rgba(41, 98, 255, 0.06)';
    ctx.fillRect(padLeft, y70, plotW, y30 - y70);

    ctx.save();
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = 'rgba(239, 83, 80, 0.55)';
    ctx.beginPath(); ctx.moveTo(padLeft, y70); ctx.lineTo(W - axisRightW, y70); ctx.stroke();
    ctx.strokeStyle = 'rgba(38, 166, 154, 0.55)';
    ctx.beginPath(); ctx.moveTo(padLeft, y30); ctx.lineTo(W - axisRightW, y30); ctx.stroke();
    ctx.restore();

    ctx.strokeStyle = '#ab47bc';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let started = false;
    for (let r = 0; r < visCount; r++) {
      const rv = rsi[startIdx + r];
      if (rv === null) continue;
      const x = xAt(r);
      const y = yRsi(rv);
      if (!started) { ctx.moveTo(x, y); started = true; }
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.restore();

    ctx.fillStyle = '#8c96ad';
    ctx.fillText('RSI(14)', padLeft + 4, p3Top + 10);
    ctx.fillStyle = '#ef5350';
    ctx.fillText('70', W - axisRightW + 6, y70);
    ctx.fillStyle = '#26a69a';
    ctx.fillText('30', W - axisRightW + 6, y30);
  } else {
    let mMax = 0.001;
    for (let i = startIdx; i < endIdx; i++) {
      if (macd.macd[i] !== null) mMax = Math.max(mMax, Math.abs(macd.macd[i]));
      if (macd.signal[i] !== null) mMax = Math.max(mMax, Math.abs(macd.signal[i]));
      if (macd.hist[i] !== null) mMax = Math.max(mMax, Math.abs(macd.hist[i]));
    }
    const midY = p3Top + p3H / 2;
    const scale = (p3H * 0.42) / mMax;
    ctx.strokeStyle = 'rgba(140, 150, 173, 0.25)';
    ctx.beginPath(); ctx.moveTo(padLeft, midY); ctx.lineTo(W - axisRightW, midY); ctx.stroke();

    for (let r = 0; r < visCount; r++) {
      const hv = macd.hist[startIdx + r];
      if (hv === null) continue;
      const cx = xAt(r);
      const bh = Math.abs(hv) * scale;
      ctx.fillStyle = hv >= 0 ? 'rgba(38, 166, 154, 0.65)' : 'rgba(239, 83, 80, 0.65)';
      ctx.fillRect(cx - candleW / 2, hv >= 0 ? midY - bh : midY, candleW, Math.max(1, bh));
    }
    const drawLine = (arr, color) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.3;
      ctx.beginPath();
      let st = false;
      for (let r = 0; r < visCount; r++) {
        const v = arr[startIdx + r];
        if (v === null) continue;
        const x = xAt(r);
        const y = midY - v * scale;
        if (!st) { ctx.moveTo(x, y); st = true; } else ctx.lineTo(x, y);
      }
      ctx.stroke();
    };
    drawLine(macd.macd, '#2962ff');
    drawLine(macd.signal, '#ffb74d');
    ctx.restore();

    ctx.fillStyle = '#8c96ad';
    ctx.fillText('MACD(12,26,9)', padLeft + 4, p3Top + 10);
    ctx.fillStyle = '#73809a';
    ctx.fillText(mMax.toFixed(1), W - axisRightW + 6, p3Top + 10);
  }

  // ==================== CROSSHAIR & HUD ====================
  let hudIdx = total - 1;
  if (STATE.hoverIdx !== null && STATE.hoverIdx >= startIdx && STATE.hoverIdx < endIdx) {
    hudIdx = STATE.hoverIdx;
    const rel = hudIdx - startIdx;
    const cx = Math.round(xAt(rel)) + 0.5;
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = 'rgba(180, 194, 224, 0.55)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx, p1Top);
    ctx.lineTo(cx, contentH);
    if (STATE.hoverY !== null && STATE.hoverY >= p1Top && STATE.hoverY <= p1Top + p1H) {
      const cy = Math.round(STATE.hoverY) + 0.5;
      ctx.moveTo(padLeft, cy);
      ctx.lineTo(W - axisRightW, cy);
    }
    ctx.stroke();
    ctx.restore();

    // X-axis date tag
    const cHover = rawCandles[hudIdx];
    drawAxisTag(ctx, Math.max(4, Math.min(W - axisRightW - 72, cx - 36)), contentH + 3, 72, fmtDateVN(cHover.date), '#2962ff', '#fff');

    // Y-axis crosshair value tag
    if (STATE.hoverY !== null && STATE.hoverY >= p1Top && STATE.hoverY <= p1Top + p1H) {
      const yVal = pxToY1(STATE.hoverY);
      drawAxisTag(ctx, W - axisRightW + 2, STATE.hoverY, axisRightW - 4,
        isIndex ? yVal.toFixed(0) : yVal.toFixed(1), '#333e59', '#fff');
    }
  }

  updateChartHud(hudIdx, series);
}

function drawAxisTag(ctx, x, centerY, w, text, bg, fg) {
  const h = 16;
  const y = centerY - h / 2;
  ctx.fillStyle = bg;
  ctx.beginPath();
  ctx.roundRect ? ctx.roundRect(x, y, w, h, 3) : ctx.rect(x, y, w, h);
  ctx.fill();
  ctx.fillStyle = fg;
  ctx.font = 'bold 10px "JetBrains Mono", Consolas, monospace';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, x + w / 2, centerY + 0.5);
  ctx.textAlign = 'left';
}

function updateChartHud(idx, series) {
  const hud = document.getElementById('chartHud');
  const { rawCandles, ma7, ma20, ma50, bb, rsi } = series;
  const c = rawCandles[idx];
  const prevC = idx > 0 ? rawCandles[idx - 1].close : c.open;
  const chg = c.close - prevC;
  const pct = prevC !== 0 ? (chg / Math.abs(prevC)) * 100 : 0;
  const isUp = chg >= 0;
  const isIndex = STATE.ticker === 'INDEX';
  const dec = isIndex ? 0 : 1;
  const cfg = GAME_CONFIG[STATE.game];

  const mainBalls = c.result.slice(0, cfg.mainCount).map(pad2).join('-');
  const spBall = cfg.specialMax > 0 ? ` | ${cfg.specialLabel}:${pad2(c.result[cfg.mainCount])}` : '';

  const maHtml = STATE.indicators.ma
    ? `<span class="hud-kv"><span style="color:#00bcd4;">MA7</span> <span class="hud-v">${ma7[idx] !== null ? ma7[idx].toFixed(1) : '--'}</span></span>
       <span class="hud-kv"><span style="color:#ffb74d;">MA20</span> <span class="hud-v">${ma20[idx] !== null ? ma20[idx].toFixed(1) : '--'}</span></span>
       <span class="hud-kv"><span style="color:#ab47bc;">MA50</span> <span class="hud-v">${ma50[idx] !== null ? ma50[idx].toFixed(1) : '--'}</span></span>`
    : '';
  const bbHtml = (STATE.indicators.bb && bb.upper[idx] !== null)
    ? `<span class="hud-kv"><span style="color:#70a5ff;">BB</span> <span class="hud-v">${bb.lower[idx].toFixed(1)}–${bb.upper[idx].toFixed(1)}</span></span>`
    : '';
  const rsiHtml = rsi[idx] !== null
    ? `<span class="hud-kv"><span style="color:#d68be3;">RSI14</span> <span class="hud-v">${rsi[idx].toFixed(1)}</span></span>`
    : '';

  hud.innerHTML = `
    <div class="hud-row">
      <span class="hud-kv"><span class="hud-k">Kỳ</span> <span class="hud-v" style="color:var(--gold);">#${c.drawId}</span></span>
      <span class="hud-kv"><span class="hud-k">Ngày</span> <span class="hud-v">${fmtDateVN(c.date)}</span></span>
      <span class="hud-kv"><span class="hud-k">O</span><span class="hud-v">${c.open.toFixed(dec)}</span></span>
      <span class="hud-kv"><span class="hud-k">H</span><span class="hud-v">${c.high.toFixed(dec)}</span></span>
      <span class="hud-kv"><span class="hud-k">L</span><span class="hud-v">${c.low.toFixed(dec)}</span></span>
      <span class="hud-kv"><span class="hud-k">C</span><span class="hud-v ${isUp ? 'up' : 'down'}">${c.close.toFixed(dec)}</span></span>
      <span class="hud-v ${isUp ? 'up' : 'down'}">${isUp ? '+' : ''}${chg.toFixed(dec)} (${isUp ? '+' : ''}${pct.toFixed(1)}%)</span>
    </div>
    <div class="hud-row">
      <span class="hud-kv"><span class="hud-k">KQ</span> <span class="hud-v">${mainBalls}${spBall}</span></span>
      ${maHtml} ${bbHtml} ${rsiHtml}
    </div>
  `;
}

/* ==================== UI RENDERING ==================== */

function renderTickerTape() {
  const el = document.getElementById('tickerTape');
  el.innerHTML = ['535', '645', '655'].map(g => {
    const data = analyzeGame(g);
    const cfg = data.cfg;
    const last = data.draws[data.nDraws - 1];
    const lastSum = data.sums[data.nDraws - 1];
    const prevSum = data.nDraws > 1 ? data.sums[data.nDraws - 2] : lastSum;
    const pct = prevSum ? ((lastSum - prevSum) / prevSum) * 100 : 0;
    const up = pct >= 0;

    const mainBalls = last[2].slice(0, cfg.mainCount).map(n => `<span class="mini-ball">${pad2(n)}</span>`).join('');
    const spBall = cfg.specialMax > 0 ? `<span class="mini-ball sp">${pad2(last[2][cfg.mainCount])}</span>` : '';

    const pred1 = STATE.predictions[g][0];
    const predTxt = pred1
      ? pred1.main.map(pad2).join('-') + (pred1.sp !== null ? `|${cfg.specialLabel}${pad2(pred1.sp)}` : '')
      : '';

    return `
      <div class="ticker-item ${STATE.game === g ? 'active' : ''}" data-game="${g}">
        <div class="ticker-left">
          <span class="ticker-sym">${cfg.code}</span>
          <span class="ticker-draw mono">#${last[1]}</span>
          <div class="ticker-balls">${mainBalls}${spBall}</div>
        </div>
        <div class="ticker-right">
          <div class="ticker-sum-row">
            <span>Σ ${lastSum}</span>
            <span class="${up ? 'up' : 'down'}">${up ? '▲' : '▼'} ${Math.abs(pct).toFixed(1)}%</span>
          </div>
          <div class="ticker-pred-preview">Top #1: <span>${predTxt}</span></div>
        </div>
      </div>
    `;
  }).join('');

  el.querySelectorAll('.ticker-item').forEach(node => {
    node.addEventListener('click', () => switchGame(node.dataset.game));
  });
}

function renderSymbolBadge() {
  const cfg = GAME_CONFIG[STATE.game];
  const badge = document.getElementById('symbolBadge');
  const label = document.getElementById('symbolLabel');
  const btnBack = document.getElementById('btnBackIndex');
  if (STATE.ticker === 'INDEX') {
    badge.classList.remove('ball-mode');
    label.textContent = cfg.indexTitle;
    btnBack.classList.remove('visible');
  } else {
    badge.classList.add('ball-mode');
    const isSp = STATE.ticker.startsWith('ĐB') || STATE.ticker.startsWith('PW');
    label.textContent = `${cfg.code} • ${STATE.ticker} (${isSp ? 'Số ' + cfg.specialLabel : 'Số chính'})`;
    btnBack.classList.add('visible');
  }
}

function renderPredictionPanel() {
  const data = analyzeGame(STATE.game);
  const cfg = data.cfg;
  document.getElementById('predGameTag').textContent = `${cfg.code} • ${cfg.name}`;
  const rc = STATE.rollCounts[STATE.game] || 1;
  const rollBadge = document.getElementById('rollCountBadge');
  if (rollBadge) rollBadge.textContent = `#${rc}`;
  const ROLL_BENCHMARKS = {
    '535': { med: 2290044, mean: 3676605 },
    '645': { med: 4328112, mean: 7063518 },
    '655': { med: 20094111, mean: 28989675 }
  };
  const bm = ROLL_BENCHMARKS[STATE.game] || ROLL_BENCHMARKS['535'];
  const totalTicketsRolled = rc * 5;
  const remMed = Math.max(0, bm.med - totalTicketsRolled);
  const pctMed = ((totalTicketsRolled / bm.med) * 100).toFixed(3);
  const rollStatusBar = document.getElementById('rollStatusBar');
  if (rollStatusBar) {
    rollStatusBar.innerHTML = `
      <span>🎲 Đã roll: <strong class="mono">#${rc.toLocaleString('vi-VN')}</strong> lượt (<strong class="mono">${totalTicketsRolled.toLocaleString('vi-VN')}</strong> vé)</span>
      <span style="color:var(--text-secondary);">Mốc TV Độc Đắc: <strong class="mono">${bm.med.toLocaleString('vi-VN')}</strong> • Còn <strong class="mono">${remMed.toLocaleString('vi-VN')}</strong> vé (${pctMed}%)</span>
    `;
  }

  const ni = data.nextInfo;
  document.getElementById('nextDrawBanner').innerHTML = `
    <div class="nd-top">
      <span class="nd-id">${cfg.icon} Kỳ dự đoán #${ni.nextId}</span>
      <span class="nd-schedule">${ni.nextDateText}</span>
    </div>
    <div class="nd-sub">
      <span>Lịch quay: ${cfg.scheduleLabel}</span>
      <span>Kỳ gần nhất: <strong class="mono">${ni.lastText}</strong></span>
    </div>
  `;

  const STRAT_LABELS = {
    hybrid: 'Tổng hợp',
    hot: 'Số nóng',
    gap: 'Số gan',
    pair: 'Theo cặp'
  };
  const BAND_LABELS = {
    multi: 'Đa vùng',
    free: 'Tự do',
    high: 'Tổng cao',
    low: 'Tổng thấp'
  };
  const advEl = document.getElementById('advSummaryText');
  if (advEl) {
    advEl.textContent = `${STRAT_LABELS[STATE.strategy] || STATE.strategy} • ${BAND_LABELS[STATE.targetBand] || STATE.targetBand} ▾`;
  }

  const sets = STATE.predictions[STATE.game];
  const listEl = document.getElementById('predSetsList');
  listEl.innerHTML = sets.map((s, idx) => {
    const selected = idx === STATE.selectedSetIdx ? 'selected' : '';
    const heroCls = idx === 0 ? 'hero-pick' : '';
    const balls = s.main.map(n => `<span class="ball">${pad2(n)}</span>`).join('');
    const spHtml = s.sp !== null
      ? `<span class="ball-sep">|</span><span class="ball ${cfg.specialClass}" title="${cfg.specialLabel}">${pad2(s.sp)}</span>`
      : '';
    const scHtml = s.scenario ? `<span class="sc-pill ${s.scenario.cls}">${s.scenario.label}</span>` : '';
    const titleTxt = idx === 0 ? '⭐ ĐỀ XUẤT SỐ 1' : `Dự phòng ${idx + 1}`;
    return `
      <div class="pred-card ${heroCls} ${selected}" data-idx="${idx}">
        <div class="pred-card-head">
          <span class="pred-label">${titleTxt} ${scHtml}</span>
          <div style="display:flex;align-items:center;gap:4px;">
            <span class="pred-score-pill">KT: ${s.ktScore}</span>
            <button class="btn-copy-one" title="Lưu vé này vào tab Backtest" onclick="event.stopPropagation(); savePredToBacktest('${STATE.game}', ${idx})">📌</button>
            <button class="btn-copy-one" title="Copy riêng bộ này" onclick="event.stopPropagation(); copySingleSet('${STATE.game}', ${idx})">📋</button>
          </div>
        </div>
        <div class="balls-row">${balls}${spHtml}</div>
        <div class="pred-meta">
          <span>Tổng: <strong>${s.sum}</strong></span>
          <span class="bb-tag ${s.bbStatus.cls}">${s.bbStatus.text}</span>
          <span>C/L: ${s.evens}/${s.odds}</span>
          <span>T/C: ${s.lows}/${s.highs}</span>
        </div>
      </div>
    `;
  }).join('');

  listEl.querySelectorAll('.pred-card').forEach(card => {
    card.addEventListener('click', () => {
      STATE.selectedSetIdx = parseInt(card.dataset.idx, 10);
      renderPredictionPanel();
      renderMainChart();
      renderWatchlist();
      renderScreener();
      if (STATE.drawerTab === 'quant') renderQuantCharts();
    });
  });
}

function renderGauge() {
  const data = analyzeGame(STATE.game);
  const n = data.nDraws;
  const lastSum = data.sums[n - 1];
  const ma20Val = calcSMA(data.sums, 20)[n - 1] ?? data.sumMean;
  const bbU = data.indexBB.upper[n - 1] ?? (data.sumMean + 2 * data.sumStd);
  const bbL = data.indexBB.lower[n - 1] ?? (data.sumMean - 2 * data.sumStd);
  const rsiNow = data.indexRSI[n - 1] ?? 50;

  // Score -100 (oversold/low sum -> bounce up) to +100 (overbought/high sum -> pullback)
  const bbPos = (lastSum - ma20Val) / Math.max((bbU - bbL) / 2, 1);
  const score = Math.max(-1, Math.min(1, bbPos * 0.55 + ((rsiNow - 50) / 50) * 0.45));
  const angleDeg = score * 76; // -76 to +76 deg

  let verdict = 'TRUNG TÍNH';
  let vColor = '#8c96ad';
  let desc = 'Tổng kỳ gần nhất dao động cân bằng quanh MA20.';
  if (score <= -0.55) {
    verdict = 'QUÁ BÁN • KỲ VỌNG HỒI TỔNG';
    vColor = '#00c087';
    desc = 'Tổng điểm đang ở vùng đáy Bollinger; xác suất hồi về trung bình tăng.';
  } else if (score <= -0.18) {
    verdict = 'TÍCH LŨY TỔNG THẤP';
    vColor = '#26a69a';
    desc = 'Tổng hơi thấp hơn MA20, ưu tiên bộ số tổng trung bình-cao.';
  } else if (score >= 0.55) {
    verdict = 'QUÁ MUA • KỲ VỌNG HẠ TỔNG';
    vColor = '#f6465d';
    desc = 'Tổng điểm đang chạm dải trên Bollinger; cân nhắc bộ số tổng vừa.';
  } else if (score >= 0.18) {
    verdict = 'ĐỘNG LƯỢNG TĂNG TỔNG';
    vColor = '#f0b90b';
    desc = 'Tổng kỳ gần nhất cao hơn MA20, momentum tổng đang dương.';
  }

  const rad = ((angleDeg - 90) * Math.PI) / 180;
  const nx = 66 + Math.cos(rad) * 44;
  const ny = 64 + Math.sin(rad) * 44;

  document.getElementById('gaugeWrap').innerHTML = `
    <svg class="gauge-svg" viewBox="0 0 132 76">
      <path d="M 16 64 A 50 50 0 0 1 40 21" fill="none" stroke="#00c087" stroke-width="8" stroke-linecap="round"/>
      <path d="M 43 19 A 50 50 0 0 1 89 19" fill="none" stroke="#4f8bff" stroke-width="8"/>
      <path d="M 92 21 A 50 50 0 0 1 116 64" fill="none" stroke="#f6465d" stroke-width="8" stroke-linecap="round"/>
      <line x1="66" y1="64" x2="${nx.toFixed(1)}" y2="${ny.toFixed(1)}" stroke="#f0b90b" stroke-width="2.5" stroke-linecap="round"/>
      <circle cx="66" cy="64" r="4.5" fill="#f0b90b"/>
      <text x="10" y="73" fill="#00c087" font-size="8" font-weight="bold">THẤP</text>
      <text x="58" y="10" fill="#8c96ad" font-size="8" font-weight="bold">TB</text>
      <text x="102" y="73" fill="#f6465d" font-size="8" font-weight="bold">CAO</text>
    </svg>
    <div class="gauge-info">
      <div class="gauge-verdict" style="color:${vColor};">${verdict}</div>
      <div style="font-size:10px;color:var(--text-secondary);line-height:1.35;">${desc}</div>
      <div class="gauge-stats">
        <div class="gs-box"><span>Tổng cuối</span><strong>${lastSum}</strong></div>
        <div class="gs-box"><span>MA20</span><strong>${ma20Val.toFixed(1)}</strong></div>
        <div class="gs-box"><span>RSI(14)</span><strong>${rsiNow.toFixed(1)}</strong></div>
      </div>
    </div>
  `;
}

function renderWatchlist() {
  const data = analyzeGame(STATE.game);
  const pred = STATE.predictions[STATE.game][STATE.selectedSetIdx];
  const predMainSet = new Set(pred ? pred.main : []);
  const predSp = pred ? pred.sp : null;

  const mainRows = data.screenerRows.filter(r => !r.isSpecial);
  const topHot = mainRows.slice().sort((a, b) => b.recent - a.recent || b.total - a.total).slice(0, 5);
  const topGan = mainRows.slice().sort((a, b) => b.gap - a.gap).slice(0, 4);
  const spTop = data.screenerRows.filter(r => r.isSpecial).sort((a, b) => b.recent - a.recent || b.gap - a.gap).slice(0, 3);

  const merged = [];
  const used = new Set();
  [...topHot, ...topGan, ...spTop].forEach(r => {
    if (!used.has(r.id)) { used.add(r.id); merged.push(r); }
  });

  const el = document.getElementById('watchlistGrid');
  el.innerHTML = merged.map(r => {
    const inPred = r.isSpecial ? (predSp === r.num) : predMainSet.has(r.num);
    const isActive = STATE.ticker === r.id;
    const deltaUp = r.delta >= 0;
    return `
      <div class="wl-row ${isActive ? 'active-ticker' : ''} ${inPred ? 'in-pred' : ''}" data-ticker="${r.id}">
        <span class="mono" style="font-weight:700;color:${r.isSpecial ? 'var(--gold)' : '#fff'};">${r.id}</span>
        <span class="mono">${r.price.toFixed(1)} <small class="${deltaUp ? 'up' : 'down'}">${deltaUp ? '+' : ''}${r.delta.toFixed(1)}</small></span>
        <span class="mono" style="text-align:right;">${r.recent}</span>
        <span class="mono" style="text-align:right;color:${r.gap >= 12 ? 'var(--gold)' : 'var(--text-secondary)'};">${r.gap}</span>
        <span class="sig-pill ${r.signal.cls}">${r.signal.label.split(' ')[0]}</span>
      </div>
    `;
  }).join('');

  el.querySelectorAll('.wl-row').forEach(node => {
    node.addEventListener('click', () => selectTicker(node.dataset.ticker));
  });
}

function makeSparklineSVG(vals, color) {
  const w = 78, h = 20;
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const rng = max - min || 1;
  const pts = vals.map((v, i) => {
    const x = (i / Math.max(vals.length - 1, 1)) * (w - 4) + 2;
    const y = h - 2 - ((v - min) / rng) * (h - 4);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polyline fill="none" stroke="${color}" stroke-width="1.5" points="${pts}"/></svg>`;
}

function renderScreener() {
  const data = analyzeGame(STATE.game);
  const cfg = data.cfg;
  const chipSp = document.getElementById('chipSpecial');
  chipSp.style.display = cfg.specialMax > 0 ? 'inline-block' : 'none';
  if (cfg.specialMax > 0) chipSp.textContent = `Số ${cfg.specialLabel}`;
  if (cfg.specialMax === 0 && STATE.screenerFilter === 'special') STATE.screenerFilter = 'all';

  const pred = STATE.predictions[STATE.game][STATE.selectedSetIdx];
  const predMain = new Set(pred ? pred.main : []);
  const predSp = pred ? pred.sp : null;

  let rows = data.screenerRows.slice();
  if (STATE.screenerFilter === 'main') rows = rows.filter(r => !r.isSpecial);
  else if (STATE.screenerFilter === 'special') rows = rows.filter(r => r.isSpecial);
  else if (STATE.screenerFilter === 'buy') rows = rows.filter(r => r.signal.cls === 'sig-buy');
  else if (STATE.screenerFilter === 'oversold') rows = rows.filter(r => r.signal.cls === 'sig-os');

  const q = STATE.screenerSearch.trim().toLowerCase();
  if (q) rows = rows.filter(r => r.id.toLowerCase().includes(q) || r.code.toLowerCase().includes(q));

  const { col, dir } = STATE.screenerSort;
  const mul = dir === 'asc' ? 1 : -1;
  rows.sort((a, b) => {
    if (col === 'code') return a.id.localeCompare(b.id) * mul;
    if (col === 'signal') return (a.signal.rank - b.signal.rank) * mul;
    return (a[col] - b[col]) * mul;
  });

  document.getElementById('drawerSummary').textContent =
    `${cfg.name} • ${data.nDraws} kỳ quay (${fmtDateVN(data.draws[0][0])} → ${fmtDateVN(data.draws[data.nDraws - 1][0])})`;

  const tbody = document.getElementById('screenerBody');
  tbody.innerHTML = rows.map(r => {
    const inPred = r.isSpecial ? (predSp === r.num) : predMain.has(r.num);
    const isActive = STATE.ticker === r.id;
    const up = r.delta >= 0;
    const spColor = r.spark[r.spark.length - 1] >= r.spark[0] ? '#26a69a' : '#ef5350';
    return `
      <tr class="${inPred ? 'row-pred' : ''} ${isActive ? 'row-active' : ''}" data-ticker="${r.id}">
        <td>
          <span class="mini-ball ${r.isSpecial ? 'sp' : ''}" style="margin-right:6px;">${pad2(r.num)}</span>
          <strong class="mono">${r.id}</strong>
          ${inPred ? '<span style="color:var(--gold);font-size:10px;margin-left:4px;">★</span>' : ''}
        </td>
        <td class="mono">${r.price.toFixed(1)} <span class="${up ? 'up' : 'down'}" style="font-size:10px;">(${up ? '+' : ''}${r.delta.toFixed(1)})</span></td>
        <td class="mono">${r.total}</td>
        <td class="mono"><strong>${r.recent}</strong></td>
        <td class="mono" style="color:${r.gap >= 12 ? 'var(--gold)' : 'var(--text-primary)'};">${r.gap}</td>
        <td class="mono" style="color:${r.rsi > 65 ? '#00c087' : (r.rsi < 35 ? '#f0b90b' : 'var(--text-primary)')};">${r.rsi.toFixed(1)}</td>
        <td>${makeSparklineSVG(r.spark, spColor)}</td>
        <td><span class="sig-pill ${r.signal.cls}">${r.signal.label}</span></td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('tr').forEach(tr => {
    tr.addEventListener('click', () => selectTicker(tr.dataset.ticker));
  });
}

function renderHistoryTape() {
  const data = analyzeGame(STATE.game);
  const cfg = data.cfg;
  const q = STATE.historySearch.trim().toLowerCase();
  const recent = data.draws.slice(-60).reverse();

  const filtered = q ? recent.filter((d, i) => {
    const str = `${d[1]} ${fmtDateVN(d[0])} ${d[2].map(pad2).join(' ')}`.toLowerCase();
    return str.includes(q);
  }) : recent;

  const tbody = document.getElementById('historyBody');
  tbody.innerHTML = filtered.map(d => {
    const origIdx = data.draws.indexOf(d);
    const s = data.sums[origIdx];
    const prevS = origIdx > 0 ? data.sums[origIdx - 1] : s;
    const diff = s - prevS;
    const sp = data.spreads[origIdx];
    const main = d[2].slice(0, cfg.mainCount);
    const evens = main.filter(n => n % 2 === 0).length;
    const balls = main.map(n => `<span class="mini-ball" style="margin-right:3px;">${pad2(n)}</span>`).join('');
    const spBall = cfg.specialMax > 0
      ? `<span style="color:var(--text-muted);margin:0 3px;">|</span><span class="mini-ball sp">${pad2(d[2][cfg.mainCount])}</span>`
      : '';
    return `
      <tr>
        <td class="mono" style="color:var(--gold);font-weight:700;">#${d[1]}</td>
        <td class="mono">${fmtDateVN(d[0])}</td>
        <td>${balls}${spBall}</td>
        <td class="mono"><strong>${s}</strong></td>
        <td class="mono ${diff >= 0 ? 'up' : 'down'}">${diff >= 0 ? '+' : ''}${diff}</td>
        <td class="mono">${sp}</td>
        <td class="mono">${evens}C / ${cfg.mainCount - evens}L</td>
      </tr>
    `;
  }).join('');
}

function renderQuantCharts() {
  const data = analyzeGame(STATE.game);
  const cfg = data.cfg;
  const pred = STATE.predictions[STATE.game][STATE.selectedSetIdx];
  const predSet = new Set(pred ? pred.main : []);

  document.getElementById('qFreqSubtitle').textContent = `Số 01..${cfg.mainMax} (Vàng = Bộ ${STATE.selectedSetIdx + 1})`;
  document.getElementById('qSumSubtitle').textContent = `TB: ${data.sumMean.toFixed(1)} • ±1σ: ${(data.sumMean - data.sumStd).toFixed(0)}–${(data.sumMean + data.sumStd).toFixed(0)}`;
  document.getElementById('qRatioSubtitle').textContent = `${data.nDraws} kỳ`;

  // 1. Frequency Bar Canvas
  const fCanvas = document.getElementById('freqCanvas');
  if (fCanvas && fCanvas.parentElement) {
    const rect = fCanvas.parentElement.getBoundingClientRect();
    if (rect.width > 40) {
      const dpr = window.devicePixelRatio || 1;
      const W = Math.floor(rect.width), H = Math.floor(rect.height);
      fCanvas.width = W * dpr; fCanvas.height = H * dpr;
      const ctx = fCanvas.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#131722';
      ctx.fillRect(0, 0, W, H);

      const vals = Array.from(data.mainFreq.slice(1));
      const maxF = Math.max(...vals, 1);
      const minF = Math.min(...vals);
      const padL = 28, padB = 20, padT = 10, padR = 8;
      const pw = W - padL - padR, ph = H - padT - padB;
      const step = pw / cfg.mainMax;
      const bw = Math.max(2, step * 0.72);

      // Average line
      const avgF = vals.reduce((a, b) => a + b, 0) / vals.length;
      const avgY = padT + ph - (avgF / maxF) * ph;
      ctx.strokeStyle = 'rgba(255, 183, 77, 0.5)';
      ctx.setLineDash([4, 3]);
      ctx.beginPath(); ctx.moveTo(padL, avgY); ctx.lineTo(W - padR, avgY); ctx.stroke();
      ctx.setLineDash([]);

      for (let i = 1; i <= cfg.mainMax; i++) {
        const v = data.mainFreq[i];
        const bh = (v / maxF) * ph;
        const x = padL + (i - 1) * step + (step - bw) / 2;
        const y = padT + ph - bh;
        ctx.fillStyle = predSet.has(i) ? '#f0b90b' : (v >= avgF ? '#26a69a' : '#3a4a6b');
        ctx.fillRect(x, y, bw, bh);

        if (cfg.mainMax <= 45 || i % 2 === 1 || predSet.has(i)) {
          ctx.fillStyle = predSet.has(i) ? '#f0b90b' : '#73809a';
          ctx.font = '8px "JetBrains Mono", monospace';
          ctx.textAlign = 'center';
          ctx.fillText(pad2(i), x + bw / 2, H - 6);
        }
      }
      ctx.textAlign = 'left';
      ctx.fillStyle = '#73809a';
      ctx.font = '9px "JetBrains Mono", monospace';
      ctx.fillText(String(maxF), 2, padT + 8);
      ctx.fillText(String(minF), 2, padT + ph);
    }
  }

  // 2. Sum Histogram Canvas
  const sCanvas = document.getElementById('sumHistCanvas');
  if (sCanvas && sCanvas.parentElement) {
    const rect = sCanvas.parentElement.getBoundingClientRect();
    if (rect.width > 40) {
      const dpr = window.devicePixelRatio || 1;
      const W = Math.floor(rect.width), H = Math.floor(rect.height);
      sCanvas.width = W * dpr; sCanvas.height = H * dpr;
      const ctx = sCanvas.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#131722';
      ctx.fillRect(0, 0, W, H);

      const minS = Math.min(...data.sums);
      const maxS = Math.max(...data.sums);
      const binSize = Math.max(5, Math.round((maxS - minS) / 18));
      const bins = [];
      for (let b = minS; b <= maxS; b += binSize) bins.push({ lo: b, hi: b + binSize - 1, count: 0 });
      for (const sv of data.sums) {
        const bi = Math.min(bins.length - 1, Math.floor((sv - minS) / binSize));
        if (bi >= 0) bins[bi].count++;
      }
      const maxBin = Math.max(...bins.map(b => b.count), 1);
      const padL = 26, padB = 20, padT = 12, padR = 8;
      const pw = W - padL - padR, ph = H - padT - padB;
      const step = pw / bins.length;
      const bw = Math.max(4, step * 0.78);
      const s1Lo = data.sumMean - data.sumStd;
      const s1Hi = data.sumMean + data.sumStd;

      bins.forEach((b, idx) => {
        const bh = (b.count / maxBin) * ph;
        const x = padL + idx * step + (step - bw) / 2;
        const y = padT + ph - bh;
        const midB = (b.lo + b.hi) / 2;
        const inZone = midB >= s1Lo && midB <= s1Hi;
        const hasTarget = pred && pred.sum >= b.lo && pred.sum <= b.hi;
        ctx.fillStyle = hasTarget ? '#f0b90b' : (inZone ? '#2962ff' : '#35405c');
        ctx.fillRect(x, y, bw, bh);
        if (idx % 2 === 0) {
          ctx.fillStyle = '#73809a';
          ctx.font = '8px "JetBrains Mono", monospace';
          ctx.textAlign = 'center';
          ctx.fillText(String(b.lo), x + bw / 2, H - 6);
        }
      });
      ctx.textAlign = 'left';
      ctx.fillStyle = '#73809a';
      ctx.font = '9px "JetBrains Mono", monospace';
      ctx.fillText(String(maxBin), 2, padT + 8);
    }
  }

  // 3. Even/Odd & Low/High bars
  const renderDist = (id, entries) => {
    const maxCnt = entries[0] ? entries[0][1] : 1;
    document.getElementById(id).innerHTML = entries.slice(0, 5).map(([k, v]) => {
      const pct = ((v / data.nDraws) * 100).toFixed(1);
      const w = ((v / maxCnt) * 100).toFixed(1);
      return `
        <div class="dist-row">
          <span class="mono">${k}</span>
          <div class="dist-track"><div class="dist-fill" style="width:${w}%;"></div></div>
          <span class="mono" style="text-align:right;color:var(--text-secondary);">${pct}%</span>
        </div>
      `;
    }).join('');
  };
  renderDist('evenOddBars', data.evenOddDist);
  renderDist('lowHighBars', data.lowHighDist);

  // 4. Top 12 Pairs
  document.getElementById('pairsGrid').innerHTML = data.topPairs.slice(0, 12).map(p => `
    <div class="pair-chip">
      <span><strong>${pad2(p.a)}</strong> – <strong>${pad2(p.b)}</strong></span>
      <span style="color:var(--bull-bright);">${p.count} lần</span>
    </div>
  `).join('');
}

function renderOverview3Col() {
  const el = document.getElementById('overview3Col');
  el.innerHTML = ['535', '645', '655'].map(g => {
    const data = analyzeGame(g);
    const cfg = data.cfg;
    const ni = data.nextInfo;
    const sets = STATE.predictions[g];
    const setsHtml = sets.map((s, idx) => {
      const balls = s.main.map(n => `<span class="mini-ball" style="margin-right:3px;">${pad2(n)}</span>`).join('');
      const spHtml = s.sp !== null
        ? `<span style="color:var(--text-muted);margin:0 3px;">|</span><span class="mini-ball sp">${pad2(s.sp)}</span>`
        : '';
      const scHtml = s.scenario ? `<span class="sc-pill ${s.scenario.cls}" style="margin-left:4px;">${s.scenario.label}</span>` : '';
      return `
        <div class="ov-set">
          <div style="display:flex;justify-content:space-between;align-items:center;font-size:10px;color:var(--text-secondary);margin-bottom:4px;">
            <span><strong>Bộ ${idx + 1}</strong>${scHtml}</span>
            <span class="mono">Σ${s.sum} • KT ${s.ktScore}</span>
          </div>
          <div style="display:flex;align-items:center;">${balls}${spHtml}</div>
        </div>
      `;
    }).join('');

    return `
      <div class="ov-col">
        <div class="ov-col-head">
          <div>
            <strong style="color:var(--gold);">${cfg.icon} ${cfg.name}</strong>
            <div class="mono" style="font-size:10px;color:var(--text-secondary);">Kỳ #${ni.nextId} • ${ni.nextDateShort}</div>
          </div>
          <button class="btn-pill" onclick="copyGameSets('${g}')">📋 Copy</button>
        </div>
        ${setsHtml}
      </div>
    `;
  }).join('');
}

/* ==================== BACKTEST & TICKET LEDGER ==================== */
const EXTRA_TICKETS_KEY = 'vietlott_extra_tickets_v1';

function fmtVnd(amount) {
  const sign = amount < 0 ? '-' : '';
  const abs = Math.abs(Math.round(amount));
  return sign + abs.toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.') + 'đ';
}

function getExtraTickets() {
  try {
    const raw = localStorage.getItem(EXTRA_TICKETS_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr : [];
  } catch (e) {
    return [];
  }
}

function saveExtraTickets(list) {
  try {
    localStorage.setItem(EXTRA_TICKETS_KEY, JSON.stringify(list));
  } catch (e) {}
}

function getAllTickets() {
  const map = new Map();
  for (const t of (EMBEDDED_TICKETS || [])) {
    map.set(t.ticket_id, { ...t, _source: 'file' });
  }
  for (const t of getExtraTickets()) {
    map.set(t.ticket_id, { ...t, _source: 'browser' });
  }
  return Array.from(map.values());
}

function evalTicketDraw(game, tMain, tSp, drawRes) {
  const mainSet = new Set(tMain);
  if (game === '535') {
    const drawMain = new Set(drawRes.slice(0, 5));
    const drawSp = drawRes[5];
    let hits = 0;
    for (const x of mainSet) if (drawMain.has(x)) hits++;
    const spHit = tSp !== null && tSp === drawSp;
    if (hits === 5 && spHit) return { tier: 'Độc Đắc (5+ĐB)', prize: 6000000000, hits, spHit: true };
    if (hits === 5) return { tier: 'Giải Nhất (5)', prize: 10000000, hits, spHit: false };
    if (hits === 4 && spHit) return { tier: 'Giải Nhì (4+ĐB)', prize: 5000000, hits, spHit: true };
    if (hits === 4) return { tier: 'Giải Ba (4)', prize: 500000, hits, spHit: false };
    if (hits === 3 && spHit) return { tier: 'Giải Tư (3+ĐB)', prize: 100000, hits, spHit: true };
    if (hits === 3) return { tier: 'Giải Năm (3)', prize: 30000, hits, spHit: false };
    if (spHit) return { tier: `Khuyến Khích (${hits}+ĐB)`, prize: 10000, hits, spHit: true };
    return { tier: null, prize: 0, hits, spHit: false };
  }
  if (game === '645') {
    const drawMain = new Set(drawRes.slice(0, 6));
    let hits = 0;
    for (const x of mainSet) if (drawMain.has(x)) hits++;
    if (hits === 6) return { tier: 'Jackpot (6)', prize: 12000000000, hits, spHit: false };
    if (hits === 5) return { tier: 'Giải Nhất (5)', prize: 10000000, hits, spHit: false };
    if (hits === 4) return { tier: 'Giải Nhì (4)', prize: 300000, hits, spHit: false };
    if (hits === 3) return { tier: 'Giải Ba (3)', prize: 30000, hits, spHit: false };
    return { tier: null, prize: 0, hits, spHit: false };
  }
  // 655
  const drawMain = new Set(drawRes.slice(0, 6));
  const drawPw = drawRes[6];
  let hits = 0;
  for (const x of mainSet) if (drawMain.has(x)) hits++;
  const pwHit = mainSet.has(drawPw);
  if (hits === 6) return { tier: 'Jackpot 1 (6)', prize: 30000000000, hits, spHit: false };
  if (hits === 5 && pwHit) return { tier: 'Jackpot 2 (5+PW)', prize: 3000000000, hits, spHit: true };
  if (hits === 5) return { tier: 'Giải Nhất (5)', prize: 40000000, hits, spHit: false };
  if (hits === 4) return { tier: 'Giải Nhì (4)', prize: 500000, hits, spHit: false };
  if (hits === 3) return { tier: 'Giải Ba (3)', prize: 50000, hits, spHit: false };
  return { tier: null, prize: 0, hits, spHit: pwHit };
}

window.savePredToBacktest = function (gameKey, idx) {
  const s = (STATE.predictions[gameKey] || [])[idx];
  const data = analyzeGame(gameKey);
  if (!s || !data) return;
  const extras = getExtraTickets();
  const all = getAllTickets();
  const nextSeq = all.length + 1;
  const drawId = data.nextInfo.nextId;
  // Check duplicate same game + drawId + main + sp
  const sig = `${gameKey}|${drawId}|${s.main.join('-')}|${s.sp ?? ''}`;
  if (all.some(t => `${t.game}|${pad5(t.draw_id)}|${t.main.join('-')}|${t.special ?? ''}` === sig)) {
    showToast('Vé này đã có trong danh sách Backtest!');
    return;
  }
  const isoDate = data.draws[data.nDraws - 1][0];
  extras.push({
    ticket_id: `W${String(nextSeq).padStart(3, '0')}`,
    game: gameKey,
    draw_id: drawId,
    draw_date: data.nextInfo.nextDateShort.split(' ')[0].split('/').reverse().join('-') || isoDate,
    session: gameKey === '535' ? (data.nextInfo.nextDateShort.includes('13:00') ? '13:00' : '21:00') : '18:00',
    main: s.main.slice(),
    special: s.sp,
    cost: 10000,
    note: s.scenario ? s.scenario.label : ''
  });
  saveExtraTickets(extras);
  renderBacktestTab();
  showToast(`Đã lưu vé ${GAME_CONFIG[gameKey].name} #${drawId} vào tab Backtest!`);
};

window.deleteExtraTicket = function (tid) {
  const extras = getExtraTickets().filter(t => t.ticket_id !== tid);
  saveExtraTickets(extras);
  renderBacktestTab();
  showToast(`Đã xóa vé ${tid}.`);
};

function renderBacktestTab() {
  const tickets = getAllTickets();
  const drawMaps = {};
  ['535', '645', '655'].forEach(g => {
    const m = new Map();
    for (const d of (RAW_DATA[g] || [])) m.set(pad5(d[1]), d);
    drawMaps[g] = m;
  });

  // Compute P&L overall and per product (5/35, 6/45, 6/55)
  const perGame = {
    '535': { total: 0, settled: 0, pending: 0, wins: 0, spentSettled: 0, won: 0 },
    '645': { total: 0, settled: 0, pending: 0, wins: 0, spentSettled: 0, won: 0 },
    '655': { total: 0, settled: 0, pending: 0, wins: 0, spentSettled: 0, won: 0 }
  };

  const enriched = tickets.map(t => {
    const g = t.game;
    const cfg = GAME_CONFIG[g];
    const drawId = pad5(t.draw_id);
    const drawObj = drawMaps[g] ? drawMaps[g].get(drawId) : null;
    const cost = Number(t.cost || 10000);
    const st = perGame[g];
    st.total++;

    let settle = null;
    if (drawObj) {
      const ev = evalTicketDraw(g, t.main, t.special, drawObj[2]);
      st.settled++;
      st.spentSettled += cost;
      st.won += ev.prize;
      if (ev.prize > 0) st.wins++;
      settle = { isSettled: true, drawObj, ...ev };
    } else {
      st.pending++;
      settle = { isSettled: false, drawObj: null, tier: 'Chờ kết quả', prize: 0, hits: 0, spHit: false };
    }

    // Historical backtest across ALL draws of that game
    const histDraws = RAW_DATA[g] || [];
    let winDraws = 0;
    let histPrize = 0;
    let bestRank = -1;
    let bestText = '—';
    for (const d of histDraws) {
      const ev = evalTicketDraw(g, t.main, t.special, d[2]);
      if (ev.prize > 0) {
        winDraws++;
        histPrize += ev.prize;
      }
      const rank = ev.prize * 100 + ev.hits * 10 + (ev.spHit ? 1 : 0);
      if (rank > bestRank) {
        bestRank = rank;
        bestText = `#${d[1]} (${fmtDateVN(d[0])}): ${ev.tier || `Trùng ${ev.hits} số`}`;
      }
    }
    const histCost = histDraws.length * cost;
    const hitRate = histDraws.length ? (winDraws / histDraws.length) * 100 : 0;
    const histRoi = histCost ? ((histPrize - histCost) / histCost) * 100 : 0;

    return {
      ...t,
      cfg,
      drawId,
      cost,
      settle,
      hist: { nDraws: histDraws.length, winDraws, hitRate, histPrize, histCost, histRoi, bestText }
    };
  });

  // KPI Grid: Overall + 5/35 + 6/45 + 6/55
  const totalSpentAll = enriched.reduce((a, t) => a + t.cost, 0);
  const settledSpentAll = Object.values(perGame).reduce((a, x) => a + x.spentSettled, 0);
  const totalWonAll = Object.values(perGame).reduce((a, x) => a + x.won, 0);
  const totalWinsCount = Object.values(perGame).reduce((a, x) => a + x.wins, 0);
  const totalSettledCount = Object.values(perGame).reduce((a, x) => a + x.settled, 0);
  const netAll = totalWonAll - settledSpentAll;
  const roiAll = settledSpentAll ? (netAll / settledSpentAll) * 100 : 0;

  const gameCardHtml = (g, title) => {
    const st = perGame[g];
    const net = st.won - st.spentSettled;
    const cls = st.settled === 0 ? 'neutral' : (net >= 0 ? 'up' : 'down');
    return `
      <div class="bt-kpi-card">
        <span>${title} (${st.total} vé)</span>
        <strong class="${cls}">${st.settled > 0 ? (net >= 0 ? '+' : '') + fmtVnd(net) : 'Chờ quay'}</strong>
        <small>Đã xổ: ${st.settled} (trúng ${st.wins}) • Chờ: ${st.pending}</small>
      </div>
    `;
  };

  document.getElementById('btKpiGrid').innerHTML = `
    <div class="bt-kpi-card">
      <span>Tổng P&amp;L (${enriched.length} vé • Chi ${fmtVnd(totalSpentAll)})</span>
      <strong class="${netAll >= 0 ? 'up' : 'down'}">${netAll >= 0 ? '+' : ''}${fmtVnd(netAll)} (${roiAll.toFixed(1)}%)</strong>
      <small>Đã xổ: ${fmtVnd(settledSpentAll)} • Trúng: ${fmtVnd(totalWonAll)} (${totalWinsCount}/${totalSettledCount})</small>
    </div>
    ${gameCardHtml('535', '🎯 Lotto 5/35')}
    ${gameCardHtml('645', '🎱 Mega 6/45')}
    ${gameCardHtml('655', '⚡ Power 6/55')}
  `;

  // Filter rows
  let filtered = enriched;
  if (STATE.btFilter === '535' || STATE.btFilter === '645' || STATE.btFilter === '655') {
    filtered = enriched.filter(t => t.game === STATE.btFilter);
  } else if (STATE.btFilter === 'settled') {
    filtered = enriched.filter(t => t.settle.isSettled);
  } else if (STATE.btFilter === 'pending') {
    filtered = enriched.filter(t => !t.settle.isSettled);
  }

  document.getElementById('btCountLabel').textContent = `Hiển thị ${filtered.length} / ${enriched.length} vé`;

  // Table 1: Actual Settlement
  document.getElementById('btSettleBody').innerHTML = filtered.slice().reverse().map(t => {
    const st = t.settle;
    const drawMainSet = st.drawObj ? new Set(st.drawObj[2].slice(0, t.cfg.mainCount)) : new Set();
    const drawSp = st.drawObj && t.cfg.specialMax > 0 ? st.drawObj[2][t.cfg.mainCount] : null;

    const ticketBalls = t.main.map(n => {
      const hit = st.isSettled && drawMainSet.has(n);
      return `<span class="mini-ball ${hit ? 'hit' : ''}" style="margin-right:2px;">${pad2(n)}</span>`;
    }).join('') + (t.special !== null
      ? `<span style="color:var(--text-muted);margin:0 3px;">|</span><span class="mini-ball ${st.isSettled && t.special === drawSp ? 'hit' : 'sp'}">${pad2(t.special)}</span>`
      : '');

    let resHtml = '<span style="color:var(--text-muted);">Chưa mở thưởng</span>';
    if (st.drawObj) {
      const dRes = st.drawObj[2];
      resHtml = dRes.slice(0, t.cfg.mainCount).map(n => `<span class="mini-ball" style="margin-right:2px;">${pad2(n)}</span>`).join('')
        + (t.cfg.specialMax > 0 ? `<span style="color:var(--text-muted);margin:0 3px;">|</span><span class="mini-ball sp">${pad2(dRes[t.cfg.mainCount])}</span>` : '');
    }

    let pillCls = 'bt-wait';
    let pillText = 'Chờ quay';
    if (st.isSettled) {
      pillCls = st.prize > 0 ? 'bt-win' : 'bt-loss';
      pillText = st.tier || 'Không trúng';
    }
    const delBtn = t._source === 'browser'
      ? ` <button class="btn-copy-one" title="Xóa vé" onclick="deleteExtraTicket('${t.ticket_id}')">✕</button>`
      : '';

    return `
      <tr>
        <td class="mono"><strong>${t.ticket_id}</strong>${delBtn}</td>
        <td class="mono">${t.cfg.code} <span style="color:var(--gold);">#${t.drawId}</span><div style="font-size:10px;color:var(--text-muted);">${fmtDateVN(t.draw_date)} ${t.session || ''}</div></td>
        <td>${ticketBalls}</td>
        <td>${resHtml}</td>
        <td><span class="bt-pill ${pillCls}">${pillText}</span></td>
        <td class="mono">${fmtVnd(t.cost)}</td>
        <td class="mono ${st.prize > 0 ? 'up' : ''}"><strong>${fmtVnd(st.prize)}</strong></td>
      </tr>
    `;
  }).join('') || '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);">Chưa có vé nào khớp bộ lọc.</td></tr>';

  // Table 2: Historical Backtest
  document.getElementById('btHistBody').innerHTML = filtered.slice().reverse().map(t => {
    const h = t.hist;
    const ticketTxt = t.main.map(pad2).join('-') + (t.special !== null ? ` | ĐB ${pad2(t.special)}` : '');
    return `
      <tr>
        <td class="mono"><strong>${t.ticket_id}</strong></td>
        <td>${t.cfg.name}</td>
        <td class="mono">${ticketTxt}</td>
        <td class="mono">${h.nDraws}</td>
        <td class="mono"><strong class="up">${h.winDraws}</strong></td>
        <td class="mono">${h.hitRate.toFixed(2)}%</td>
        <td style="font-size:11px;">${h.bestText}</td>
        <td class="mono ${h.histRoi >= 0 ? 'up' : 'down'}">${h.histRoi.toFixed(1)}% <small style="color:var(--text-muted);">(${fmtVnd(h.histPrize)})</small></td>
      </tr>
    `;
  }).join('') || '<tr><td colspan="8" style="text-align:center;color:var(--text-muted);">Chưa có dữ liệu backtest.</td></tr>';
}

/* ==================== INTERACTIONS & CONTROLS ==================== */

function switchGame(g) {
  if (!GAME_CONFIG[g]) return;
  STATE.game = g;
  STATE.ticker = 'INDEX';
  STATE.selectedSetIdx = 0;
  STATE.hoverIdx = null;
  document.querySelectorAll('#gameTabs .btn-tab').forEach(b => {
    b.classList.toggle('active', b.dataset.game === g);
  });
  prepareChartSeries();
  resetViewport(80);
  refreshAll();
}

function selectTicker(tickerId) {
  STATE.ticker = tickerId;
  STATE.hoverIdx = null;
  prepareChartSeries();
  resetViewport(80);
  renderSymbolBadge();
  renderMainChart();
  renderWatchlist();
  renderScreener();
}

function refreshAll() {
  renderTickerTape();
  renderSymbolBadge();
  renderPredictionPanel();
  renderGauge();
  renderWatchlist();
  renderScreener();
  renderHistoryTape();
  renderOverview3Col();
  renderBacktestTab();
  renderMainChart();
  if (STATE.drawerTab === 'quant') renderQuantCharts();
}

function formatGameSetsText(gameKey) {
  const data = analyzeGame(gameKey);
  const cfg = data.cfg;
  const ni = data.nextInfo;
  const sets = STATE.predictions[gameKey];
  const lines = [
    `${cfg.icon} Gợi ý ${cfg.name} - Kỳ #${ni.nextId} (${ni.nextDateText})`,
    `Chiến lược: ${STATE.strategy.toUpperCase()} | Vùng tổng: ${STATE.targetBand.toUpperCase()}`,
    ''
  ];
  sets.forEach((s, idx) => {
    const mainStr = s.main.map(pad2).join(' - ');
    const spStr = s.sp !== null ? ` | ${cfg.specialLabel}: ${pad2(s.sp)}` : '';
    const scTag = s.scenario ? `[${s.scenario.label}] ` : '';
    lines.push(`Bộ ${idx + 1}: ${scTag}${mainStr}${spStr}  (Tổng: ${s.sum}, KT: ${s.ktScore})`);
  });
  return lines.join('\n');
}

function showToast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
}

function copyText(text, toastMsg) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => showToast(toastMsg)).catch(() => fallbackCopy(text, toastMsg));
  } else {
    fallbackCopy(text, toastMsg);
  }
}

function fallbackCopy(text, toastMsg) {
  const ta = document.createElement('textarea');
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand('copy'); showToast(toastMsg); } catch (e) {}
  document.body.removeChild(ta);
}

window.copyGameSets = function (g) {
  const txt = formatGameSetsText(g) + '\n\n⚠️ Lưu ý: Đây chỉ là gợi ý dựa trên phân tích thống kê lịch sử, không đảm bảo trúng thưởng.';
  copyText(txt, `Đã copy 5 bộ số ${GAME_CONFIG[g].name}!`);
};

window.copySingleSet = function (g, idx) {
  const data = analyzeGame(g);
  const cfg = data.cfg;
  const s = (STATE.predictions[g] || [])[idx];
  if (!s) return;
  const mainStr = s.main.map(pad2).join(' - ');
  const spStr = s.sp !== null ? ` | ${cfg.specialLabel}: ${pad2(s.sp)}` : '';
  const txt = `${cfg.icon} ${cfg.name} #${data.nextInfo.nextId}: ${mainStr}${spStr} (Tổng: ${s.sum})`;
  copyText(txt, `Đã copy bộ số ${mainStr}${spStr}!`);
};

function setupEvents() {
  // Game tabs
  document.querySelectorAll('#gameTabs .btn-tab').forEach(btn => {
    btn.addEventListener('click', () => switchGame(btn.dataset.game));
  });

  // Back to Index button
  document.getElementById('btnBackIndex').addEventListener('click', () => selectTicker('INDEX'));

  // Timeframe
  document.querySelectorAll('#tfGroup .btn-pill').forEach(btn => {
    btn.addEventListener('click', () => {
      STATE.tf = parseInt(btn.dataset.tf, 10);
      document.querySelectorAll('#tfGroup .btn-pill').forEach(b => b.classList.toggle('active', b === btn));
      prepareChartSeries();
      resetViewport(80);
      renderMainChart();
    });
  });

  // Chart Type
  document.querySelectorAll('#chartTypeGroup .btn-pill').forEach(btn => {
    btn.addEventListener('click', () => {
      STATE.chartType = btn.dataset.ctype;
      document.querySelectorAll('#chartTypeGroup .btn-pill').forEach(b => b.classList.toggle('active', b === btn));
      prepareChartSeries();
      renderMainChart();
    });
  });

  // Indicator toggles
  document.querySelectorAll('#indGroup .btn-pill').forEach(btn => {
    btn.addEventListener('click', () => {
      const k = btn.dataset.ind;
      STATE.indicators[k] = !STATE.indicators[k];
      btn.classList.toggle('ind-active', STATE.indicators[k]);
      renderMainChart();
    });
  });

  // Oscillator toggle
  document.querySelectorAll('#oscGroup .btn-pill').forEach(btn => {
    btn.addEventListener('click', () => {
      STATE.oscillator = btn.dataset.osc;
      document.querySelectorAll('#oscGroup .btn-pill').forEach(b => b.classList.toggle('active', b === btn));
      renderMainChart();
    });
  });

  // Viewport zoom & reset buttons
  function zoomByFactor(factor, ratio = 0.85) {
    const series = chartSeriesCache || prepareChartSeries();
    const total = series.plotCandles.length;
    const oldCount = STATE.viewport.count;
    const newCount = Math.max(15, Math.min(total, Math.round(oldCount * factor)));
    const anchor = STATE.viewport.start + ratio * oldCount;
    STATE.viewport.count = newCount;
    STATE.viewport.start = Math.max(0, Math.min(total - newCount, Math.round(anchor - ratio * newCount)));
    renderMainChart();
  }
  document.getElementById('btnZoomIn').addEventListener('click', () => zoomByFactor(0.75));
  document.getElementById('btnZoomOut').addEventListener('click', () => zoomByFactor(1.30));
  document.getElementById('btnZoom80').addEventListener('click', () => {
    resetViewport(80);
    renderMainChart();
  });
  document.getElementById('btnZoomAll').addEventListener('click', () => {
    resetViewport('all');
    renderMainChart();
  });

  // Strategy buttons
  document.querySelectorAll('#strategyGrid .btn-strat').forEach(btn => {
    btn.addEventListener('click', () => {
      STATE.strategy = btn.dataset.strat;
      document.querySelectorAll('#strategyGrid .btn-strat').forEach(b => b.classList.toggle('active', b === btn));
      ['535', '645', '655'].forEach(g => {
        STATE.predictions[g] = generatePredictions(g, STATE.strategy, 5, null, STATE.targetBand);
      });
      STATE.selectedSetIdx = 0;
      refreshAll();
    });
  });

  // Target Band buttons
  document.querySelectorAll('#bandGroup .btn-band').forEach(btn => {
    btn.addEventListener('click', () => {
      STATE.targetBand = btn.dataset.band;
      document.querySelectorAll('#bandGroup .btn-band').forEach(b => b.classList.toggle('active', b === btn));
      ['535', '645', '655'].forEach(g => {
        STATE.predictions[g] = generatePredictions(g, STATE.strategy, 5, null, STATE.targetBand);
      });
      STATE.selectedSetIdx = 0;
      refreshAll();
    });
  });

  // Regenerate & Auto Roll buttons
  function rollToastSummary(prefix) {
    const rc = STATE.rollCounts[STATE.game] || 1;
    const totalTk = rc * 5;
    const medMap = { '535': 2290044, '645': 4328112, '655': 20094111 };
    const med = medMap[STATE.game] || 2290044;
    const rem = Math.max(0, med - totalTk);
    showToast(`${prefix} → Lượt #${rc.toLocaleString('vi-VN')} (${totalTk.toLocaleString('vi-VN')} vé) | Còn ~${rem.toLocaleString('vi-VN')} vé tới mốc Trung vị Độc Đắc!`);
  }
  function stopAutoRoll(notify = true) {
    if (!STATE.autoRolling) return;
    STATE.autoRolling = false;
    if (STATE.autoRollTimer) {
      clearTimeout(STATE.autoRollTimer);
      STATE.autoRollTimer = null;
    }
    const btn = document.getElementById('btnAutoRoll');
    if (btn) {
      btn.textContent = '🔄 Auto Roll';
      btn.style.background = '';
      btn.style.borderColor = '';
      btn.style.color = '';
    }
    if (notify) rollToastSummary('⏹️ Đã dừng Auto Roll');
  }
  function startAutoRoll() {
    if (STATE.autoRolling) return;
    STATE.autoRolling = true;
    const btn = document.getElementById('btnAutoRoll');
    if (btn) {
      btn.textContent = '⏹️ Dừng Roll';
      btn.style.background = 'rgba(239, 83, 80, 0.18)';
      btn.style.borderColor = 'rgba(239, 83, 80, 0.75)';
      btn.style.color = '#ff8a80';
    }
    showToast('🔄 Đã bật Auto Roll — bấm lại nút để dừng!');
    const step = () => {
      if (!STATE.autoRolling) return;
      let sets = null;
      const batch = 40;
      for (let k = 0; k < batch; k++) {
        sets = generatePredictions(STATE.game, STATE.strategy, 5, null, STATE.targetBand);
      }
      STATE.rollCounts[STATE.game] = (STATE.rollCounts[STATE.game] || 1) + batch;
      STATE.predictions[STATE.game] = sets;
      STATE.selectedSetIdx = 0;
      renderPredictionPanel();
      STATE.autoRollTimer = setTimeout(step, 50);
    };
    step();
  }
  document.getElementById('btnRegen').addEventListener('click', () => {
    stopAutoRoll(false);
    STATE.rollCounts[STATE.game] = (STATE.rollCounts[STATE.game] || 1) + 1;
    STATE.predictions[STATE.game] = generatePredictions(STATE.game, STATE.strategy, 5, null, STATE.targetBand);
    STATE.selectedSetIdx = 0;
    refreshAll();
    document.querySelectorAll('#predSetsList .pred-card').forEach(c => c.classList.add('flash'));
    rollToastSummary('⚡ +1 lượt (+5 vé)');
  });
  document.getElementById('btnAutoRoll').addEventListener('click', () => {
    if (STATE.autoRolling) stopAutoRoll(true);
    else startAutoRoll();
  });
  document.getElementById('btnCopy5').addEventListener('click', () => window.copyGameSets(STATE.game));

  document.getElementById('btnRegenAll3').addEventListener('click', () => {
    ['535', '645', '655'].forEach(g => {
      STATE.predictions[g] = generatePredictions(g, STATE.strategy, 5, null, STATE.targetBand);
    });
    refreshAll();
    showToast('Đã tạo bộ số mới cho cả 3 đài 5/35, 6/45, 6/55!');
  });
  document.getElementById('btnCopyAll3').addEventListener('click', () => {
    const txt = ['535', '645', '655'].map(formatGameSetsText).join('\n\n────────────────────────\n\n')
      + '\n\n⚠️ Lưu ý: Đây chỉ là gợi ý dựa trên phân tích thống kê lịch sử, không đảm bảo trúng thưởng.';
    copyText(txt, 'Đã copy dự đoán cả 3 đài!');
  });

  // Drawer tabs
  document.querySelectorAll('#drawerTabList .drawer-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      STATE.drawerTab = tab.dataset.dtab;
      document.querySelectorAll('#drawerTabList .drawer-tab').forEach(t => t.classList.toggle('active', t === tab));
      document.querySelectorAll('.drawer-pane').forEach(p => p.classList.toggle('active', p.id === `pane-${STATE.drawerTab}`));
      if (STATE.drawerTab === 'quant') renderQuantCharts();
      if (STATE.drawerTab === 'backtest') renderBacktestTab();
    });
  });

  // Backtest filter & add-ticket form
  document.querySelectorAll('#btFilterChips .chip').forEach(ch => {
    ch.addEventListener('click', () => {
      STATE.btFilter = ch.dataset.btfilter;
      document.querySelectorAll('#btFilterChips .chip').forEach(c => c.classList.toggle('active', c === ch));
      renderBacktestTab();
    });
  });
  const btForm = document.getElementById('btAddForm');
  if (btForm) {
    btForm.addEventListener('submit', e => {
      e.preventDefault();
      const g = document.getElementById('btGameIn').value;
      const cfg = GAME_CONFIG[g];
      const rawId = document.getElementById('btDrawIdIn').value.replace(/\D/g, '');
      if (!rawId) { showToast('Nhập mã kỳ quay hợp lệ (vd 01431)'); return; }
      const drawId = pad5(rawId);
      const rawDate = document.getElementById('btDateIn').value || new Date().toISOString().slice(0, 10);
      const nums = (document.getElementById('btMainIn').value.match(/\d+/g) || []).map(Number);
      if (nums.length !== cfg.mainCount || new Set(nums).size !== cfg.mainCount || nums.some(n => n < 1 || n > cfg.mainMax)) {
        showToast(`${cfg.name} cần đúng ${cfg.mainCount} số khác nhau từ 1 đến ${cfg.mainMax}!`);
        return;
      }
      nums.sort((a, b) => a - b);
      let sp = null;
      if (g === '535') {
        const spRaw = parseInt(document.getElementById('btSpIn').value, 10);
        if (!spRaw || spRaw < 1 || spRaw > 12) {
          showToast('Lotto 5/35 cần nhập số ĐB từ 1 đến 12!');
          return;
        }
        sp = spRaw;
      }
      const extras = getExtraTickets();
      const seq = getAllTickets().length + 1;
      extras.push({
        ticket_id: `W${String(seq).padStart(3, '0')}`,
        game: g,
        draw_id: drawId,
        draw_date: rawDate,
        session: g === '535' ? '21:00' : '18:00',
        main: nums,
        special: sp,
        cost: 10000
      });
      saveExtraTickets(extras);
      btForm.reset();
      renderBacktestTab();
      showToast(`Đã lưu vé ${cfg.name} #${drawId}!`);
    });
  }

  // Screener filters, search & sort
  document.querySelectorAll('#screenerChips .chip').forEach(ch => {
    ch.addEventListener('click', () => {
      STATE.screenerFilter = ch.dataset.filter;
      document.querySelectorAll('#screenerChips .chip').forEach(c => c.classList.toggle('active', c === ch));
      renderScreener();
    });
  });
  document.getElementById('screenerSearch').addEventListener('input', e => {
    STATE.screenerSearch = e.target.value;
    renderScreener();
  });
  document.querySelectorAll('#screenerTable th[data-sort]').forEach(th => {
    th.addEventListener('click', () => {
      const col = th.dataset.sort;
      if (STATE.screenerSort.col === col) {
        STATE.screenerSort.dir = STATE.screenerSort.dir === 'desc' ? 'asc' : 'desc';
      } else {
        STATE.screenerSort.col = col;
        STATE.screenerSort.dir = col === 'code' ? 'asc' : 'desc';
      }
      renderScreener();
    });
  });
  document.getElementById('historySearch').addEventListener('input', e => {
    STATE.historySearch = e.target.value;
    renderHistoryTape();
  });

  // Canvas interactions (Crosshair, Zoom, Pan, Double-Click)
  const wrap = document.getElementById('chartWrap');
  wrap.addEventListener('mousemove', e => {
    const rect = wrap.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const series = chartSeriesCache || prepareChartSeries();
    const total = series.plotCandles.length;
    const padLeft = 10, axisRightW = 68;
    const plotW = rect.width - padLeft - axisRightW;

    if (STATE.isDragging) {
      const dx = mx - STATE.dragStartX;
      const isAtRight = STATE.viewport.start + STATE.viewport.count >= total - 1;
      const slots = STATE.viewport.count + getForecastSlots(isAtRight);
      const pxPerCandle = plotW / Math.max(slots, 1);
      const shift = Math.round(-dx / pxPerCandle);
      STATE.viewport.start = Math.max(0, Math.min(total - STATE.viewport.count, STATE.dragStartOffset + shift));
      renderMainChart();
      return;
    }

    if (mx >= padLeft && mx <= rect.width - axisRightW) {
      const startIdx = Math.floor(STATE.viewport.start);
      const endIdx = Math.min(total, startIdx + Math.ceil(STATE.viewport.count));
      const visCount = Math.max(1, endIdx - startIdx);
      const isAtRight = endIdx >= total - 1;
      const slots = visCount + getForecastSlots(isAtRight);
      const stepX = plotW / slots;
      const rel = Math.floor((mx - padLeft) / stepX);
      if (rel >= 0 && rel < visCount) {
        STATE.hoverIdx = startIdx + rel;
        STATE.hoverX = mx;
        STATE.hoverY = my;
      } else {
        STATE.hoverIdx = null;
      }
    } else {
      STATE.hoverIdx = null;
    }
    renderMainChart();
  });

  wrap.addEventListener('mouseleave', () => {
    STATE.hoverIdx = null;
    STATE.isDragging = false;
    wrap.classList.remove('grabbing');
    renderMainChart();
  });

  wrap.addEventListener('mousedown', e => {
    const rect = wrap.getBoundingClientRect();
    STATE.isDragging = true;
    STATE.dragStartX = e.clientX - rect.left;
    STATE.dragStartOffset = STATE.viewport.start;
    wrap.classList.add('grabbing');
  });

  window.addEventListener('mouseup', () => {
    if (STATE.isDragging) {
      STATE.isDragging = false;
      wrap.classList.remove('grabbing');
    }
  });

  wrap.addEventListener('wheel', e => {
    e.preventDefault();
    const series = chartSeriesCache || prepareChartSeries();
    const total = series.plotCandles.length;
    const rect = wrap.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const padLeft = 10, axisRightW = 68;
    const plotW = rect.width - padLeft - axisRightW;
    const ratio = Math.max(0, Math.min(1, (mx - padLeft) / Math.max(plotW, 1)));

    const oldCount = STATE.viewport.count;
    const factor = e.deltaY > 0 ? 1.15 : 0.86;
    const newCount = Math.max(15, Math.min(total, Math.round(oldCount * factor)));
    const anchor = STATE.viewport.start + ratio * oldCount;
    STATE.viewport.count = newCount;
    STATE.viewport.start = Math.max(0, Math.min(total - newCount, Math.round(anchor - ratio * newCount)));
    renderMainChart();
  }, { passive: false });

  wrap.addEventListener('dblclick', () => {
    resetViewport(80);
    renderMainChart();
  });

  // Mobile Touch Gestures: 1-finger tap (HUD/crosshair), horizontal pan, 2-finger pinch zoom
  let touchState = null;
  wrap.addEventListener('touchstart', e => {
    const rect = wrap.getBoundingClientRect();
    const series = chartSeriesCache || prepareChartSeries();
    const total = series.plotCandles.length;
    if (e.touches.length === 1) {
      const t = e.touches[0];
      const mx = t.clientX - rect.left;
      const my = t.clientY - rect.top;
      touchState = {
        mode: 'pan',
        startX: mx,
        startY: my,
        startOffset: STATE.viewport.start,
        lockedHoriz: false
      };
      // Show crosshair/HUD immediately on tap
      const padLeft = 10, axisRightW = 68;
      const plotW = rect.width - padLeft - axisRightW;
      if (mx >= padLeft && mx <= rect.width - axisRightW) {
        const startIdx = Math.floor(STATE.viewport.start);
        const endIdx = Math.min(total, startIdx + Math.ceil(STATE.viewport.count));
        const visCount = Math.max(1, endIdx - startIdx);
        const slots = visCount + getForecastSlots(endIdx >= total - 1);
        const rel = Math.floor((mx - padLeft) / (plotW / slots));
        if (rel >= 0 && rel < visCount) {
          STATE.hoverIdx = startIdx + rel;
          STATE.hoverX = mx;
          STATE.hoverY = my;
          renderMainChart();
        }
      }
    } else if (e.touches.length === 2) {
      const t0 = e.touches[0], t1 = e.touches[1];
      const dist = Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY);
      const midX = ((t0.clientX + t1.clientX) / 2) - rect.left;
      touchState = {
        mode: 'pinch',
        startDist: Math.max(dist, 1),
        startCount: STATE.viewport.count,
        startOffset: STATE.viewport.start,
        midX
      };
    }
  }, { passive: true });

  wrap.addEventListener('touchmove', e => {
    if (!touchState) return;
    const rect = wrap.getBoundingClientRect();
    const series = chartSeriesCache || prepareChartSeries();
    const total = series.plotCandles.length;
    const padLeft = 10, axisRightW = 68;
    const plotW = Math.max(1, rect.width - padLeft - axisRightW);

    if (touchState.mode === 'pan' && e.touches.length === 1) {
      const t = e.touches[0];
      const mx = t.clientX - rect.left;
      const my = t.clientY - rect.top;
      const dx = mx - touchState.startX;
      const dy = my - touchState.startY;
      if (!touchState.lockedHoriz) {
        if (Math.abs(dx) > 8 && Math.abs(dx) > Math.abs(dy) * 1.15) {
          touchState.lockedHoriz = true;
        } else if (Math.abs(dy) > 10) {
          touchState = null; // allow vertical page scroll
          return;
        }
      }
      if (touchState.lockedHoriz) {
        e.preventDefault();
        const isAtRight = touchState.startOffset + STATE.viewport.count >= total - 1;
        const slots = STATE.viewport.count + getForecastSlots(isAtRight);
        const pxPerCandle = plotW / Math.max(slots, 1);
        const shift = Math.round(-dx / pxPerCandle);
        STATE.viewport.start = Math.max(0, Math.min(total - STATE.viewport.count, touchState.startOffset + shift));
        STATE.hoverIdx = null;
        renderMainChart();
      }
    } else if (touchState.mode === 'pinch' && e.touches.length === 2) {
      e.preventDefault();
      const t0 = e.touches[0], t1 = e.touches[1];
      const dist = Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY);
      const scale = touchState.startDist / Math.max(dist, 1);
      const ratio = Math.max(0, Math.min(1, (touchState.midX - padLeft) / plotW));
      const newCount = Math.max(15, Math.min(total, Math.round(touchState.startCount * scale)));
      const anchor = touchState.startOffset + ratio * touchState.startCount;
      STATE.viewport.count = newCount;
      STATE.viewport.start = Math.max(0, Math.min(total - newCount, Math.round(anchor - ratio * newCount)));
      renderMainChart();
    }
  }, { passive: false });

  wrap.addEventListener('touchend', () => {
    touchState = null;
  }, { passive: true });

  // ResizeObserver for crisp HiDPI rendering
  if (typeof ResizeObserver !== 'undefined') {
    const ro = new ResizeObserver(() => {
      renderMainChart();
      if (STATE.drawerTab === 'quant') renderQuantCharts();
    });
    ro.observe(wrap);
  } else {
    window.addEventListener('resize', () => {
      renderMainChart();
      if (STATE.drawerTab === 'quant') renderQuantCharts();
    });
  }

  const syncBtn = document.getElementById('btnSyncNow');
  if (syncBtn) syncBtn.addEventListener('click', () => syncLiveFromGitHub(true));
}

/* ==================== LIVE GITHUB SYNC ==================== */
const LIVE_SYNC_FILES = {
  '535': 'power535.jsonl',
  '645': 'power645.jsonl',
  '655': 'power655.jsonl'
};

function parseAndMergeJsonl(gameKey, text) {
  const cfg = GAME_CONFIG[gameKey];
  const expectedLen = cfg.mainCount + (cfg.specialMax > 0 ? 1 : 0);
  const existing = RAW_DATA[gameKey] || [];
  const merged = new Map();
  for (const row of existing) {
    merged.set(`${row[0]}|${row[1]}`, row);
  }
  let added = 0;

  for (const line of text.split(/\r?\n/)) {
    const s = line.trim();
    if (!s) continue;
    try {
      const obj = JSON.parse(s);
      const dateStr = String(obj.date || '').trim();
      const drawId = String(obj.id || '').trim().padStart(5, '0');
      const res = obj.result;
      if (!/^\d{4}-\d{2}-\d{2}$/.test(dateStr) || !Array.isArray(res) || res.length !== expectedLen) continue;
      const nums = res.map(Number);
      if (nums.some(n => !Number.isInteger(n))) continue;
      const main = nums.slice(0, cfg.mainCount);
      if (new Set(main).size !== cfg.mainCount) continue;
      if (main.some(n => n < 1 || n > cfg.mainMax)) continue;
      const sortedMain = main.slice().sort((a, b) => a - b);
      let cleanRes = sortedMain;
      if (cfg.specialMax > 0) {
        const sp = nums[cfg.mainCount];
        if (sp < 1 || sp > cfg.specialMax) continue;
        if (!cfg.specialCanEqualMain && sortedMain.includes(sp)) continue;
        cleanRes = [...sortedMain, sp];
      }
      const key = `${dateStr}|${drawId}`;
      if (!merged.has(key)) added++;
      merged.set(key, [dateStr, drawId, cleanRes]);
    } catch (e) {}
  }

  if (added > 0) {
    RAW_DATA[gameKey] = Array.from(merged.values()).sort((a, b) => {
      if (a[0] !== b[0]) return a[0].localeCompare(b[0]);
      return parseInt(a[1], 10) - parseInt(b[1], 10);
    });
  }
  return added;
}

let isSyncingLive = false;
async function syncLiveFromGitHub(manual = false) {
  if (isSyncingLive) return;
  isSyncingLive = true;
  const btn = document.getElementById('btnSyncNow');
  if (btn) btn.textContent = '⏳ Đang tải...';
  try {
    const base = 'https://raw.githubusercontent.com/vietvudanh/vietlott-data/main/data/';
    const ts = Date.now();
    const results = await Promise.all(
      Object.entries(LIVE_SYNC_FILES).map(async ([g, fn]) => {
        const resp = await fetch(`${base}${fn}?t=${ts}`, { cache: 'no-store' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return [g, await resp.text()];
      })
    );
    let addedTotal = 0;
    for (const [g, txt] of results) {
      addedTotal += parseAndMergeJsonl(g, txt);
    }
    if (addedTotal > 0) {
      delete ANALYTICS_CACHE['535'];
      delete ANALYTICS_CACHE['645'];
      delete ANALYTICS_CACHE['655'];
      initAllPredictions(true);
      prepareChartSeries();
      resetViewport(80);
      refreshAll();
      showToast(`Đã đồng bộ +${addedTotal} kỳ quay mới nhất!`);
    } else if (manual) {
      showToast('Dữ liệu hiện tại đã là mới nhất!');
    }
    if (btn) {
      btn.textContent = '🟢 Mới nhất';
      btn.classList.add('ind-active');
    }
  } catch (err) {
    if (btn) {
      btn.textContent = '🔄 Đồng bộ';
      btn.classList.remove('ind-active');
    }
    if (manual) showToast('Không thể kết nối GitHub — đang dùng dữ liệu sẵn có.');
  } finally {
    isSyncingLive = false;
  }
}

/* ==================== BOOTSTRAP ==================== */
(function init() {
  initAllPredictions(true);
  prepareChartSeries();
  resetViewport(80);
  setupEvents();
  refreshAll();
  syncLiveFromGitHub(false);
})();
</script>
</body>
</html>
"""


def build_html(compact_data: dict[str, list[list[Any]]]) -> Path:
    """Embed compact dataset JSON and ticket ledger into HTML template and write standalone output."""
    payload = json.dumps(compact_data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    tickets_path = BASE_DIR / "my_tickets.jsonl"
    tickets_list: list[dict[str, Any]] = []
    if tickets_path.exists():
        for line in tickets_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s:
                tickets_list.append(json.loads(s))
    tickets_payload = json.dumps(tickets_list, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")

    html = HTML_TEMPLATE.replace("__VIETLOTT_DATA_JSON__", payload).replace("__VIETLOTT_TICKETS_JSON__", tickets_payload)
    out_path = BASE_DIR / "vietlott_trading_predictor.html"
    out_path.write_text(html, encoding="utf-8")
    return out_path


def main() -> None:
    print("=== Syncing & validating Vietlott 5/35, 6/45, 6/55 datasets ===")
    compact_data = sync_all_datasets()
    out_path = build_html(compact_data)
    size_kb = out_path.stat().st_size / 1024
    print(f"=== Built {out_path.name} ({size_kb:.1f} KB) successfully ===")


if __name__ == "__main__":
    main()
