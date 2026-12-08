---
name: vietlott-backtest
description: Quy trình chuẩn khi người dùng gõ "BackTest" (hoặc yêu cầu backtest kỳ quay xổ số Vietlott 5/35, 6/45, 6/55). Tự động chạy đúng 100 lượt thử độc lập với cutoff dữ liệu trước giờ quay, đo số lần roll tới Độc Đắc, giải phẫu cấu trúc kỳ và rút ra Lesson Learned thực chiến.
---

# Vietlott BackTest Skill (100 Lượt Thử Độc Lập + Lesson Learned)

Kích hoạt NGAY khi người dùng nhắn **"BackTest"** (hoặc yêu cầu backtest một kỳ quay mới/vừa mở thưởng của **Lotto 5/35**, **Mega 6/45**, hoặc **Power 6/55**).

## Quy trình bắt buộc (3 bước)

### Bước 1: Xác định đài & kỳ cần BackTest
- Nếu người dùng chỉ nói `"BackTest"` không kèm tên đài/mã kỳ: lấy kỳ **mở thưởng gần nhất** đang nói tới trong hội thoại (hoặc kỳ mới nhất vừa cập nhật trong `lotto535.jsonl` / `mega645.jsonl` / `power655.jsonl`).
- Đảm bảo dữ liệu kỳ đó đã có trong file `.jsonl` tương ứng (nếu chưa có thì chạy `vietlott-scraper` trước).

### Bước 2: Chạy đúng **100 lượt thử độc lập** với cutoff trước giờ quay
Chạy script tích hợp sẵn trong workspace (dùng đa luồng `worker_threads`, strictly zero lookahead — chỉ dùng dữ liệu `0 .. targetIdx - 1`):

```bash
node "d:\0.Work\Claude Cowork\vietlott\backtest_draw.js" --game <535|645|655> [--id XXXXX] --trials 100
```

> **Lưu ý hiệu năng:**
> - Với `5/35` và `6/45`: 100 lượt chạy mất ~3–15 giây.
> - Với `6/55` (xác suất Jackpot 1 `1/28.989.675`, gấp ~7,4 lần `5/35`): có thể dùng `NotificationTimeoutSeconds: 120` để chờ đủ 100 lượt hoàn tất, không cắt giảm số lượt dưới 100 khi người dùng gọi `"BackTest"`.

### Bước 3: Trình bày kết quả & Lesson Learned chuẩn
Báo cáo ngắn gọn bằng tiếng Việt theo đúng 3 phần:
1. **Bảng kết quả 100 lượt thử độc lập (`Bộ Mới 3-Tầng + Số rơi` vs `Bộ Cũ exp(2.4)`):**
   - Ghi đủ `Trung vị (Median)`, `Trung bình (Mean)`, `P25`, `P75`, `Min`, `Max` và đối chiếu với mốc lý thuyết ngẫu nhiên đều.
2. **Giải phẫu cấu trúc kỳ quay (với dữ liệu cutoff trước giờ quay):**
   - Tổng, tỷ lệ Chẵn/Lẻ, số cặp liên tiếp.
   - Phân bổ 3 tầng điểm (`Top 1/3`, `Mid 1/3`, `Low 1/3`) và thứ hạng từng bóng trước giờ quay.
   - Số rơi lại trực tiếp từ kỳ ngay trước (`t-1`) và kỳ kế (`t-2`), cùng hành vi bóng Đặc Biệt (`ĐB` cho 5/35).
   - Đối chiếu với các vé người dùng đã mua trong `my_tickets.jsonl` (nếu có).
3. **Lesson Learned thực chiến cho kỳ tiếp theo:**
   - Rút ra điểm mô hình đã bắt đúng và điểm cần điều chỉnh (nếu có) về phân tầng, số rơi `t-1` / `t-2`, cặp liên tiếp, biên độ tổng hoặc ĐB.
   - Luôn kèm disclaimer ngắn rằng xổ số là ngẫu nhiên và kết quả backtest không đảm bảo trúng thưởng tương lai.
