# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Phạm Quốc Huy
- MSSV: 2A202603897
- Link repo và commit code đã chạy: https://github.com/pqhuy454/K5-L3B-Track3-Day18-PhamQuocHuy-2A202603897-MemorySystems4Agent — commit: [điền hash sau khi commit]
- Python, hệ điều hành, lệnh cài đặt và chạy: Python 3.11.9, Windows 11, PowerShell, venv `.venv`.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q
python lab/tools/test_lab.py lab/tests/student -q
python lab/src/benchmark.py
python lab/tools/test_lab.py -q
```

Kết quả thật của lần nộp: `check_frozen.py` báo `39/39 protected files match`; autograder `27 passed` (`lab/results/pytest-core.txt`); thư mục test cá nhân `10 passed` (4 test cốt lõi + 6 test bonus B1/B2, `lab/results/pytest-student.txt`), riêng sáu test bonus `6 passed` (`lab/results/pytest-bonus.txt`); chạy toàn bộ `57 passed` (`lab/results/pytest-all.txt`). Benchmark offline lưu ở `lab/results/benchmark.txt`; benchmark live (bonus B3) ở `lab/results/benchmark-live.txt`.

## Thiết kế CP1–CP3

**Ba lớp memory.** (1) *Short-term*: các message gần nhất của một thread, giữ trong `CompactMemoryManager`. (2) *Persistent*: file `User.md` của từng user, sống qua instance và thread mới. (3) *Compact*: summary của phần lịch sử cũ khi thread vượt ngưỡng token. Baseline chỉ có lớp (1) trên RAM, mỗi `thread_id` một session. Advanced có đủ ba lớp.

**Estimator** (`estimate_tokens`, `lab/src/memory_store.py`): `ceil(len(text.strip()) / 4)`, chuỗi rỗng trả 0. Cả hai agent và benchmark dùng chung hàm này nên mọi con số cùng một thước đo.

**Hồ sơ `User.md`** (`UserProfileStore`): mỗi user một file `<root>/<id>/User.md`, ghi bằng bytes UTF-8 để Windows không đổi `\n` thành `\r\n` (nhờ đó `file_size` khớp số byte thật). `edit_text` chỉ thay lần xuất hiện đầu và trả `bool`. ID an toàn (`[A-Za-z0-9_.-]`) dùng nguyên văn; ID lạ (ví dụ `../../outside`, `C:/x`) bị thay ký tự và gắn thêm 8 ký tự hash SHA-1 nên không thoát khỏi thư mục gốc và không đụng user khác.

**Định dạng hồ sơ** có cấu trúc, mỗi field một dòng `- field: value` theo `PROFILE_FIELDS` (`name`, `location`, `profession`, `response_style`, `interests`, `favorite_drink`, `favorite_food`, `pet`). Các hàm `parse_profile` và `apply_profile_updates` đọc/ghi dòng này mà vẫn giữ nguyên các dòng không liên quan. Field `response_style` và `interests` cộng dồn qua nhiều lượt (gộp tập giá trị); các field còn lại giá trị mới thay giá trị cũ.

**Trích fact** (`extract_profile_updates`): heuristic regex trên từng câu khẳng định.
- Bỏ câu hỏi (có `?`), câu mở đầu bằng "nhắc lại/nhớ lại" và câu dạng "… là gì".
- *Correction*: nơi ở và nghề chỉ lấy khi đứng sau từ chỉ cư trú/vai trò ("ở", "sống", "chuyển sang", "làm"), bỏ giá trị đứng sau từ phủ định ("không còn ở Đà Nẵng") rồi lấy giá trị xuất hiện cuối cùng, nên "chuyển sang sống ở Huế" thay "Đà Nẵng".
- *Nhiễu*: mệnh đề chứa "họp", "công tác", "đùa", "chỉ là"… bị bỏ qua, nên "Hà Nội chỉ là nơi đi họp" và "Product manager chỉ là câu đùa" không ghi đè nơi ở/nghề thật.

**Compact** (`CompactMemoryManager`, `summarize_messages`): chỉ nén khi còn nhiều hơn `keep_messages` message và tổng (summary + message) vượt `threshold_tokens`; giữ đúng `keep_messages` message cuối và tăng counter của thread đó. Summary gồm các dòng `Fact: <câu gốc chứa fact>` (tối đa 8, fact mới thay fact cũ cùng field) và `Note: <gist ≤80 ký tự>` (6 dòng gần nhất), kế thừa summary của lần nén trước nên fact đầu thread (ví dụ tên) còn lại sau nhiều lần nén.

**Một lượt Advanced** (`AdvancedAgent._reply_offline`): trích fact → ghi/cập nhật `User.md` → append message user → đo prompt (`User.md` + summary + recent, message hiện tại nằm trong recent nên chỉ tính một lần) → sinh response → append assistant → cộng token. Response do `answer_from_profile` sinh từ hồ sơ đọc lại từ file (không phải dict trên RAM) và chỉ nêu giá trị hiện tại nên không lộ fact đã hết hiệu lực. Baseline dùng cùng hàm trả lời nhưng chỉ dựng fact từ các message user của chính thread hiện tại.

**Tách user/thread.** Hồ sơ tách theo `user_id`. Counter và compact memory dùng `thread_id` làm khóa, vì interface `token_usage(thread_id)` chỉ nhận thread; benchmark và test luôn dùng thread ID khác nhau.

## Hai bảng benchmark CP4

Nguồn: `lab/results/benchmark.txt` (chạy từ code đã nộp, state tạm mới cho từng suite).

**Standard** — 10 conversation, 101 lượt, 14 câu recall:

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2537 | 10870 | 0.00 | 0.75 | 0 | 0 |
| Advanced | 2634 | 18941 | 1.00 | 5.00 | 334 | 0 |

**Long-Context Stress** — 1 conversation, 16 lượt, 3 câu recall:

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2639 | 21324 | 0.00 | 0.75 | 0 | 0 |
| Advanced | 2653 | 9160 | 1.00 | 5.00 | 230 | 15 |

**Công thức và phạm vi đo.**
- *Recall*: chuẩn hoá NFC rồi `casefold()` cả câu trả lời lẫn từng chuỗi kỳ vọng; đủ mọi chuỗi = 1, có một phần = 0.5, không có hoặc expected rỗng = 0; cột báo cáo là trung bình trên các câu recall.
- *Quality* (0–5, heuristic offline): `3.5 × coverage + 0.75 × [không nói "chưa có thông tin/không biết/chưa rõ"] + 0.75 × [≤ 300 ký tự]`, trong đó `coverage` là tỉ lệ chuỗi kỳ vọng có mặt; câu trả lời rỗng được 0. Baseline nhận 0.75 vì chỉ ăn điểm "gọn". Đây không phải đánh giá ngữ nghĩa của model thật.
- *Agent tokens only*: cộng `token_usage` (user + assistant, mỗi lượt một lần, gồm cả lượt recall) trên mọi training thread và recall thread. *Prompt tokens processed*: cộng `prompt_token_usage` (context thực dùng ở từng lượt) trên cùng các thread. *Compactions*: cộng `compaction_count` trên cùng các thread. *Memory growth*: tổng size `User.md` của mọi user trong suite sau trừ trước.
- *Giao thức*: sau mỗi conversation, mỗi câu recall chạy trong một thread mới; `expected_contains` chỉ đi vào hàm chấm; mỗi suite dùng `TemporaryDirectory` riêng nên hồ sơ không rò sang suite hoặc lần chạy khác.
- *Lặp lại*: sau khi sửa lỗi ở mục dưới, benchmark chạy hai lần liên tiếp (một lần chẩn đoán, một lần lưu log) cho số liệu giống hệt nhau. Trước khi sửa, hai lần chạy cũng giống hệt nhau (Advanced khi đó: recall 0.93, quality 4.83).

## Phân tích và test CP5

**Recall qua instance mới.** Advanced ghi fact vào `User.md` ngay khi nghe, và trả lời bằng cách đọc lại file. Vì vậy instance mới tạo từ cùng `state_dir`, hỏi ở thread mới, vẫn trả lời đúng (`test_advanced_recalls_after_instance_restart` và test cá nhân `test_cross_session_recall`). Baseline chỉ có RAM theo thread nên recall 0.00 ở mọi câu recall vì mỗi câu chạy ở thread mới.

**Advanced tốn token hơn ở hội thoại ngắn.** Ở suite Standard, prompt của Advanced là 18941 so với 10870 của Baseline (+74%). Lý do: mỗi thread chỉ khoảng 10 lượt nên chưa chạm ngưỡng nén (0 compaction), trong khi mỗi lượt Advanced phải gửi thêm toàn bộ `User.md`. Chênh khoảng 8000 token tương ứng cỡ 70 token hồ sơ nhân khoảng 115 lượt. Ngoài ra response của Advanced dài hơn nên "agent tokens only" cũng nhỉnh hơn (2634 so với 2537), nhưng đổi lại recall tăng từ 0.00 lên 1.00.

**Compact đổi prompt load ở thread dài.** Ở suite Stress, Baseline phải xử lý lại toàn bộ lịch sử mỗi lượt nên prompt là 21324, tăng gần như bình phương theo số lượt. Advanced nén 15 lần nên prompt chỉ 9160 (giảm khoảng 57%), vì mỗi lượt chỉ gửi hồ sơ + summary + vài message gần nhất. Test `test_compact_reduces_prompt_load_on_long_thread` kiểm cùng hiện tượng trên thread tổng hợp 30 lượt. Điểm cần nói rõ: giảm prompt không tự chứng minh summary giữ đủ nội dung; ở đây fact ổn định được giữ vì chúng cũng nằm trong `User.md`.

**Memory growth.** `User.md` tăng 334 byte (Standard) và 230 byte (Stress); Baseline luôn 0 vì không lưu gì. Chi phí này nhỏ nhưng nó là chi phí thật và tăng theo số field/fact, và hồ sơ phải được gửi trong mọi prompt.

**Rủi ro và giới hạn của heuristic.**
- Việc trích fact dựa trên regex và từ điển cố định: danh sách địa danh (`KNOWN_LOCATIONS`), danh sách từ chỉ nghề (`engineer`, `manager`…), danh sách sở thích (`Python`, `AI`, `MLOps`, `RAG`). Người dùng diễn đạt khác hoặc dùng địa danh/nghề ngoài danh sách sẽ không được ghi nhận (rủi ro bỏ sót).
- Fact sai có thể được ghi vào hồ sơ và được lặp lại ở mọi lượt sau; hồ sơ chỉ sửa khi có correction mới.
- Summary là heuristic: dòng `Fact` có thể giữ lại câu cũ chứa giá trị đã hết hiệu lực nếu câu đó có nhiều field (chỉ loại câu cũ khi mọi field của nó bị thay), và dòng `Note` chỉ giữ 6 gist gần nhất nên mất chi tiết ngữ cảnh.
- Recall chấm bằng so khớp chuỗi con sau `casefold()`. Chuỗi ngắn như `AI` có thể khớp nhầm vào từ khác (ví dụ "tại"), và một câu trả lời liệt kê cả giá trị cũ lẫn mới vẫn có thể đạt điểm recall; vì vậy test correction kiểm cả giá trị không được xuất hiện. Trong benchmark này Baseline vẫn có recall 0.00 nên không thấy khớp nhầm, nhưng đó là điều kiện may mắn của dữ liệu.
- Toàn bộ là mô phỏng offline xác định để kiểm chứng kiến trúc memory, không phải đo chất lượng một LLM thật hay chi phí hoá đơn.

**Bốn test cá nhân** (`lab/tests/student/test_agents.py`, log `lab/results/pytest-student.txt`: `10 passed`, gồm 4 test này và 6 test bonus trong `test_bonus.py`):
- `test_user_markdown_read_write_edit`: đọc user chưa có file, ghi/đọc lại, `file_size` khớp byte UTF-8, `edit_text` chỉ thay lần đầu, chuỗi không có trả `False` và không đổi file, hai user không chung file, ID `../../outside` không ghi ra ngoài thư mục profiles.
- `test_compact_trigger`: sau nhiều lần nén vẫn còn đúng 2 message cuối đúng nội dung/thứ tự, summary không rỗng và vẫn chứa tên từ message đầu, thread ngắn không nén (counter 0, summary rỗng).
- `test_cross_session_recall`: Baseline nhớ trong cùng thread nhưng quên ở thread mới và không tạo `User.md`; Advanced instance mới ở thread mới nhớ tên và nơi ở; correction `Nha Trang` → `Huế` thắng và câu hỏi chứa địa danh cũ không ghi đè; user khác không thấy fact.
- `test_compact_reduces_prompt_load_on_long_thread`: sau 30 lượt dài Advanced có `compactions > 0`, Baseline bằng 0, và prompt của Advanced nhỏ hơn Baseline.

Ca ngoài dataset nằm ngay trong các test này (tên "Lan Anh", "Ngọc An", địa danh Nha Trang/Huế, user tên `someone_else` và ID chứa ký tự đường dẫn); log core ở `lab/results/pytest-core.txt` (`27 passed`).

**Một lỗi đã tìm được.** Lần chạy benchmark đầu cho Advanced recall 0.93 và quality 4.83 thay vì 1.00. Tôi viết đoạn chẩn đoán in ra câu hỏi bị thiếu, câu trả lời và hồ sơ cuối, thì thấy `favorite_drink: yêu thích` (đúng ra là `cà phê sữa đá`). Nguyên nhân: regex bắt động từ "uống" cũng khớp danh từ "đồ uống", nên hai câu của dataset ("…hỏi lại về đồ uống và món ăn yêu thích" và "…nơi ở hiện tại, đồ uống yêu thích và style…") ghi đè field bằng "và món ăn yêu thích" rồi "yêu thích". Cách sửa: chỉ nhận "uống" khi không đứng sau "đồ" và không theo sau là "và/yêu". Kiểm lại: 27 test autograder vẫn pass và benchmark Standard cho recall 1.00, quality 5.00 (log `lab/results/benchmark.txt`).

## Bonus và tự đánh giá

Đã làm B1, B2 (offline) và B3 (live mode). Test B1/B2: `lab/tests/student/test_bonus.py`, log `lab/results/pytest-bonus.txt` (`6 passed`). Log B3: `lab/results/benchmark-live.txt`. Tách khỏi phần bắt buộc: bonus tự chấm **9/10** (B1 3/3, B2 3/3, B3 3/4).

**B1 — Confidence threshold.** `sentence_confidence` chấm độ tin cậy của fact theo từng câu: có từ ngập ngừng ("hình như", "có lẽ", "chắc là"…) = 0.5, câu khẳng định thường = 0.9, câu có "đính chính" = 0.95. `extract_scored_updates` trả `field -> (value, confidence)` (hàm `extract_profile_updates` cũ không đổi). `AdvancedAgent` chỉ ghi fact có confidence ≥ `config.confidence_threshold` (mặc định 0.7). Đối chứng trước/sau trong test:
- Ngưỡng 0.7: "Hình như mình đang sống ở Huế." không vào `User.md` và recall ở thread mới không có Huế; ngưỡng 0.4: fact được ghi và recall có Huế.
- Hồ sơ đã có Huế, câu "Có lẽ mình đang sống ở Đà Nẵng.": ngưỡng 0.7 giữ Huế; ngưỡng 0.0 (không lọc) bị ghi đè sang Đà Nẵng.

Lợi ích: câu suy đoán không ghi đè fact đã biết. Rủi ro: câu ngập ngừng nhưng đúng sẽ bị bỏ lọt khi ngưỡng cao; điểm tin cậy dựa trên danh sách từ khoá nên cách diễn đạt khác không bị phát hiện.

**B2 — Memory decay có kiểm soát.** Mỗi field có `last_seen` và số lần nhắc (`mentions`), lưu ở `Meta.json` cạnh `User.md` (chỉ ghi khi bật decay; file này không tính vào cột Memory growth của benchmark). Trọng số `w = 0.5 ** (tuổi_ngày / (half_life × mentions))`: nhắc càng nhiều lần thì quên càng chậm. Field có `w` dưới 0.25 bị ẩn khỏi prompt và response, nhưng không bị xoá khỏi `User.md` (quên mềm): nhắc lại fact thì nhớ lại. `name` được ghim, không decay. Bật bằng tham số `decay_half_life_days` của `AdvancedAgent` (mặc định `None` = tắt, vì `config.py` bị khoá nên không thêm được field vào `LabConfig`); test dùng đồng hồ giả `now_fn` nên kết quả xác định. Kết quả trong test (half-life 30 ngày): sau 100 ngày, nghề nhắc 1 lần (w ≈ 0.10) bị quên và response ghi "chưa có thông tin"; nơi ở nhắc 4 lần (w ≈ 0.56) và tên (ghim) vẫn nhớ; khi không bật decay, nghề vẫn được nhớ (đối chứng); khi bật decay, prompt của lượt hỏi nhỏ hơn vì hồ sơ bị ẩn. Tác động lên recall: decay làm giảm prompt nhưng chính nó làm tụt recall với fact ít nhắc. Rủi ro lớn nhất là quên một fact vẫn còn đúng (ví dụ nghề của người ít nhắc tới), nên chỉ nên bật khi chấp nhận đánh đổi này.

**B3 — Live mode.**

*Cấu hình.* `.env` ở thư mục gốc (đã bị `.gitignore` bỏ qua, không commit): `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-haiku-5-5`, `LAB_FORCE_OFFLINE=0`, key đặt trong `.env`, và `ANTHROPIC_BASE_URL=https://api.fableaiapi.com`. Đây **không phải endpoint chính thức của Anthropic mà là một relay bên thứ ba**: key và toàn bộ nội dung hội thoại đi qua máy chủ đó (dữ liệu của bài lab là dữ liệu giả, không có thông tin cá nhân thật). Dependency live cài trong môi trường riêng `.venv-live` (`lab/config/requirements-live.txt`), tách khỏi `.venv` của phần bắt buộc; core vẫn chạy offline, không cần key.

