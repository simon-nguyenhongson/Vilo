---
name: vietlott-data
description: Hiểu cấu trúc dữ liệu xổ số Vietlott (Lotto 5/35, Mega 6/45 và Power 6/55). Kích hoạt khi cần đọc, ghi, truy vấn, hoặc thao tác với dữ liệu kết quả xổ số Vietlott.
---

# Vietlott Data Skill

Skill này cung cấp hiểu biết về cấu trúc dữ liệu xổ số Vietlott trong dự án.

## Tổng quan dự án

Dự án lưu trữ dữ liệu kết quả xổ số Vietlott dưới dạng JSONL (JSON Lines), mỗi dòng là một JSON object đại diện cho một kỳ quay số, và build ra giao diện HTML phân tích/dự đoán qua `update_and_build.py`.

## Cấu trúc thư mục

```
vietlott/
├── lotto535.jsonl                   # Dữ liệu Lotto 5/35
├── mega645.jsonl                    # Dữ liệu Mega 6/45
├── power655.jsonl                   # Dữ liệu Power 6/55
├── update_and_build.py              # Script đồng bộ dữ liệu & build HTML
├── vietlott_trading_predictor.html  # Dashboard biểu đồ chứng khoán & dự đoán
└── .agents/                         # Skills và cấu hình
```

## Định dạng dữ liệu

### Lotto 5/35 (`lotto535.jsonl`)

Mỗi dòng có cấu trúc:

```json
{"date": "2026-11-27", "id": "01033", "result": [3, 12, 18, 28, 33, 7], "process_time": "2026-11-27T15:47:00+07:00"}
```

| Trường | Kiểu | Mô tả |
|--------|------|--------|
| `date` | string | Ngày quay số (`YYYY-MM-DD`) |
| `id` | string | Mã kỳ quay (5 chữ số, zero-padded) |
| `result` | array[6] | 5 số chính (index `0–4`, sắp xếp tăng dần) + 1 số Đặc biệt (index `5`) |
| `process_time` | string | Thời điểm cập nhật dữ liệu |

**Quy tắc Lotto 5/35:**
- Chọn **5 số chính** từ tập **{1, 2, ..., 35}** (không trùng nhau, sắp xếp tăng dần)
- Chọn **1 số Đặc biệt (ĐB)** từ tập **{1, 2, ..., 12}** (lồng cầu riêng nên có thể trùng với số chính)
- Quay **2 lần/ngày** tất cả các ngày trong tuần: **13:00** và **21:00**

---

### Mega 6/45 (`mega645.jsonl`)

Mỗi dòng có cấu trúc:

```json
{"date": "2026-11-25", "id": "01593", "result": [3, 11, 17, 19, 30, 32], "process_time": "2026-11-25T12:00:06Z"}
```

| Trường | Kiểu | Mô tả |
|--------|------|--------|
| `date` | string | Ngày quay số (`YYYY-MM-DD`) |
| `id` | string | Mã kỳ quay (5 chữ số, zero-padded) |
| `result` | array[6] | 6 số trúng thưởng, đã sắp xếp tăng dần |
| `page` | int (tùy chọn) | Trang dữ liệu khi crawl |
| `process_time` | string | Thời điểm crawl dữ liệu |

**Quy tắc Mega 6/45:**
- Chọn **6 số** từ tập **{1, 2, ..., 45}** (không trùng nhau, sắp xếp tăng dần)
- Quay **3 lần/tuần** (Thứ 4, Thứ 6, Chủ nhật lúc **18:00**)

---

### Power 6/55 (`power655.jsonl`)

Mỗi dòng có cấu trúc:

```json
{"date": "2026-11-26", "id": "01429", "result": [1, 13, 28, 38, 40, 46, 5], "process_time": "2026-11-26T12:00:05Z"}
```

| Trường | Kiểu | Mô tả |
|--------|------|--------|
| `date` | string | Ngày quay số (`YYYY-MM-DD`) |
| `id` | string | Mã kỳ quay (5 chữ số, zero-padded) |
| `result` | array[7] | 6 số chính (index `0–5`, sắp xếp tăng dần) + 1 số Power xét Jackpot 2 (index `6`) |
| `page` | int (tùy chọn) | Trang dữ liệu khi crawl |
| `process_time` | string | Thời điểm crawl dữ liệu |

**Quy tắc Power 6/55:**
- **Khi quay thưởng:** Quay **6 số chính** từ **{1, ..., 55}** rồi rút thêm **1 số Power (số thứ 7)** từ **49 bóng còn lại** để xét giải Jackpot 2 (nên số thứ 7 trong dữ liệu lịch sử không trùng 6 số chính).
- **Khi mua vé cơ bản:** Người chơi **chỉ chọn đúng 6 số** từ **{1, ..., 55}** (không có ô chọn số đặc biệt riêng như 5/35).
- Quay **3 lần/tuần** (Thứ 3, Thứ 5, Thứ 7 lúc **18:00**)

---

## Thống kê dữ liệu hiện tại

| Loại | Số kỳ | Từ ngày | Đến ngày |
|------|--------|---------|----------|
| Lotto 5/35 | ~1,033+ | 2025-06-29 | 2026-11-27 |
| Mega 6/45 | ~1,396+ | 2017-10-25 | 2026-11-25 |
| Power 6/55 | ~1,428+ | 2017-08-01 | 2026-11-26 |

## Hướng dẫn đọc dữ liệu

### Python
```python
import json

def load_results(filepath):
    with open(filepath, 'r', encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]

lotto535 = load_results('lotto535.jsonl')
mega645 = load_results('mega645.jsonl')
power655 = load_results('power655.jsonl')
```

## Lưu ý quan trọng

1. **Dữ liệu sắp xếp theo thời gian tăng dần** — kỳ cũ nhất ở đầu file, mới nhất ở cuối.
2. **Encoding UTF-8** — luôn dùng UTF-8 khi đọc/ghi.
3. **Lotto 5/35 có 6 phần tử** (`5 chính + 1 ĐB 1–12`), **Mega 6/45 có 6 phần tử**, **Power 6/55 có 7 phần tử** (`6 chính + 1 Power`).
4. **Dữ liệu lỗi từ nguồn:** Nguồn `power655.jsonl` trên GitHub có 1 dòng lỗi (`#00944`, `2022-09-23`, chỉ có 6 số); `update_and_build.py` tự động lọc bỏ khi đồng bộ.
5. **Rebuild HTML:** Sau khi thêm kỳ mới vào `.jsonl`, chạy `python update_and_build.py` để cập nhật `vietlott_trading_predictor.html`.
