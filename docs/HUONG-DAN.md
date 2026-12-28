<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="img/hero-dark.svg">
    <img src="img/hero-light.svg" width="900" alt="Biểu đồ nến BTC có đường trung bình, khối lượng và RSI, bên cạnh là câu trả lời của agent: vào lệnh ở giá 62 xu trở xuống. Giá trong ảnh là giá ví dụ.">
  </picture>
</p>

# Crypto Trading Skills: hướng dẫn tiếng Việt

16 skill cho Codex, Gemini, Claude và các agent có thể đọc Markdown, dùng cho thị trường Up/Down và perp. Bạn hỏi một lệnh có đáng giá không, Claude trả lời kèm mức giá cao nhất nên mua, rồi ghi sổ để sau này biết nhận định đó đúng hay sai.

Chỉ mô phỏng. Từ thư mục dự án, yêu cầu agent đọc [AGENTS.md](../AGENTS.md) và chọn một trong ba cách dùng.

| Đối tượng | Ví dụ |
|---|---|
| Người mới | “Dạy tôi bằng một phiên mẫu, sau đó thử tăng phí thêm 1 cent.” |
| Phân tích | “Kiểm tra dữ liệu, chi phí sau độ trễ và điều kiện hủy cho phiên tôi chọn.” |
| Nghiên cứu | “So A và B trên cùng phiên, sau đó tăng độ trễ 3 giây và nhân đôi phí.” |

Chạy ngay không cần tài khoản hoặc mạng

```bash
python3 skills/decision-lab/scripts/lab.py demo
python3 skills/decision-lab/scripts/lab.py audit skills/decision-lab/assets/demo.csv
python3 skills/decision-lab/scripts/lab.py audit skills/decision-lab/assets/demo.csv --session S1 --extra-delay 3 --fee-multiple 2
```

Ví dụ đầu có điểm hòa vốn 62,76% và bỏ qua vì chưa có xác suất kiểm chứng. Ví dụ thứ hai phát lại các lệnh giả định. A đoán đúng 2/3 nhưng lỗ 0,2356 USD vì phiên S2 đã trễ. Bỏ qua khác với lỗ. Chỉ S1 khớp cho cả hai model, chưa đủ để xếp hạng.

Dùng đúng [CSV mẫu](../skills/decision-lab/assets/demo.csv), thời gian Unix giây, giá USD mỗi phần, phí USD cả lệnh. Cột p_up là xác suất Up trước khi biết kết quả. Để trống outcome nếu chưa quyết toán. Không dùng tệp chứa kết quả làm đầu vào dự báo. Xem [phương pháp](METHODS.md).

## Cài đặt

Cần Python 3.9 trở lên, không phải cài thêm thư viện.

```bash
git clone https://github.com/jackyphan201/crypto-trading-skills.git
```

```bash
mkdir -p ~/.claude/skills && cp -R crypto-trading-skills/skills/* ~/.claude/skills/
```

Mở phiên Claude Code mới rồi gõ, ví dụ: "Chạy trading desk cho phiên BTC 5 phút này, lệnh mô phỏng, 10 đô".

## Mười sáu skill