*Code.* Live chỉ bật khi `not force_offline` và `config.live_mode`; test và benchmark mặc định luôn truyền `force_offline=True` nên không gọi mạng. `_maybe_build_langchain_agent` trả về chat model của `build_chat_model(self.config.model)` (dùng provider config, tức `ProviderConfig` + `base_url`). Baseline gọi model với lịch sử của đúng thread. Advanced gọi model với system prompt gồm `User.md` (đã qua B1/B2), summary và các message gần nhất; việc trích fact vẫn là heuristic, model chỉ sinh câu trả lời. `live_invoke` retry 3 lần với backoff và không ghi log nội dung request. Prompt tokens ở live lấy `input_tokens` do provider báo (nếu thiếu thì dùng estimator); "agent tokens only" vẫn dùng estimator chung. Chưa làm: tool đọc/ghi `User.md`, `create_agent`/`InMemorySaver` (tôi chọn gọi `model.invoke` trực tiếp để ít phụ thuộc API chưa kiểm chứng).

*Cách tái hiện.* Trong `.venv-live`: `python lab/src/benchmark.py --live --suite stress 2>&1 | Tee-Object lab/results/benchmark-live.txt` (mặc định `--live` chỉ chạy suite stress). Log đã kiểm không chứa key (`Select-String -Pattern 'sk-|api[_-]?key'` không in kết quả nào); chương trình chỉ in provider, model và host của `base_url`.

