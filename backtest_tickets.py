#!/usr/bin/env python3
"""
Vietlott Ticket Ledger & Historical Backtest Reporter.

Reads purchased tickets from `my_tickets.jsonl`, settles completed draws against
`lotto535.jsonl`, `mega645.jsonl`, and `power655.jsonl`, runs a full historical
backtest for each ticket across all historical draws of its product, writes
`backtest_report.md`, and prints a concise summary.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
TICKETS_PATH = BASE_DIR / "my_tickets.jsonl"
REPORT_PATH = BASE_DIR / "backtest_report.md"

GAME_FILES = {
    "535": ("Lotto 5/35", BASE_DIR / "lotto535.jsonl"),
    "645": ("Mega 6/45", BASE_DIR / "mega645.jsonl"),
    "655": ("Power 6/55", BASE_DIR / "power655.jsonl"),
}


def fmt_vnd(amount: int) -> str:
    """Format integer VND with dot thousand separators."""
    return f"{amount:,}".replace(",", ".") + "đ"


def fmt_nums(nums: list[int], special: int | None = None) -> str:
    """Format zero-padded numbers cleanly."""
    main_str = " - ".join(f"{n:02d}" for n in sorted(nums))
    if special is not None:
        return f"{main_str} | ĐB {special:02d}"
    return main_str


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Load non-empty JSONL lines from path."""
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s:
            rows.append(json.loads(s))
    return rows


def evaluate_535(ticket_main: set[int], ticket_sp: int | None, draw_res: list[int]) -> tuple[str | None, int, bool, int]:
    """Evaluate Lotto 5/35 draw. Returns (tier, prize_vnd, sp_matched, main_hits)."""
    draw_main = set(draw_res[:5])
    draw_sp = draw_res[5]
    hits = len(ticket_main & draw_main)
    sp_hit = ticket_sp is not None and ticket_sp == draw_sp

    if hits == 5 and sp_hit:
        return ("Độc Đắc (5+ĐB)", 6_000_000_000, True, hits)
    if hits == 5:
        return ("Giải Nhất (5)", 10_000_000, False, hits)
    if hits == 4 and sp_hit:
        return ("Giải Nhì (4+ĐB)", 5_000_000, True, hits)
    if hits == 4:
        return ("Giải Ba (4)", 500_000, False, hits)
    if hits == 3 and sp_hit:
        return ("Giải Tư (3+ĐB)", 100_000, True, hits)
    if hits == 3:
        return ("Giải Năm (3)", 30_000, False, hits)
    if sp_hit:
        return (f"Khuyến Khích ({hits}+ĐB)", 10_000, True, hits)
    return (None, 0, False, hits)


def evaluate_645(ticket_main: set[int], draw_res: list[int]) -> tuple[str | None, int, bool, int]:
    """Evaluate Mega 6/45 draw."""
    hits = len(ticket_main & set(draw_res[:6]))
    if hits == 6:
        return ("Jackpot (6)", 12_000_000_000, False, hits)
    if hits == 5:
        return ("Giải Nhất (5)", 10_000_000, False, hits)
    if hits == 4:
        return ("Giải Nhì (4)", 300_000, False, hits)
    if hits == 3:
        return ("Giải Ba (3)", 30_000, False, hits)
    return (None, 0, False, hits)


def evaluate_655(ticket_main: set[int], draw_res: list[int]) -> tuple[str | None, int, bool, int]:
    """Evaluate Power 6/55 draw (6 bought numbers vs 6 main + 1 Power)."""
    draw_main = set(draw_res[:6])
    draw_pw = draw_res[6]
    hits = len(ticket_main & draw_main)
    pw_hit = draw_pw in ticket_main

    if hits == 6:
        return ("Jackpot 1 (6)", 30_000_000_000, False, hits)
    if hits == 5 and pw_hit:
        return ("Jackpot 2 (5+PW)", 3_000_000_000, True, hits)
    if hits == 5:
        return ("Giải Nhất (5)", 40_000_000, False, hits)
    if hits == 4:
        return ("Giải Nhì (4)", 500_000, False, hits)
    if hits == 3:
        return ("Giải Ba (3)", 50_000, False, hits)
    return (None, 0, pw_hit, hits)


def eval_ticket(game: str, ticket_main: list[int], ticket_sp: int | None, draw_res: list[int]) -> tuple[str | None, int, bool, int]:
    """Dispatch prize evaluation by game code."""
    main_set = set(ticket_main)
    if game == "535":
        return evaluate_535(main_set, ticket_sp, draw_res)
    if game == "645":
        return evaluate_645(main_set, draw_res)
    if game == "655":
        return evaluate_655(main_set, draw_res)
    raise ValueError(f"Unsupported game: {game}")