| Skill | Bạn có thể nói | Kết quả |
|---|---|---|
| `market-regime` | "Thị trường đang có xu hướng hay đi ngang?" | Trạng thái và độ biến động tại thời điểm chốt |
| `risk-manager` | "Ngân sách mô phỏng còn chịu được bao nhiêu rủi ro?" | Giới hạn lỗ trong ngày và tổng rủi ro đang mở |
| `execution-analysis` | "Sau độ trễ còn đủ thanh khoản không?" | Giá khớp mô phỏng, phí và nguyên nhân bị loại |
| `trade-review` | "Sai dự báo hay giá khớp thay đổi?" | Điểm Brier, tỷ lệ khớp và lãi lỗ sau phí |
| `trading-desk` | "Chạy từ đầu tới cuối" | Gọi các skill cần thiết theo đúng thứ tự, canh theo giờ của phiên |
| `market-brief` | "Hôm nay BTC có tin gì?" | Tiêu đề từ sáu nguồn tin, xếp theo mức liên quan, có nguồn và giờ đăng |
| `perp-market-data` | "Mua market 50 nghìn đô thì trượt giá bao nhiêu?" | Trượt giá, funding, open interest, sổ lệnh, nến |
| `prediction-market-data` | "Phiên này đang có giá thế nào?" | Giá mốc, sổ lệnh hai phía, phí, tỉ lệ thắng để hòa vốn, kết quả phiên cũ |
| `session-signals` | "Các chỉ báo đang nói gì?" | RSI, MACD, ADX và các chỉ báo khác, mỗi nhóm chỉ tính một phiếu |
| `forecast` | "Up hay Down?" | Hướng đi hoặc Skip, lý do ủng hộ, lý do ngược lại, điều kiện hủy |
| `trade-advisor` | "Giá 62 xu có đáng mua không?" | ENTER, WAIT hoặc SKIP, giá mua tối đa, số lượng, mức lỗ tối đa |
| `trade-watch` | "Khi nào vào được thì báo tôi" | Chỉ lên tiếng khi chạm giá, chạm dừng lỗ, chạm mục tiêu hoặc bị hủy |
| `trade-journal` | "Nhận định của tôi có đúng không?" | Tỉ lệ đúng so với mức hòa vốn, lãi lỗ sau phí, khả năng chỉ là may mắn |
| `strategy-check` | "Mua khi RSI dưới 30 có ăn không?" | Thử trên dữ liệu cũ, so với vào lệnh ngẫu nhiên |
| `connect-exchange` | "Cho tôi xem vị thế" | Vị thế và lịch sử khớp lệnh của bạn, chỉ đọc |

## Nối tài khoản sàn (không bắt buộc)

Xem giá thì không cần key. Chỉ cần nối khi muốn Claude đọc vị thế của bạn.

**Binance**

1. Chạy lệnh dưới đây để tạo tệp trống chỉ mình bạn mở được. Lệnh in ra đường dẫn của tệp.

   ```bash
   python3 ~/.claude/skills/connect-exchange/scripts/account.py setup
   ```

2. Trên Binance vào **Account → API Management → Create API**, chọn loại key do hệ thống tạo.
3. Chỉ để tick **Enable Reading**, tắt mọi quyền khác. Giới hạn theo địa chỉ IP thì càng tốt.
4. Mở tệp ở bước 1, dán key và secret vào sau dấu bằng rồi lưu.
5. Kiểm tra lại:

   ```bash
   python3 ~/.claude/skills/connect-exchange/scripts/account.py check
   ```

   Thấy `"read_only": true` là xong. Key có quyền giao dịch, chuyển hoặc rút tiền sẽ bị từ chối.

Đừng dán key vào khung chat. Nếu lỡ dán, hãy xóa key đó trên sàn và tạo key mới.

Binance xếp tài khoản Prediction vào nhóm quyền giao dịch, nên key chỉ đọc có thể không xem được vị thế Prediction. Phần này chưa được thử với key thật. Nếu sàn từ chối, hãy ghi các lệnh đó vào `trade-journal`.

**Hyperliquid, Polymarket:** chỉ cần địa chỉ ví công khai, thêm `--venue hyperliquid --address 0x…`. **Kalshi** chưa hỗ trợ.

## Những giới hạn cần biết

- Cách dự báo này chưa chứng minh được là có lãi. Mọi dự báo đều ghi `"tested": false` và chỉ nên dùng cho lệnh mô phỏng.
- Với giá quanh 62 xu, cần khoảng 4.600 lệnh mới phân biệt được lợi thế 2 xu với may mắn. Trước đó nhật ký sẽ báo "Not enough data".
- `trade-watch` chỉ chạy khi phiên Claude và máy tính còn mở. Lệnh dừng lỗ thật phải đặt trên sàn.
- Nhật ký phát hiện được dòng bị sửa hoặc bị rút ra ở giữa, nhưng không phát hiện được khi phần cuối bị cắt bỏ.

## Muốn sửa thì sửa ở đâu