*So sánh offline và live* (suite Stress, 1 conversation, 16 lượt, 3 câu recall; offline từ `lab/results/benchmark.txt`, live từ `lab/results/benchmark-live.txt`):

| Chế độ | Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---|---:|---:|---:|---:|---:|---:|
| Offline | Baseline | 2639 | 21324 | 0.00 | 0.75 | 0 | 0 |
| Offline | Advanced | 2653 | 9160 | 1.00 | 5.00 | 230 | 15 |
| Live | Baseline | 3753 | 91880 | 0.00 | 1.25 | 0 | 0 |
| Live | Advanced | 4989 | 29766 | 1.00 | 5.00 | 230 | 28 |

*Nhận xét.* Xu hướng chính giống nhau: Baseline recall 0.00 (mỗi câu recall ở thread mới) còn Advanced 1.00; prompt của Advanced thấp hơn Baseline ở luồng dài (offline giảm khoảng 57%, live khoảng 68%). Memory growth giống hệt (230 byte) vì việc trích fact là cùng một heuristic. Điểm khác: prompt live lớn hơn offline khoảng 4 lần ở Baseline vì live dùng `input_tokens` thật của provider, gồm phần chi phí cố định không nhìn thấy (lệnh thử một câu ngắn báo 159 input token cho khoảng 12 token nội dung, tức relay/model thêm khoảng 140 token mỗi lần gọi) và system prompt; response live cũng dài hơn nên agent tokens cao hơn (3753 và 4989 so với 2639 và 2653), và nhiều compaction hơn (28 so với 15) vì ngữ cảnh vượt ngưỡng thường xuyên hơn. Vì vậy chỉ nên so xu hướng, không so tuyệt đối số prompt offline với live. Quality live của Baseline (1.25) cao hơn offline (0.75) nhiều khả năng do heuristic chỉ nhận ba cụm "chưa có thông tin/không biết/chưa rõ" nên câu từ chối của model viết khác bị tính là "tự tin"; không phải Baseline tốt lên (chưa đọc từng câu trả lời để xác nhận).

