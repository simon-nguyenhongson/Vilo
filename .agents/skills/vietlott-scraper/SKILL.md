---
name: vietlott-scraper
description: Crawl và cập nhật dữ liệu kết quả xổ số Vietlott (Lotto 5/35, Mega 6/45, Power 6/55), bao gồm đồng bộ hàng loạt từ GitHub và lấy nhanh kỳ quay mới nhất trong ngày (trưa 13:00, tối 18:00/21:00). Kích hoạt khi cần lấy dữ liệu mới, cập nhật kết quả mới nhất trong ngày, hoặc kiểm tra kỳ quay gần nhất.
---

# Vietlott Scraper Skill

Skill này hướng dẫn quy trình cập nhật **đầy đủ và mới nhất trong ngày** cho cả 3 sản phẩm **Lotto 5/35**, **Mega 6/45**, và **Power 6/55**.

## Yêu cầu tiên quyết

Đọc skill `vietlott-data` để hiểu cấu trúc JSONL đích (`lotto535.jsonl`, `mega645.jsonl`, `power655.jsonl`).

## Cấu hình sản phẩm & Lịch quay số (Giờ Việt Nam +07:00)

| Sản phẩm | File dữ liệu | GitHub file | Số lượng số | Phạm vi | Lịch quay số |
|----------|--------------|-------------|-------------|---------|--------------|
| **Lotto 5/35** | `lotto535.jsonl` | `power535.jsonl` | 5 chính + 1 ĐB | Chính: `1–35`, ĐB: `1–12` | **Hằng ngày** (`13:00` & `21:00`) |
| **Mega 6/45** | `mega645.jsonl` | `power645.jsonl` | 6 chính | `1–45` | **Thứ 4, Thứ 6, Chủ Nhật** (`18:00`) |
| **Power 6/55** | `power655.jsonl` | `power655.jsonl` | 6 chính + 1 Power | `1–55` (Power không trùng số chính) | **Thứ 3, Thứ 5, Thứ 7** (`18:00`) |

---

## Quy trình cập nhật 2 tầng (Bắt buộc)

### Tầng 1: Đồng bộ lịch sử từ kho `vietvudanh/vietlott-data`

Kho GitHub `https://raw.githubusercontent.com/vietvudanh/vietlott-data/main/data/` tự động crawl **2 lần/ngày** vào khoảng **`07:00`** (`00:00 UTC`) và **`19:00`** (`12:00 UTC`) giờ Việt Nam.

Chạy script tích hợp trong workspace:

```bash
python "d:\0.Work\Claude Cowork\vietlott\update_and_build.py"
```

Script này sẽ:
1. Tải mới nhất `power535.jsonl`, `power645.jsonl`, `power655.jsonl`.
2. Gộp `local_lines + remote_lines` để **giữ nguyên các kỳ quay trong ngày đã thêm cục bộ** trước khi GitHub kịp đồng bộ.
3. Kiểm tra hợp lệ từng kỳ (tự loại bỏ dòng lỗi, ví dụ `#00944` ngày `2022-09-23` của `power655` chỉ có 6 số), khử trùng lặp và sắp xếp tăng dần theo thời gian.
4. Build lại file `vietlott_trading_predictor.html`.

---

### Tầng 2: Lấy kỳ quay mới nhất **trong ngày** (Intraday Live Sync)

Vì kho GitHub chỉ cập nhật lúc ~`07:00` và ~`19:00`, các kỳ quay vừa diễn ra trong ngày (đặc biệt là **Lotto 5/35 kỳ trưa `13:00`**, **Mega 6/45 / Power 6/55 `18:00`** trước 19:00, hoặc **Lotto 5/35 kỳ tối `21:00`** trước 07:00 sáng hôm sau) sẽ **chưa có trên GitHub**.

#### Bước 2.1: Phát hiện kỳ trong ngày còn thiếu