| Muốn đổi | Sửa ở |
|---|---|
| Đầu API, nguồn tin, điều khoản dữ liệu | [standard/sources.json](../standard/sources.json) |
| Phần tính toán dùng chung | [core/](../core) |
| Cách Claude làm việc | `SKILL.md` trong từng thư mục của [skills/](../skills) |
| Luật chung và chỗ các sàn khác nhau | [standard/STANDARD.md](../standard/STANDARD.md) |

Bảng đầu API dễ đọc nằm ở [ENDPOINTS.md](ENDPOINTS.md), tệp này tự sinh nên đừng sửa tay. Sửa xong thì chạy lần lượt:

```bash
python3 tools/build.py
```

```bash
python3 -m unittest discover tests
```

```bash
python3 tests/live.py
```

## Đóng gói

`python3 tools/build.py --zip --offline` tạo riêng gói học và so sánh CSV tại `dist/offline/decision-lab.zip`. Bản thương mại dừng với mã 1 và không xuất ZIP khi thiếu quyền. Không có lệnh đăng bán tự động.

`python3 tools/build.py --zip` tạo ZIP cho từng skill và một gói đủ 16 skill trong `dist/personal`, để dùng riêng.

`python3 tools/build.py --zip --for-sale` chỉ giữ nguồn có `paid_product` là `yes`. Ngày 25/12/2026 chưa sàn nào đạt: Binance và Kalshi không cho phép, Hyperliquid và Polymarket chưa rõ. Vì vậy ba skill lấy dữ liệu sàn và gói đầy đủ chưa đóng gói để bán được. Cần xin phép bằng văn bản, ghi vào `sources.json` rồi chạy lại.

## Giấy phép

Code dùng giấy phép [MIT](../LICENSE): ai có bản sao đều được dùng, sửa, chia sẻ và bán lại, miễn là giữ dòng bản quyền. Giấy phép này không bao gồm dữ liệu thị trường và tin tức, các phần đó theo điều khoản của từng nguồn.

## Kiểm tra EV và thanh khoản ở hai thời điểm

Từ gốc dự án chạy `python3 skills/decision-lab/scripts/edge.py scenario.json`. Đọc [đặc tả tệp](../skills/decision-lab/SKILL.md#calibrated-expected-value-and-execution-replay) trước khi nhập. Tệp phải dùng cùng thị trường, kỳ hạn và phiên bản mô hình. Không đưa kết quả của phiên đang xét vào lịch sử.

1. Chia xác suất của phía được chọn thành các khoảng rộng 0,10. Cộng 10 quan sát giả định tại trung điểm khoảng để hạn chế ảnh hưởng của mẫu nhỏ. Yêu cầu tối thiểu 30 kết quả đã biết trước lúc dự báo, trong đó ít nhất ba kết quả thuộc khoảng hiện tại.
2. Với hợp đồng trả 1 khi thắng và 0 khi thua, EV ròng = xác suất đã hiệu chỉnh × số phần − tổng chi. Tổng chi gồm giá khớp bình quân theo độ sâu, trượt giá bổ sung và phí. Không cộng trùng chênh lệch mua bán.
3. So sánh giá với hạn mức đã xác lập lúc quyết định. Kiểm tra lại sổ lệnh sau độ trễ. Chỉ dùng dữ liệu sẵn có ở mỗi mốc. Khi không có ảnh chụp sau độ trễ thì WAIT. Phí trên giá mua trong bài mô phỏng độc lập khác với mô hình phí theo từng sàn của trade-advisor.
4. Đọc riêng tỷ lệ dự báo đúng, tỷ lệ khớp, Brier và lãi sau phí. Giao dịch đã xảy ra của người khác không chứng minh bạn có thể khớp. Nếu chỉ có một lượt khớp thì không suy rộng tỷ suất sinh lời.

Với trade-advisor, thêm `--calibration prior.json` theo [hướng dẫn](../skills/trade-advisor/SKILL.md#evidence-and-costs). Khi thiếu tệp, mọi xác suất vẫn là giả thuyết chưa hiệu chỉnh. trade-watch áp dụng lại giới hạn EV, độ sâu và chênh lệch giá mỗi lần có dữ liệu mới.