*Chi phí và rủi ro.* Tổng prompt của hai agent trong lần chạy live là khoảng 121 nghìn token (91880 + 29766), cộng phần output; số tiền thật chỉ xem được ở trang quản lý của relay, không có trong log. Rủi ro: (1) relay bên thứ ba thấy key và nội dung hội thoại, nên cần đặt hạn mức thấp và chỉ dùng dữ liệu giả; (2) tôi không xác minh được model phía sau relay đúng là `claude-haiku-5-5` (lệnh thử yêu cầu "trả lời đúng một từ" nhưng model trả lời cả một câu); (3) kết quả live không xác định, và tôi mới chạy một lần, một suite; (4) recall chấm bằng so khớp chuỗi trên câu trả lời tự do, nên có thể sai lệch; (5) phụ thuộc mạng và rate limit.

Tự đánh giá tạm cho phần bắt buộc, dựa trên test và log đã chạy (TA sẽ đọc code và vấn đáp để chấm chính thức):

| Mã | Tự chấm | Ghi chú |
|---|---:|---|
| C1 estimator | 5/5 | |
| C2 CRUD hồ sơ, đường dẫn user | 10/10 | |
| C3 compact | 14/15 | summary là heuristic, có thể giữ câu cũ nhiều field |
| C4 Baseline | 10/10 | |
| C5 persistent recall | 15/15 | |
| C6 correction, nhiễu, tách user | 8/10 | regex phụ thuộc từ điển, dễ bỏ sót cách nói khác |
| C7 định nghĩa chỉ số | 10/10 | |
| C8 giao thức benchmark | 10/10 | |
| C9 test cá nhân | 5/5 | |
| C10 báo cáo và bằng chứng | 9/10 | còn thiếu hash commit |
| **Tổng** | **96/100** | |