def main() -> None:
    tickets = load_jsonl(TICKETS_PATH)
    datasets: dict[str, list[dict[str, Any]]] = {}
    draw_maps: dict[str, dict[str, dict[str, Any]]] = {}

    for g, (_, path) in GAME_FILES.items():
        rows = load_jsonl(path)
        datasets[g] = rows
        draw_maps[g] = {str(r["id"]).zfill(5): r for r in rows}

    total_spent_all = 0
    settled_spent = 0
    pending_spent = 0
    total_won = 0
    settled_count = 0
    settled_wins = 0

    settlement_rows: list[dict[str, Any]] = []
    backtest_rows: list[dict[str, Any]] = []

    for t in tickets:
        tid = t["ticket_id"]
        game = t["game"]
        game_name = GAME_FILES[game][0]
        draw_id = str(t["draw_id"]).zfill(5)
        cost = int(t.get("cost", 10000))
        t_main = [int(x) for x in t["main"]]
        t_sp = int(t["special"]) if t.get("special") is not None else None
        total_spent_all += cost

        draw_obj = draw_maps[game].get(draw_id)
        if draw_obj is not None:
            tier, prize, sp_hit, main_hits = eval_ticket(game, t_main, t_sp, draw_obj["result"])
            settled_count += 1
            settled_spent += cost
            total_won += prize
            if prize > 0:
                settled_wins += 1
            matched_nums = sorted(set(t_main) & set(draw_obj["result"][: (5 if game == "535" else 6)]))
            match_desc = ", ".join(f"{n:02d}" for n in matched_nums) if matched_nums else "0 số"
            if game == "535" and sp_hit:
                match_desc += f" + ĐB {t_sp:02d}"
            elif game == "655" and sp_hit:
                match_desc += f" + PW {draw_obj['result'][6]:02d}"

            draw_res_str = fmt_nums(
                draw_obj["result"][: (5 if game == "535" else 6)],
                draw_obj["result"][5] if game == "535" else None,
            )
            if game == "655":
                draw_res_str += f" | PW {draw_obj['result'][6]:02d}"

            settlement_rows.append({
                "tid": tid,
                "game_name": game_name,
                "draw_id": draw_id,
                "draw_date": t["draw_date"],
                "session": t.get("session", ""),
                "ticket_str": fmt_nums(t_main, t_sp),
                "status": "Đã mở thưởng",
                "draw_res": draw_res_str,
                "matched": match_desc,
                "tier": tier or "Không trúng",
                "cost": cost,
                "prize": prize,
            })
        else:
            pending_spent += cost
            settlement_rows.append({
                "tid": tid,
                "game_name": game_name,
                "draw_id": draw_id,
                "draw_date": t["draw_date"],
                "session": t.get("session", ""),
                "ticket_str": fmt_nums(t_main, t_sp),
                "status": "Chờ quay",
                "draw_res": "—",
                "matched": "—",
                "tier": "Chờ kết quả",
                "cost": cost,
                "prize": 0,
            })

        # Part 2: Historical Backtest across ALL draws of that game
        hist_draws = datasets[game]
        tier_counts: Counter[str] = Counter()
        hist_win_draws = 0
        hist_prize_total = 0
        best_rank = (-1, -1, 0)  # (prize, main_hits, sp_hit)
        best_draw_info: dict[str, Any] | None = None

        for d in hist_draws:
            tier, prize, sp_hit, m_hits = eval_ticket(game, t_main, t_sp, d["result"])
            if prize > 0 and tier is not None:
                hist_win_draws += 1
                hist_prize_total += prize
                # Group Khuyến Khích sub-counts cleanly into one bucket
                bucket = "Khuyến Khích" if tier.startswith("Khuyến Khích") else tier
                tier_counts[bucket] += 1
            rank = (prize, m_hits, 1 if sp_hit else 0)
            if rank > best_rank:
                best_rank = rank
                best_draw_info = {
                    "id": d["id"],
                    "date": d["date"],
                    "tier": tier or f"Trùng {m_hits} số chính",
                    "prize": prize,
                    "main_hits": m_hits,
                    "sp_hit": sp_hit,
                }

        n_hist = len(hist_draws)
        hit_rate = (hist_win_draws / n_hist * 100) if n_hist else 0.0
        hist_cost = n_hist * cost
        hist_roi = ((hist_prize_total - hist_cost) / hist_cost * 100) if hist_cost else 0.0

        backtest_rows.append({
            "tid": tid,
            "game_name": game_name,
            "ticket_str": fmt_nums(t_main, t_sp),
            "n_hist": n_hist,
            "win_draws": hist_win_draws,
            "hit_rate": hit_rate,
            "hist_prize": hist_prize_total,
            "hist_cost": hist_cost,
            "hist_roi": hist_roi,
            "tier_counts": dict(tier_counts),
            "best": best_draw_info,
        })

    net_pnl = total_won - settled_spent
    roi_pct = (net_pnl / settled_spent * 100) if settled_spent else 0.0
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M")

    # Build Markdown report
    lines = [
        "# Báo Cáo Tổng Hợp & Backtest Các Vé Đã Mua",
        "",
        f"*Cập nhật lúc: `{now_str}`*",
        "",
        "## 1. Tổng Quan Tài Chính Thực Tế (P&L)",
        "",
        "| Chỉ số | Giá trị |",
        "|--------|---------|",
        f"| Tổng số vé đã ghi nhận | **{len(tickets)} vé** ({settled_count} đã xổ, {len(tickets) - settled_count} chờ quay) |",
        f"| Tổng tiền đã chi (cả vé chờ quay) | **{fmt_vnd(total_spent_all)}** |",
        f"| Tiền vốn các kỳ đã có kết quả | **{fmt_vnd(settled_spent)}** *(đang chờ quay: {fmt_vnd(pending_spent)})* |",
        f"| Tổng tiền đã trúng thưởng | **{fmt_vnd(total_won)}** ({settled_wins}/{settled_count} vé có giải) |",
        f"| Lãi / Lỗ ròng (các kỳ đã xổ) | **{'+' if net_pnl > 0 else ''}{fmt_vnd(net_pnl)}** |",
        f"| ROI thực tế (đã xổ) | **{roi_pct:+.1f}%** |",
        "",
        "## 2. Chi Tiết Đối Soát Từng Vé Đã Mua",
        "",
        "| Mã | Đài | Kỳ Quay | Ngày & Giờ | Bộ Số Đã Mua | Kết Quả Mở Thưởng | Trùng Khớp | Trạng Thái / Giải | Tiền Vé | Trúng Thưởng |",
        "|----|-----|---------|------------|--------------|-------------------|------------|-------------------|---------|--------------|",
    ]

    for r in settlement_rows:
        dt_fmt = f"{r['draw_date'][8:10]}/{r['draw_date'][5:7]}/{r['draw_date'][:4]} {r['session']}".strip()
        lines.append(
            f"| {r['tid']} | {r['game_name']} | #{r['draw_id']} | {dt_fmt} | `{r['ticket_str']}` | "
            f"`{r['draw_res']}` | {r['matched']} | **{r['tier']}** | {fmt_vnd(r['cost'])} | **{fmt_vnd(r['prize'])}** |"
        )

    lines.extend([
        "",
        "## 3. Backtest Lịch Sử Toàn Bộ Các Kỳ Quay",
        "",
        "> Kiểm tra giả định: nếu mua cố định từng bộ số này xuyên suốt toàn bộ lịch sử kỳ quay của đài tương ứng (`10.000đ/kỳ`).",
        "",
        "| Mã | Đài | Bộ Số | Số Kỳ Test | Số Kỳ Trúng | Tỷ Lệ Trúng | Thành Tích Cao Nhất Lịch Sử | Phân Bổ Giải Thưởng | Tổng Thu / Vốn (ROI) |",
        "|----|-----|-------|------------|-------------|-------------|-----------------------------|----------------------|----------------------|",
    ])

    for b in backtest_rows:
        best = b["best"]
        best_str = (
            f"#{best['id']} ({best['date'][8:10]}/{best['date'][5:7]}/{best['date'][:4]}): **{best['tier']}**"
            if best else "—"
        )
        tiers_str = ", ".join(f"{k}: {v}" for k, v in b["tier_counts"].items()) or "Chưa có giải"
        lines.append(
            f"| {b['tid']} | {b['game_name']} | `{b['ticket_str']}` | {b['n_hist']} | **{b['win_draws']}** | "
            f"{b['hit_rate']:.2f}% | {best_str} | {tiers_str} | {fmt_vnd(b['hist_prize'])} / {fmt_vnd(b['hist_cost'])} ({b['hist_roi']:+.1f}%) |"
        )

    lines.extend([
        "",
        "> ⚠️ **Lưu ý:** Xổ số là trò chơi hoàn toàn ngẫu nhiên. Kết quả backtest trên dữ liệu quá khứ chỉ mang tính thống kê tham khảo và **KHÔNG** phản ánh xác suất trúng trong tương lai. Hãy chơi có trách nhiệm.",
        "",
    ])

    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")

    # Concise stdout summary
    print(f"=== BACKTEST & TỔNG HỢP VÉ ĐÃ MUA ({len(tickets)} vé) ===")
    print(f"Đã xổ: {settled_count} vé | Vốn đã xổ: {fmt_vnd(settled_spent)} | Trúng: {fmt_vnd(total_won)} | Ròng: {fmt_vnd(net_pnl)} ({roi_pct:+.1f}%)")
    print(f"Đang chờ quay: {len(tickets) - settled_count} vé ({fmt_vnd(pending_spent)})")
    print("--- Chi tiết ---")
    for r in settlement_rows:
        print(f"  {r['tid']} [{r['game_name']} #{r['draw_id']}] {r['ticket_str']} -> {r['status']} | {r['matched']} | {r['tier']} ({fmt_vnd(r['prize'])})")
    print("--- Backtest lịch sử ---")
    for b in backtest_rows:
        best = b["best"]
        best_txt = f"#{best['id']} ({best['date']}): {best['tier']}" if best else "-"
        print(f"  {b['tid']} ({b['n_hist']} kỳ): trúng {b['win_draws']} ({b['hit_rate']:.2f}%), ROI {b['hist_roi']:+.1f}%, cao nhất: {best_txt} | {b['tier_counts']}")
    print(f"Report written: {REPORT_PATH}")


if __name__ == "__main__":
    main()
