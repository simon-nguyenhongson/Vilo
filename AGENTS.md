# Vietlott Workspace Rules (`AGENTS.md`)

## 1. Quy tắc bắt buộc: Push Git sau mỗi lần Update Backtest
Mỗi khi thực hiện **Update Backtest** (bao gồm khi cập nhật kết quả kỳ quay mới, đối soát sổ vé, hoặc khi người dùng xác nhận `"đã mua"` và cập nhật lại backtest):

1. Đồng bộ dữ liệu & rebuild dashboard:
   ```powershell
   python update_and_build.py
   ```
2. Chạy đối soát & xuất báo cáo backtest:
   ```powershell
   python backtest_tickets.py
   ```
3. **BẮT BUỘC commit và push toàn bộ cập nhật lên GitHub (`https://github.com/simon-nguyenhongson/Vilo` — remote `origin`, branch `main`):**
   ```powershell
   git add -A
   git commit -m "chore(backtest): <mô tả kỳ quay / mã vé vừa cập nhật>"
   git push origin main
   ```
   - Luôn báo cáo rõ mã commit (`hash`) và trạng thái `git push` cho người dùng sau khi hoàn tất.

## 2. Quy tắc sổ vé (`my_tickets.jsonl`)
- Không tự ý ghi vé gợi ý vào `my_tickets.jsonl` khi người dùng chưa xác nhận đã mua.
- Khi người dùng xác nhận đã mua, ghi vé vào `my_tickets.jsonl`, chạy đủ bước `update_and_build.py` + `backtest_tickets.py`, và **push lên `https://github.com/simon-nguyenhongson/Vilo`**.