Phần còn thiếu: B3 chưa có tool đọc/ghi `User.md` cho model và mới chạy live một lần trên suite Stress; trích fact chưa tổng quát hoá cho cách diễn đạt/địa danh/nghề ngoài danh sách; decay và confidence chỉ chạy offline với danh sách từ khoá, chưa được kiểm trên dữ liệu thật.

## AI, tài liệu tham khảo và khó khăn

**Công cụ AI.** Tôi sử dụng Claude Code (Claude Sonnet 5.5) để trao đổi hướng tiếp cận, tham khảo gợi ý code và hỗ trợ chẩn đoán lỗi khi hoàn thiện các module trong `lab/src/` (`memory_store.py`, `agent_baseline.py`, `agent_advanced.py`, `benchmark.py`), bộ test cá nhân (`test_agents.py`, `test_bonus.py`) cũng như cấu trúc trình bày báo cáo. Các quyết định thiết kế (cấu trúc hồ sơ theo field, cơ chế compact, heuristic trích fact/confidence/decay) đều do tôi lựa chọn, kiểm tra lại logic và điều chỉnh qua từng checkpoint. Tôi trực tiếp chạy toàn bộ lệnh test và benchmark trên máy mình, đọc output để gỡ lỗi và tổng hợp số liệu từ log thật vào báo cáo.