Chạy đoạn Python kiểm tra nhanh theo giờ địa phương (`+07:00`):

```python
import json
from datetime import datetime, timedelta
from pathlib import Path

def load_jsonl(path):
    return [json.loads(l) for l in Path(path).read_text(encoding='utf-8').splitlines() if l.strip()]

def detect_missing_intraday_draws(base_dir='.'):
    now = datetime.now()
    today_str = now.strftime('%Y-%m-%d')
    missing = []

    # 1. Lotto 5/35: quay mỗi ngày lúc 13:00 và 21:00 (cộng 15 phút công bố)
    rows_535 = load_jsonl(Path(base_dir) / 'lotto535.jsonl')
    last_535 = rows_535[-1]
    next_id_535 = int(last_535['id']) + 1
    today_535 = [r for r in rows_535 if r['date'] == today_str]
    if now.hour > 13 or (now.hour == 13 and now.minute >= 15):
        if len(today_535) == 0:
            missing.append(('535', today_str, f'{next_id_535:05d}', '13:00'))
            next_id_535 += 1
    if now.hour > 21 or (now.hour == 21 and now.minute >= 15):
        if len(today_535) < 2:
            missing.append(('535', today_str, f'{next_id_535:05d}', '21:00'))

    # 2. Mega 6/45 (T4=2, T6=4, CN=6 lúc 18:00) & Power 6/55 (T3=1, T5=3, T7=5 lúc 18:00)
    if now.hour > 18 or (now.hour == 18 and now.minute >= 15):
        if now.weekday() in {2, 4, 6}:
            rows_645 = load_jsonl(Path(base_dir) / 'mega645.jsonl')
            if rows_645[-1]['date'] < today_str:
                missing.append(('645', today_str, f"{int(rows_645[-1]['id']) + 1:05d}", '18:00'))
        if now.weekday() in {1, 3, 5}:
            rows_655 = load_jsonl(Path(base_dir) / 'power655.jsonl')
            if rows_655[-1]['date'] < today_str:
                missing.append(('655', today_str, f"{int(rows_655[-1]['id']) + 1:05d}", '18:00'))

    return missing

print(detect_missing_intraday_draws())
```

#### Bước 2.2: Tra cứu kết quả trong ngày bằng `search_web` (Ưu tiên)

> **Lưu ý quan trọng:** Các trang kết quả (`vietlott.vn`, `xsmn.mobi`, `ketquadientoan.com`) thường trả `HTTP 503` hoặc ngắt kết nối TLS khi gọi trực tiếp bằng Python `urllib`/`requests`. **Hãy dùng tool `search_web` trước** để lấy kết quả nhanh và ổn định.

Mẫu truy vấn `search_web` chính xác (chỉ rõ mã kỳ quay + ngày `DD/MM/YYYY` + khung giờ):
- **Lotto 5/35:** `kết quả xổ số Vietlott Lotto 5/35 ngày DD/MM/YYYY kỳ XXXXX 13h` (hoặc `21h`)
- **Mega 6/45:** `kết quả xổ số Vietlott Mega 6/45 ngày DD/MM/YYYY kỳ XXXXX`
- **Power 6/55:** `kết quả xổ số Vietlott Power 6/55 ngày DD/MM/YYYY kỳ XXXXX`

Luôn đối chiếu đúng **mã kỳ `#XXXXX`**, **ngày `DD/MM/YYYY`**, và **khung giờ quay** trước khi ghi vào dữ liệu. (Nếu `search_web` chưa có hoặc cần lấy trực tiếp từ DOM, dùng `browser` subagent mở `https://vietlott.vn` làm phương án dự phòng.)

#### Bước 2.3: Kiểm tra hợp lệ, ghi bổ sung & build lại HTML

Dùng hàm kiểm tra nghiêm ngặt theo thể lệ từng loại trước khi append vào file `.jsonl`:

```python
import json
from datetime import datetime

def validate_lotto535(draw):
    """Validate kết quả Lotto 5/35 (5 chính 1-35 + 1 ĐB 1-12)"""
    assert len(draw['result']) == 6, "Phải có đúng 6 số (5 chính + 1 ĐB)"
    main_nums = draw['result'][:5]
    special_num = draw['result'][5]
    assert all(1 <= n <= 35 for n in main_nums), "Số chính phải từ 1-35"
    assert 1 <= special_num <= 12, "Số ĐB phải từ 1-12"
    assert len(set(main_nums)) == 5, "5 số chính không được trùng"
    assert main_nums == sorted(main_nums), "5 số chính phải sắp xếp tăng dần"
    return True

def validate_mega645(draw):
    """Validate kết quả Mega 6/45 (6 số 1-45)"""
    assert len(draw['result']) == 6, "Phải có đúng 6 số"
    assert all(1 <= n <= 45 for n in draw['result']), "Số phải từ 1-45"
    assert len(set(draw['result'])) == 6, "Các số không được trùng"
    assert draw['result'] == sorted(draw['result']), "Phải sắp xếp tăng dần"
    return True

def validate_power655(draw):
    """Validate kết quả Power 6/55 (6 chính + 1 Power từ 49 bóng còn lại)"""
    assert len(draw['result']) == 7, "Phải có đúng 7 số (6 chính + 1 Power)"
    main_nums = draw['result'][:6]
    power_num = draw['result'][6]
    assert all(1 <= n <= 55 for n in main_nums), "Số chính phải từ 1-55"
    assert 1 <= power_num <= 55, "Số Power phải từ 1-55"
    assert len(set(main_nums)) == 6, "6 số chính không được trùng"
    assert power_num not in main_nums, "Số Power quay thưởng không trùng 6 số chính"
    assert main_nums == sorted(main_nums), "6 số chính phải sắp xếp tăng dần"
    return True
```

Sau khi append kỳ mới vào `lotto535.jsonl` / `mega645.jsonl` / `power655.jsonl`, **luôn chạy lại**:

```bash
python "d:\0.Work\Claude Cowork\vietlott\update_and_build.py"
```

để khử trùng lặp, sắp xếp chuẩn và cập nhật dữ liệu mới nhất vào `vietlott_trading_predictor.html`.

---

## Quy trình hoàn chỉnh khi người dùng yêu cầu "cập nhật mới nhất" / "Update backtest"

1. **Đồng bộ chiều kéo về (Pull từ `origin/main`):** Chạy `git fetch origin`; nếu `origin/main` có commit mới từ GitHub Cloud, chạy `git pull --rebase --autostash origin main` trước để lấy đầy đủ vé đã mua và kết quả kỳ quay mới nhất.
2. Chạy `python "d:\0.Work\Claude Cowork\vietlott\update_and_build.py"` để kéo tất cả kỳ đã có trên kho nguồn và đồng bộ HTML.
3. Chạy `detect_missing_intraday_draws()` để kiểm tra xem theo giờ hiện tại có kỳ trưa (`13:00`) hoặc kỳ tối (`18:00`/`21:00`) nào **trong ngày** vừa quay xong mà chưa có trong file không.
4. Nếu có kỳ thiếu trong ngày, dùng `search_web` tra đúng mã kỳ + ngày, validate theo `validate_*`, ghi bổ sung vào file `.jsonl` tương ứng và chạy lại `update_and_build.py`.
5. Chạy `python "d:\0.Work\Claude Cowork\vietlott\backtest_tickets.py"` để cập nhật `backtest_report.md`, sau đó **commit & push chiều đẩy lên `https://github.com/simon-nguyenhongson/Vilo` (`git push origin main`) rồi chạy lại `git fetch origin` để xác nhận đồng bộ**.
6. Báo lại cho người dùng trạng thái kéo/đẩy Git, mã kỳ, ngày giờ, bộ số mới nhất và kết quả đối soát vé.
