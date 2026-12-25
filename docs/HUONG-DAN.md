# Hướng dẫn nhanh

Repo này quy định một cách lấy dữ liệu thị trường chung cho mọi skill, theo đúng cách BinaryLab đang làm, và đóng gói sẵn hai skill: **Perp** và **Prediction**.

## Các tệp cần biết

| Tệp | Dùng để |
|---|---|
| [standard/sources.json](../standard/sources.json) | Danh mục đầu API. Muốn đổi đầu API thì chỉ sửa ở đây |
| [docs/ENDPOINTS.md](ENDPOINTS.md) | Bản dễ đọc của danh mục, tự sinh ra |
| [standard/STANDARD.md](../standard/STANDARD.md) | Luật chung: kiểm tuổi dữ liệu, đơn vị, cách báo thiếu, chỗ các sàn khác nhau |
| [core/common.py](../core/common.py) | Phần code dùng chung, được chép vào từng skill |
| [skills/](../skills) | Hai skill hoàn chỉnh |

## Cần gì thì gọi đầu nào

Mã trong bảng là mã trong `sources.json`.

**Perp**

| Cần | Binance | Hyperliquid |
|---|---|---|
| Giá mark, index, funding | `binance.perp.mark` | `hyperliquid.perp.context` |
| Lịch sử funding | `binance.perp.funding` | `hyperliquid.perp.funding` |
| Open interest | `binance.perp.oi`, một giờ trước: `binance.perp.oi_history` | `hyperliquid.perp.context` |
| Sổ lệnh | `binance.perp.book` | `hyperliquid.perp.book` |
| Nến | `binance.perp.candles` | `hyperliquid.perp.candles` |
| Sổ Spot để tính chênh giá | `binance.spot.book` | không có |

**Prediction**

| Cần | Binance | Polymarket | Kalshi |
|---|---|---|---|
| Phiên, giá mốc, trạng thái | `binance.prediction.session` | `polymarket.prediction.session` | `kalshi.prediction.sessions` |
| Sổ lệnh Up và Down | `binance.prediction.book` | `polymarket.prediction.book` | `kalshi.prediction.book` |
| Giá đang dùng để phân xử | `binance.prediction.price` | không có | không có |
| Kết quả phiên cũ | `binance.prediction.results` | `polymarket.prediction.session` | `kalshi.prediction.sessions` |

## Năm luật quan trọng nhất

1. Chỉ gọi đầu API có trong danh mục. Không khóa, không đăng nhập, không đặt lệnh.
2. Tuổi dữ liệu tính theo giờ của sàn, không theo lúc tải về.
3. Giá trị cũ, sai phiên hoặc lỗi thì để trống và ghi lý do vào `missing`. Không đoán, không lấy số của sàn khác bù vào.
4. Chỉ dùng nến đã đóng.
5. Gặp 403, 418 hoặc 429 thì dừng ít nhất 120 giây.

## Dùng thử

```bash
python3 skills/perp-market-data/scripts/perp.py snapshot --symbol BTC
```

```bash
python3 skills/prediction-market-data/scripts/prediction.py snapshot --frame 5m --budget 10
```

## Thêm một skill mới

Làm theo mục 7 của [STANDARD.md](../standard/STANDARD.md). Sau khi sửa, chạy `python3 tools/build.py` để chép phần chung và danh mục vào từng skill, rồi chạy test.

## Trước khi bán

Lệnh `python3 tools/build.py --zip --for-sale` chỉ đóng gói sàn có `paid_product` là `yes`. Ngày 25/12/2026 chưa sàn nào đạt: điều khoản Binance cấm, Kalshi theo nguồn thứ cấp cũng cấm, Hyperliquid và Polymarket chưa rõ. Cần xin phép bằng văn bản, ghi vào `sources.json` rồi đóng gói lại.