**Nguồn tham khảo.** Tài liệu đề trong repo (`README.md`, `docs/contracts.md`, `docs/student_guide.md`, `docs/CHECKPOINTS.md`, `docs/RUBRIC.md`, `docs/SUBMISSION.md`) và test cố định trong `lab/tests/autograder/`.

**Cách tự kiểm chứng.** Chạy từng nhóm test theo checkpoint (`-m cp1` … `-m cp4`), rồi chạy toàn bộ autograder, test cá nhân và `check_frozen.py`; chạy benchmark nhiều lần và so sánh số liệu; dùng đoạn chẩn đoán in từng câu recall chưa đủ điểm để tìm lỗi regex đồ uống.

**Khó khăn và quyết định.** Khó nhất là viết heuristic trích fact vừa đủ chặt để không lưu câu hỏi/nhiễu nhưng vẫn bắt được correction. Tôi chọn hồ sơ có cấu trúc theo field (thay vì ghi chú nguyên văn) để correction chỉ cần thay một dòng và response có thể nêu đúng giá trị hiện tại, đổi lại phải chấp nhận rủi ro bỏ sót khi người dùng diễn đạt lạ. Tôi chọn compact bằng cách giữ câu fact nguyên văn cộng vài gist ngắn thay vì tóm tắt tự do, để bảo toàn thông tin cũ qua nhiều lần nén mà không cần model.
