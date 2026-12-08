---
name: vietlott-prediction
description: Dự đoán số xổ số Vietlott dựa trên các phương pháp thống kê và machine learning. Kích hoạt khi người dùng muốn gợi ý số, dự đoán kết quả, hoặc tạo bộ số cho kỳ quay tiếp theo.
---

# Vietlott Prediction Skill

Skill này hướng dẫn cách tạo dự đoán/gợi ý số xổ số Vietlott dựa trên phân tích dữ liệu lịch sử.

## Yêu cầu tiên quyết

- Đọc skill `vietlott-data` để hiểu cấu trúc dữ liệu
- Đọc skill `vietlott-analysis` để hiểu các phương pháp phân tích

## ⚠️ Disclaimer bắt buộc

**LUÔN LUÔN** hiển thị disclaimer khi đưa ra dự đoán:

> **Lưu ý:** Xổ số là trò chơi hoàn toàn ngẫu nhiên. Không có phương pháp nào có thể dự đoán chính xác kết quả xổ số. Các gợi ý dưới đây chỉ dựa trên phân tích thống kê lịch sử và KHÔNG đảm bảo trúng thưởng. Hãy chơi có trách nhiệm.

## Các phương pháp gợi ý số

### 1. Phương pháp tần suất (Frequency-based)

Chọn các số xuất hiện nhiều nhất (hot numbers) kết hợp với số ít xuất hiện (cold numbers, dựa trên giả thuyết "đến lượt").

```python
def frequency_based_prediction(results, lottery_type='mega645', n_sets=5):
    """Gợi ý dựa trên tần suất"""
    import random
    from collections import Counter

    max_num = 45 if lottery_type == 'mega645' else 55
    pick_count = 6

    # Tần suất toàn bộ
    counter = Counter()
    for draw in results:
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        counter.update(nums)

    # Tần suất gần đây (30 kỳ)
    recent_counter = Counter()
    for draw in results[-30:]:
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        recent_counter.update(nums)

    # Trọng số = tần suất tổng + 2 * tần suất gần đây
    weights = {}
    for n in range(1, max_num + 1):
        weights[n] = counter.get(n, 0) + 2 * recent_counter.get(n, 0)

    numbers = list(range(1, max_num + 1))
    weight_list = [weights[n] for n in numbers]

    predictions = []
    for _ in range(n_sets):
        chosen = set()
        while len(chosen) < pick_count:
            picked = random.choices(numbers, weights=weight_list, k=1)[0]
            chosen.add(picked)
        predictions.append(sorted(chosen))

    return predictions
```

### 2. Phương pháp khoảng cách (Gap-based)

Chọn các số đã lâu chưa xuất hiện (overdue numbers).

```python
def gap_based_prediction(results, lottery_type='mega645', n_sets=5):
    """Gợi ý dựa trên số chưa xuất hiện lâu"""
    import random

    max_num = 45 if lottery_type == 'mega645' else 55
    pick_count = 6

    last_seen = {}
    for idx, draw in enumerate(results):
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        for n in nums:
            last_seen[n] = idx

    total = len(results)
    gaps = {n: total - last_seen.get(n, -1) for n in range(1, max_num + 1)}

    numbers = list(range(1, max_num + 1))
    weight_list = [gaps[n] for n in numbers]

    predictions = []
    for _ in range(n_sets):
        chosen = set()
        while len(chosen) < pick_count:
            picked = random.choices(numbers, weights=weight_list, k=1)[0]
            chosen.add(picked)
        predictions.append(sorted(chosen))

    return predictions
```

### 3. Phương pháp kết hợp (Hybrid)

Kết hợp nhiều yếu tố: tần suất, khoảng cách, chẵn/lẻ, cao/thấp.

