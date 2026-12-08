# Vietlott Workspace Rules (`AGENTS.md`)

## 1. Quy tắc bắt buộc: Đồng bộ Git 2 chiều (`Vilo`)
Vì người dùng làm việc song song trên cả **Local** và **GitHub Cloud (`Vilo`)**, mọi phiên cập nhật phải đồng bộ **2 chiều** (`pull` trước, `push` sau) với `https://github.com/simon-nguyenhongson/Vilo` (remote `origin`, branch `main`):

### Bước 0 — Kéo mới từ GitHub TRƯỚC KHI làm việc
Trước khi kiểm tra sổ vé, cập nhật kết quả kỳ quay, roll vé mới hoặc chạy `BackTest`:
```powershell
git fetch origin
git status -sb
```
- Nếu `origin/main` mới hơn local (`behind`), **bắt buộc pull về trước** (dùng `--autostash` nếu có thay đổi cục bộ, kiểm tra kỹ không ghi đè mất vé trong `my_tickets.jsonl`):
  ```powershell
  git pull --rebase --autostash origin main
  ```

### Bước cuối — Đẩy lên GitHub SAU KHI Update Backtest
Mỗi khi thực hiện **Update Backtest** (bao gồm khi cập nhật kết quả kỳ quay mới, đối soát sổ vé, hoặc khi người dùng xác nhận `"đã mua"` và cập nhật lại backtest):

1. Đồng bộ dữ liệu & rebuild dashboard:
   ```powershell
   python update_and_build.py
   ```
2. Chạy đối soát & xuất báo cáo backtest:
   ```powershell
   python backtest_tickets.py
   ```
3. **BẮT BUỘC commit và push toàn bộ cập nhật lên `origin/main`:**
   ```powershell
   git add -A
   git commit -m "chore(backtest): <mô tả kỳ quay / mã vé vừa cập nhật>"
   git push origin main
   ```
4. **Kiểm tra chéo sau khi push** (vì kết nối proxy đôi khi ngắt sideband sau khi GitHub đã nhận gói):
   ```powershell
   git fetch origin
   git status -sb
   ```
   - Luôn báo cáo rõ trạng thái pull (nếu có kéo commit từ Cloud), mã commit mới (`hash`) và xác nhận `origin/main` đã đồng bộ cho người dùng.

## 2. Quy tắc sổ vé (`my_tickets.jsonl`)
- Không tự ý ghi vé gợi ý vào `my_tickets.jsonl` khi người dùng chưa xác nhận đã mua.
- Khi người dùng xác nhận đã mua, ghi vé vào `my_tickets.jsonl`, chạy đủ bước `update_and_build.py` + `backtest_tickets.py`, và **push lên `https://github.com/simon-nguyenhongson/Vilo`**.
