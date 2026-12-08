---
name: vietlott-analysis
description: Phân tích thống kê dữ liệu xổ số Vietlott (tần suất, xu hướng, phân bố, cặp số, khoảng cách). Kích hoạt khi cần phân tích, thống kê, trực quan hóa, hoặc tìm quy luật từ dữ liệu kết quả xổ số.
---

# Vietlott Analysis Skill

Skill này hướng dẫn cách phân tích thống kê dữ liệu xổ số Vietlott.

## Yêu cầu tiên quyết

Đọc skill `vietlott-data` để hiểu cấu trúc dữ liệu trước khi phân tích.

## Các phương pháp phân tích

### 1. Tần suất xuất hiện (Frequency Analysis)

Đếm số lần xuất hiện của mỗi số trong toàn bộ lịch sử.

```python
from collections import Counter

def frequency_analysis(results, lottery_type='mega645'):
    counter = Counter()
    for draw in results:
        if lottery_type == 'mega645':
            numbers = draw['result']  # 6 số
        else:  # power655
            numbers = draw['result'][:6]  # 6 số chính, bỏ số Power
        counter.update(numbers)
    return counter.most_common()

# Phân tích riêng số Power cho Power 6/55
def power_frequency(results):
    counter = Counter()
    for draw in results:
        counter[draw['result'][6]] += 1
    return counter.most_common()
```

### 2. Số nóng / Số lạnh (Hot/Cold Numbers)

- **Số nóng**: Xuất hiện nhiều trong N kỳ gần nhất
- **Số lạnh**: Xuất hiện ít hoặc không xuất hiện trong N kỳ gần nhất

```python
def hot_cold_numbers(results, last_n=30, lottery_type='mega645'):
    recent = results[-last_n:]
    counter = Counter()
    for draw in recent:
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        counter.update(nums)

    max_num = 45 if lottery_type == 'mega645' else 55
    all_nums = set(range(1, max_num + 1))
    appeared = set(counter.keys())
    cold_nums = all_nums - appeared

    hot = counter.most_common(10)
    cold = sorted(cold_nums)
    return hot, cold
```

### 3. Khoảng cách xuất hiện (Gap Analysis)

Số kỳ kể từ lần xuất hiện cuối cùng của mỗi số.

```python
def gap_analysis(results, lottery_type='mega645'):
    max_num = 45 if lottery_type == 'mega645' else 55
    last_seen = {i: -1 for i in range(1, max_num + 1)}

    for idx, draw in enumerate(results):
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        for n in nums:
            last_seen[n] = idx

    total = len(results)
    gaps = {n: total - 1 - last_idx if last_idx >= 0 else total
            for n, last_idx in last_seen.items()}
    return sorted(gaps.items(), key=lambda x: -x[1])
```

### 4. Phân tích cặp số (Pair Analysis)

Tìm các cặp số thường xuất hiện cùng nhau.

```python
from itertools import combinations

def pair_analysis(results, lottery_type='mega645'):
    pair_counter = Counter()
    for draw in results:
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        for pair in combinations(sorted(nums), 2):
            pair_counter[pair] += 1
    return pair_counter.most_common(20)
```

### 5. Phân tích tổng & trung bình (Sum Analysis)

```python
import statistics

def sum_analysis(results, lottery_type='mega645'):
    sums = []
    for draw in results:
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        sums.append(sum(nums))

    return {
        'mean': statistics.mean(sums),
        'median': statistics.median(sums),
        'stdev': statistics.stdev(sums),
        'min': min(sums),
        'max': max(sums),
        'recent_10': sums[-10:]
    }
```

### 6. Phân tích chẵn/lẻ & cao/thấp

```python
def even_odd_analysis(results, lottery_type='mega645'):
    patterns = []
    for draw in results:
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        evens = sum(1 for n in nums if n % 2 == 0)
        odds = len(nums) - evens
        patterns.append((evens, odds))

    pattern_counter = Counter(patterns)
    return pattern_counter.most_common()

def high_low_analysis(results, lottery_type='mega645'):
    max_num = 45 if lottery_type == 'mega645' else 55
    mid = max_num // 2
    patterns = []
    for draw in results:
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        highs = sum(1 for n in nums if n > mid)
        lows = len(nums) - highs
        patterns.append((highs, lows))

    pattern_counter = Counter(patterns)
    return pattern_counter.most_common()
```

### 7. Phân tích theo thời gian (Trend Analysis)

```python
def trend_by_month(results, number, lottery_type='mega645'):
    """Tần suất xuất hiện của một số theo từng tháng"""
    from collections import defaultdict
    monthly = defaultdict(lambda: {'total': 0, 'appeared': 0})

    for draw in results:
        month = draw['date'][:7]  # YYYY-MM
        monthly[month]['total'] += 1
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        if number in nums:
            monthly[month]['appeared'] += 1

    return dict(monthly)
```

### 8. Phân tích theo ngày trong tuần

```python
from datetime import datetime

def day_of_week_analysis(results, lottery_type='mega645'):
    """Phân tích tần suất các số theo ngày trong tuần"""
    from collections import defaultdict
    day_counter = defaultdict(Counter)

    for draw in results:
        dt = datetime.strptime(draw['date'], '%Y-%m-%d')
        day_name = dt.strftime('%A')
        nums = draw['result'] if lottery_type == 'mega645' else draw['result'][:6]
        day_counter[day_name].update(nums)

    return dict(day_counter)
```

## Trực quan hóa

Khi tạo biểu đồ, ưu tiên sử dụng:
- **Matplotlib / Seaborn** cho Python
- **Chart.js / D3.js** cho web
- **Heatmap** cho tần suất theo thời gian
- **Bar chart** cho tần suất xuất hiện
- **Line chart** cho xu hướng theo thời gian

## Lưu ý quan trọng

1. **Xổ số là ngẫu nhiên** - Các phân tích thống kê KHÔNG đảm bảo dự đoán chính xác
2. **Phân tách số chính và số Power** - Với Power 6/55, luôn phân tích riêng 6 số chính và số Power
3. **Cỡ mẫu** - Khi phân tích gần đây (recent), nên dùng ít nhất 30 kỳ để có ý nghĩa thống kê
4. **Hiệu suất** - Dữ liệu ~1,300+ kỳ, đủ nhỏ để xử lý in-memory