```python
def hybrid_prediction(results, lottery_type='mega645', n_sets=5):
    """Gợi ý kết hợp nhiều yếu tố"""
    import random
    from collections import Counter

    max_num = 45 if lottery_type == 'mega645' else 55
    mid = max_num // 2
    pick_count = 6

    # Tính các chỉ số
    counter = Counter()
    recent_counter = Counter()
    last_seen = {}

    for idx, draw in enumerate(results):
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        counter.update(nums)
        if idx >= len(results) - 30:
            recent_counter.update(nums)
        for n in nums:
            last_seen[n] = idx

    total = len(results)

    predictions = []
    for _ in range(n_sets):
        chosen = []
        numbers = list(range(1, max_num + 1))
        random.shuffle(numbers)

        # Đảm bảo cân bằng chẵn/lẻ (3-3 hoặc 2-4 hoặc 4-2)
        target_even = random.choice([2, 3, 3, 3, 4])
        target_low = random.choice([2, 3, 3, 3, 4])

        evens = [n for n in numbers if n % 2 == 0]
        odds = [n for n in numbers if n % 2 != 0]
        lows = [n for n in numbers if n <= mid]
        highs = [n for n in numbers if n > mid]

        # Scoring
        scores = {}
        for n in range(1, max_num + 1):
            freq_score = counter.get(n, 0) / max(counter.values())
            recent_score = recent_counter.get(n, 0) / max(max(recent_counter.values()), 1)
            gap = total - last_seen.get(n, -1)
            gap_score = min(gap / 20, 1.0)
            scores[n] = freq_score * 0.3 + recent_score * 0.4 + gap_score * 0.3

        # Chọn số theo score với ràng buộc
        candidates = sorted(scores.items(), key=lambda x: -x[1])
        even_count = 0
        low_count = 0

        for num, score in candidates:
            if len(chosen) >= pick_count:
                break
            is_even = num % 2 == 0
            is_low = num <= mid

            if is_even and even_count >= target_even:
                continue
            if not is_even and (pick_count - len(chosen)) <= (target_even - even_count):
                continue
            if is_low and low_count >= target_low:
                continue

            chosen.append(num)
            if is_even:
                even_count += 1
            if is_low:
                low_count += 1

        # Bổ sung nếu chưa đủ
        remaining = [n for n in range(1, max_num + 1) if n not in chosen]
        random.shuffle(remaining)
        while len(chosen) < pick_count:
            chosen.append(remaining.pop())

        predictions.append(sorted(chosen))

    return predictions
```

### 4. Dự đoán số Power (cho Power 6/55)

```python
def predict_power_number(results, n_predictions=5):
    """Gợi ý số Power riêng"""
    import random
    from collections import Counter

    power_counter = Counter()
    recent_power = Counter()

    for draw in results:
        power_counter[draw['result'][6]] += 1
    for draw in results[-30:]:
        recent_power[draw['result'][6]] += 1

    numbers = list(range(1, 56))
    weights = [power_counter.get(n, 0) + 2 * recent_power.get(n, 0) + 1
               for n in numbers]

    return random.choices(numbers, weights=weights, k=n_predictions)
```

## Định dạng output gợi ý

Khi xuất kết quả gợi ý, sử dụng format sau:

### Mega 6/45
```
🎱 Gợi ý Mega 6/45 - Kỳ #XXXXX (ngày DD/MM/YYYY)

Bộ 1: 03 - 11 - 17 - 25 - 34 - 42
Bộ 2: 07 - 12 - 19 - 28 - 33 - 45
Bộ 3: 01 - 08 - 22 - 31 - 38 - 44
...

⚠️ Lưu ý: Đây chỉ là gợi ý dựa trên phân tích thống kê, không đảm bảo trúng thưởng.
```

### Power 6/55
```
⚡ Gợi ý Power 6/55 - Kỳ #XXXXX (ngày DD/MM/YYYY)

Bộ 1: 05 - 13 - 28 - 38 - 40 - 46 | Power: 12
Bộ 2: 02 - 11 - 19 - 33 - 47 - 52 | Power: 35
Bộ 3: 08 - 15 - 24 - 36 - 44 - 51 | Power: 07
...

⚠️ Lưu ý: Đây chỉ là gợi ý dựa trên phân tích thống kê, không đảm bảo trúng thưởng.
```

## Số hiển thị

- Luôn format số thành **2 chữ số** (zero-padded): `03`, `11`, `45`
- Sắp xếp 6 số chính **tăng dần**
- Phân tách bằng dấu ` - `
- Số Power hiển thị riêng sau dấu `|`

## Lưu ý khi dự đoán

1. **KHÔNG BAO GIỜ** tuyên bố có thể dự đoán chính xác
2. **LUÔN** kèm disclaimer
3. **Giải thích** phương pháp được sử dụng
4. **Cung cấp nhiều bộ số** (thường 3-5 bộ) để người chơi lựa chọn
5. **Tách biệt** phân tích số chính và số Power trong Power 6/55
