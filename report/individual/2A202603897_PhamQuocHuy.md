# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Phạm Quốc Huy
- MSSV: 2A202603897
- Link repo và commit code đã chạy: https://github.com/pqhuy454/K5-L3B-Track3-Day18-PhamQuocHuy-2A202603897-MemorySystems4Agent — commit: 37a7e5ef49b1960aa9f6c08b3112b1d8d313ace4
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

Kết quả thật của lần nộp: `check_frozen.py` báo `39/39 protected files match`; autograder `27 passed` (`lab/results/pytest-core.txt`); thư mục test cá nhân `18 passed` (4 test cốt lõi + 6 test bonus B1/B2 + 8 test độ bền/tool trong `test_robustness.py`, `lab/results/pytest-student.txt`), riêng sáu test bonus `6 passed` (`lab/results/pytest-bonus.txt`, chạy trước khi thêm `test_robustness.py`); chạy toàn bộ `65 passed` (`lab/results/pytest-all.txt`). Benchmark offline lưu ở `lab/results/benchmark.txt`; benchmark live (bonus B3) ở `lab/results/benchmark-live.txt` (hai suite) và `lab/results/benchmark-live-run2.txt` (suite Stress chạy lại).

## Thiết kế CP1–CP3

**Ba lớp memory.** (1) *Short-term*: các message gần nhất của một thread, giữ trong `CompactMemoryManager`. (2) *Persistent*: file `User.md` của từng user, sống qua instance và thread mới. (3) *Compact*: summary của phần lịch sử cũ khi thread vượt ngưỡng token. Baseline chỉ có lớp (1) trên RAM, mỗi `thread_id` một session. Advanced có đủ ba lớp.

**Estimator** (`estimate_tokens`, `lab/src/memory_store.py`): `ceil(len(text.strip()) / 4)`, chuỗi rỗng trả 0. Cả hai agent và benchmark dùng chung hàm này nên mọi con số cùng một thước đo.

**Hồ sơ `User.md`** (`UserProfileStore`): mỗi user một file `<root>/<id>/User.md`, ghi bằng bytes UTF-8 để Windows không đổi `\n` thành `\r\n` (nhờ đó `file_size` khớp số byte thật). `edit_text` chỉ thay lần xuất hiện đầu và trả `bool`. ID an toàn (`[A-Za-z0-9_.-]`) dùng nguyên văn; ID lạ (ví dụ `../../outside`, `C:/x`) bị thay ký tự và gắn thêm 8 ký tự hash SHA-1 nên không thoát khỏi thư mục gốc và không đụng user khác.

**Định dạng hồ sơ** có cấu trúc, mỗi field một dòng `- field: value` theo `PROFILE_FIELDS` (`name`, `location`, `profession`, `response_style`, `interests`, `favorite_drink`, `favorite_food`, `pet`). Các hàm `parse_profile` và `apply_profile_updates` đọc/ghi dòng này mà vẫn giữ nguyên các dòng không liên quan. Field `response_style` và `interests` cộng dồn qua nhiều lượt (gộp tập giá trị); các field còn lại giá trị mới thay giá trị cũ.

**Trích fact** (`extract_profile_updates`): heuristic regex trên từng câu khẳng định.
- Bỏ câu hỏi (có `?`), câu mở đầu bằng "nhắc lại/nhớ lại" và câu dạng "… là gì".
- *Correction*: nơi ở và nghề chỉ lấy khi đứng sau từ chỉ cư trú/vai trò ("ở", "sống", "chuyển sang", "làm"), bỏ giá trị đứng sau từ phủ định ("không còn ở Đà Nẵng") rồi lấy giá trị xuất hiện cuối cùng, nên "chuyển sang sống ở Huế" thay "Đà Nẵng".
- *Nhiễu*: mệnh đề chứa "họp", "công tác", "đùa", "chỉ là"… bị bỏ qua, nên "Hà Nội chỉ là nơi đi họp" và "Product manager chỉ là câu đùa" không ghi đè nơi ở/nghề thật.
- *Cách diễn đạt ngoài dataset* (kiểm bằng `test_robustness.py`): tên ("Tôi là Minh Khoa", "Gọi mình là Bảo"; cụm viết hoa đứng trước chức danh như "Mình là MLOps engineer" là nghề, không phải tên); nơi ở ngoài danh sách địa danh có sẵn ("sống ở Quảng Bình", "chuyển về Thủ Đức") bằng cách lấy cụm viết hoa sau từ chỉ cư trú, chỉ dùng khi câu không có địa danh trong danh sách; nghề tiếng Việt ("làm bác sĩ", "mình là giáo viên") chỉ khi có cue rõ để không bắt nhầm "đây là phần sinh viên…"; thêm sở thích (Rust, Docker…), món ăn ("thích ăn …") và thú cưng ("có một bé mèo tên …").

**Compact** (`CompactMemoryManager`, `summarize_messages`): chỉ nén khi còn nhiều hơn `keep_messages` message và tổng (summary + message) vượt `threshold_tokens`; giữ đúng `keep_messages` message cuối và tăng counter của thread đó. Summary gồm các dòng `Fact[field]: value` (mỗi field đúng một dòng, fact mới ghi đè fact cũ cùng field nên giá trị đã bị đính chính không còn trong summary; chỉ tính câu có confidence ≥ 0.7) và `Note: <gist ≤80 ký tự>` (câu đầu không mang fact của mỗi message, giữ 6 dòng gần nhất). Summary kế thừa lần nén trước nên fact đầu thread (ví dụ tên) còn lại sau nhiều lần nén.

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
| Advanced | 2653 | 8234 | 1.00 | 5.00 | 230 | 9 |

**Công thức và phạm vi đo.**
- *Recall*: chuẩn hoá NFC rồi `casefold()` cả câu trả lời lẫn từng chuỗi kỳ vọng; đủ mọi chuỗi = 1, có một phần = 0.5, không có hoặc expected rỗng = 0; cột báo cáo là trung bình trên các câu recall.
- *Quality* (0–5, heuristic offline): `3.5 × coverage + 0.75 × [không nói "chưa có thông tin/không biết/chưa rõ"] + 0.75 × [≤ 300 ký tự]`, trong đó `coverage` là tỉ lệ chuỗi kỳ vọng có mặt; câu trả lời rỗng được 0. Baseline nhận 0.75 vì chỉ ăn điểm "gọn". Đây không phải đánh giá ngữ nghĩa của model thật.
- *Agent tokens only*: cộng `token_usage` (user + assistant, mỗi lượt một lần, gồm cả lượt recall) trên mọi training thread và recall thread. *Prompt tokens processed*: cộng `prompt_token_usage` (context thực dùng ở từng lượt) trên cùng các thread. *Compactions*: cộng `compaction_count` trên cùng các thread. *Memory growth*: tổng size `User.md` của mọi user trong suite sau trừ trước.
- *Giao thức*: sau mỗi conversation, mỗi câu recall chạy trong một thread mới; `expected_contains` chỉ đi vào hàm chấm; mỗi suite dùng `TemporaryDirectory` riêng nên hồ sơ không rò sang suite hoặc lần chạy khác.
- *Lặp lại*: benchmark offline xác định, mỗi lần chạy lại cho số liệu giống hệt nhau (đã chạy lại nhiều lần ở các mốc: trước và sau khi sửa lỗi đồ uống, và hai lần sau khi đổi cấu trúc summary đều cho cùng bảng). Số liệu Standard không đổi giữa các mốc; số liệu Stress của Advanced đổi từ prompt 9160 / 15 compaction xuống 8234 / 9 compaction sau khi tôi đổi summary sang dạng `Fact[field]` (summary gọn hơn nên ít lần vượt ngưỡng hơn). Bảng trên là của mốc nộp cuối.

## Phân tích và test CP5

**Recall qua instance mới.** Advanced ghi fact vào `User.md` ngay khi nghe, và trả lời bằng cách đọc lại file. Vì vậy instance mới tạo từ cùng `state_dir`, hỏi ở thread mới, vẫn trả lời đúng (`test_advanced_recalls_after_instance_restart` và test cá nhân `test_cross_session_recall`). Baseline chỉ có RAM theo thread nên recall 0.00 ở mọi câu recall vì mỗi câu chạy ở thread mới.

**Advanced tốn token hơn ở hội thoại ngắn.** Ở suite Standard, prompt của Advanced là 18941 so với 10870 của Baseline (+74%). Lý do: mỗi thread chỉ khoảng 10 lượt nên chưa chạm ngưỡng nén (0 compaction), trong khi mỗi lượt Advanced phải gửi thêm toàn bộ `User.md`. Chênh khoảng 8000 token tương ứng cỡ 70 token hồ sơ nhân khoảng 115 lượt. Ngoài ra response của Advanced dài hơn nên "agent tokens only" cũng nhỉnh hơn (2634 so với 2537), nhưng đổi lại recall tăng từ 0.00 lên 1.00.

**Compact đổi prompt load ở thread dài.** Ở suite Stress, Baseline phải xử lý lại toàn bộ lịch sử mỗi lượt nên prompt là 21324, tăng gần như bình phương theo số lượt. Advanced nén 9 lần nên prompt chỉ 8234 (giảm khoảng 61%), vì mỗi lượt chỉ gửi hồ sơ + summary + vài message gần nhất. Test `test_compact_reduces_prompt_load_on_long_thread` kiểm cùng hiện tượng trên thread tổng hợp 30 lượt. Điểm cần nói rõ: giảm prompt không tự chứng minh summary giữ đủ nội dung; ở đây fact ổn định được giữ vì chúng cũng nằm trong `User.md`.

**Memory growth.** `User.md` tăng 334 byte (Standard) và 230 byte (Stress); Baseline luôn 0 vì không lưu gì. Chi phí này nhỏ nhưng nó là chi phí thật và tăng theo số field/fact, và hồ sơ phải được gửi trong mọi prompt.

**Rủi ro và giới hạn của heuristic.**
- Việc trích fact vẫn là heuristic regex: dựa trên danh sách địa danh (`KNOWN_LOCATIONS`) và cụm viết hoa sau từ chỉ cư trú, danh sách từ chỉ nghề (`engineer`, `manager`, `bác sĩ`…), danh sách sở thích (`Python`, `AI`, `Rust`…). Tôi đã mở rộng cho nhiều cách nói và kiểm bằng `test_robustness.py`, nhưng cách diễn đạt quá khác (câu phức, ẩn dụ, địa danh viết thường, nghề không nằm trong danh sách) vẫn có thể bị bỏ sót, và địa danh viết hoa sau từ "ở" có thể bị nhận nhầm là nơi ở (rủi ro bỏ sót và nhận nhầm).
- Fact sai có thể được ghi vào hồ sơ và được lặp lại ở mọi lượt sau; hồ sơ chỉ sửa khi có correction mới.
- Summary vẫn là heuristic: các dòng `Fact[field]` chỉ chứa giá trị hiện tại của từng field (kiểm bằng `test_summary_keeps_only_current_value_per_field`) nhưng chỉ chứa những gì bộ trích fact nhận ra; thông tin còn lại chỉ nằm trong `Note` (6 gist gần nhất), nên chi tiết ngữ cảnh cũ vẫn bị mất khi nén.
- Recall chấm bằng so khớp chuỗi con sau `casefold()`. Chuỗi ngắn như `AI` có thể khớp nhầm vào từ khác (ví dụ "tại"), và một câu trả lời liệt kê cả giá trị cũ lẫn mới vẫn có thể đạt điểm recall; vì vậy test correction kiểm cả giá trị không được xuất hiện. Trong benchmark này Baseline vẫn có recall 0.00 nên không thấy khớp nhầm, nhưng đó là điều kiện may mắn của dữ liệu.
- Toàn bộ là mô phỏng offline xác định để kiểm chứng kiến trúc memory, không phải đo chất lượng một LLM thật hay chi phí hoá đơn.

**Bốn test cá nhân** (`lab/tests/student/test_agents.py`, log `lab/results/pytest-student.txt`: `18 passed`, gồm 4 test này, 6 test bonus trong `test_bonus.py` và 8 test độ bền trong `test_robustness.py`):
- `test_user_markdown_read_write_edit`: đọc user chưa có file, ghi/đọc lại, `file_size` khớp byte UTF-8, `edit_text` chỉ thay lần đầu, chuỗi không có trả `False` và không đổi file, hai user không chung file, ID `../../outside` không ghi ra ngoài thư mục profiles.
- `test_compact_trigger`: sau nhiều lần nén vẫn còn đúng 2 message cuối đúng nội dung/thứ tự, summary không rỗng và vẫn chứa tên từ message đầu, thread ngắn không nén (counter 0, summary rỗng).
- `test_cross_session_recall`: Baseline nhớ trong cùng thread nhưng quên ở thread mới và không tạo `User.md`; Advanced instance mới ở thread mới nhớ tên và nơi ở; correction `Nha Trang` → `Huế` thắng và câu hỏi chứa địa danh cũ không ghi đè; user khác không thấy fact.
- `test_compact_reduces_prompt_load_on_long_thread`: sau 30 lượt dài Advanced có `compactions > 0`, Baseline bằng 0, và prompt của Advanced nhỏ hơn Baseline.

Ca ngoài dataset nằm ngay trong các test này (tên "Lan Anh", "Ngọc An", địa danh Nha Trang/Huế, user tên `someone_else` và ID chứa ký tự đường dẫn); log core ở `lab/results/pytest-core.txt` (`27 passed`).

**Tám test độ bền** (`lab/tests/student/test_robustness.py`) kiểm cách diễn đạt khác với dataset: biến thể tên (và "MLOps engineer" không bị nhận là tên), biến thể nơi ở gồm địa danh ngoài danh sách và correction với địa danh đó, biến thể nghề tiếng Việt và phủ định ("không còn làm bác sĩ"), sở thích/thú cưng/món ăn, câu hỏi và yêu cầu nhắc lại không thành fact, summary chỉ giữ giá trị hiện tại của từng field, summary không đưa câu ngập ngừng vào `Fact`, và các hàm tool của B3 (kiểm field hợp lệ, giá trị rỗng, cắt giá trị dài, tách user).

**Một lỗi đã tìm được.** Lần chạy benchmark đầu cho Advanced recall 0.93 và quality 4.83 thay vì 1.00. Tôi viết đoạn chẩn đoán in ra câu hỏi bị thiếu, câu trả lời và hồ sơ cuối, thì thấy `favorite_drink: yêu thích` (đúng ra là `cà phê sữa đá`). Nguyên nhân: regex bắt động từ "uống" cũng khớp danh từ "đồ uống", nên hai câu của dataset ("…hỏi lại về đồ uống và món ăn yêu thích" và "…nơi ở hiện tại, đồ uống yêu thích và style…") ghi đè field bằng "và món ăn yêu thích" rồi "yêu thích". Cách sửa: chỉ nhận "uống" khi không đứng sau "đồ" và không theo sau là "và/yêu". Kiểm lại: 27 test autograder vẫn pass và benchmark Standard cho recall 1.00, quality 5.00 (log `lab/results/benchmark.txt`).

## Bonus và tự đánh giá

Đã làm B1, B2 (offline) và B3 (live mode). Test B1/B2: `lab/tests/student/test_bonus.py`, log `lab/results/pytest-bonus.txt` (`6 passed`). Log B3: `lab/results/benchmark-live.txt` và `lab/results/benchmark-live-run2.txt`. Tách khỏi phần bắt buộc: bonus tự chấm **10/10** (B1 3/3, B2 3/3, B3 4/4).

**B1 — Confidence threshold.** `sentence_confidence` chấm độ tin cậy của fact theo từng câu: có từ ngập ngừng ("hình như", "có lẽ", "chắc là"…) = 0.5, câu khẳng định thường = 0.9, câu có "đính chính" = 0.95. `extract_scored_updates` trả `field -> (value, confidence)` (hàm `extract_profile_updates` cũ không đổi). `AdvancedAgent` chỉ ghi fact có confidence ≥ `config.confidence_threshold` (mặc định 0.7). Đối chứng trước/sau trong test:
- Ngưỡng 0.7: "Hình như mình đang sống ở Huế." không vào `User.md` và recall ở thread mới không có Huế; ngưỡng 0.4: fact được ghi và recall có Huế.
- Hồ sơ đã có Huế, câu "Có lẽ mình đang sống ở Đà Nẵng.": ngưỡng 0.7 giữ Huế; ngưỡng 0.0 (không lọc) bị ghi đè sang Đà Nẵng.

Lợi ích: câu suy đoán không ghi đè fact đã biết. Rủi ro: câu ngập ngừng nhưng đúng sẽ bị bỏ lọt khi ngưỡng cao; điểm tin cậy dựa trên danh sách từ khoá nên cách diễn đạt khác không bị phát hiện.

**B2 — Memory decay có kiểm soát.** Mỗi field có `last_seen` và số lần nhắc (`mentions`), lưu ở `Meta.json` cạnh `User.md` (chỉ ghi khi bật decay; file này không tính vào cột Memory growth của benchmark). Trọng số `w = 0.5 ** (tuổi_ngày / (half_life × mentions))`: nhắc càng nhiều lần thì quên càng chậm. Field có `w` dưới 0.25 bị ẩn khỏi prompt và response, nhưng không bị xoá khỏi `User.md` (quên mềm): nhắc lại fact thì nhớ lại. `name` được ghim, không decay. Bật bằng tham số `decay_half_life_days` của `AdvancedAgent` (mặc định `None` = tắt, vì `config.py` bị khoá nên không thêm được field vào `LabConfig`); test dùng đồng hồ giả `now_fn` nên kết quả xác định. Kết quả trong test (half-life 30 ngày): sau 100 ngày, nghề nhắc 1 lần (w ≈ 0.10) bị quên và response ghi "chưa có thông tin"; nơi ở nhắc 4 lần (w ≈ 0.56) và tên (ghim) vẫn nhớ; khi không bật decay, nghề vẫn được nhớ (đối chứng); khi bật decay, prompt của lượt hỏi nhỏ hơn vì hồ sơ bị ẩn. Tác động lên recall: decay làm giảm prompt nhưng chính nó làm tụt recall với fact ít nhắc. Rủi ro lớn nhất là quên một fact vẫn còn đúng (ví dụ nghề của người ít nhắc tới), nên chỉ nên bật khi chấp nhận đánh đổi này.

**B3 — Live mode.**

*Cấu hình.* `.env` ở thư mục gốc (đã bị `.gitignore` bỏ qua, không commit): `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-haiku-5-5`, `LAB_FORCE_OFFLINE=0`, key đặt trong `.env`, và `ANTHROPIC_BASE_URL=https://api.fableaiapi.com`. Đây **không phải endpoint chính thức của Anthropic mà là một relay bên thứ ba**: key và toàn bộ nội dung hội thoại đi qua máy chủ đó (dữ liệu của bài lab là dữ liệu giả, không có thông tin cá nhân thật). Dependency live cài trong môi trường riêng `.venv-live` (`lab/config/requirements-live.txt`), tách khỏi `.venv` của phần bắt buộc; core vẫn chạy offline, không cần key.

*Code.* Live chỉ bật khi `not force_offline` và `config.live_mode`; test và benchmark mặc định luôn truyền `force_offline=True` nên không gọi mạng. `_maybe_build_langchain_agent` trả về chat model của `build_chat_model(self.config.model)` (dùng provider config, tức `ProviderConfig` + `base_url`). Baseline gọi model với lịch sử của đúng thread. Advanced gọi model với system prompt gồm `User.md` (đã qua B1/B2), summary và các message gần nhất; việc trích fact heuristic vẫn chạy trước mỗi lượt. Với cờ `--tools`, Advanced còn đưa cho model hai tool qua `bind_tools`: `read_user_profile` và `update_user_profile(field, value)`, với vòng lặp tối đa 3 lượt gọi tool. Hàm thực thi `_tool_read_profile` / `_tool_update_profile` kiểm field hợp lệ (`PROFILE_FIELDS`), từ chối giá trị rỗng, cắt giá trị ở 200 ký tự và ghi qua `UserProfileStore`; các hàm này được test offline trong `test_robustness.py`. Lưu ý: ghi qua tool không đi qua ngưỡng confidence của B1. `live_invoke` retry 3 lần với backoff và không ghi log nội dung request. Prompt tokens ở live lấy `input_tokens` do provider báo (nếu thiếu thì dùng estimator); "agent tokens only" vẫn dùng estimator chung. Tôi không dùng `create_agent`/`InMemorySaver`: tôi gọi `model.invoke` trực tiếp và tự giữ lịch sử bằng `CompactMemoryManager` để ít phụ thuộc API chưa kiểm chứng và dùng lại đúng cơ chế compact của phần bắt buộc.

*Cách tái hiện.* Trong `.venv-live`: `python lab/src/benchmark.py --live --suite both --tools 2>&1 | Tee-Object lab/results/benchmark-live.txt` (cả hai suite) và `python lab/src/benchmark.py --live --suite stress --tools 2>&1 | Tee-Object lab/results/benchmark-live-run2.txt` (chạy lại suite Stress để đo độ ổn định). Log đã kiểm không chứa key (`Select-String -Pattern 'sk-|api[_-]?key'` không in kết quả nào); chương trình chỉ in provider, model, host của `base_url` và cờ `tools`.

*So sánh offline và live* (offline từ `lab/results/benchmark.txt`; live chạy với `--tools`, từ `lab/results/benchmark-live.txt` và `lab/results/benchmark-live-run2.txt`).

Suite Standard (10 conversation, 101 lượt, 14 câu recall):

| Chế độ | Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---|---:|---:|---:|---:|---:|---:|
| Offline | Baseline | 2537 | 10870 | 0.00 | 0.75 | 0 | 0 |
| Offline | Advanced | 2634 | 18941 | 1.00 | 5.00 | 334 | 0 |
| Live | Baseline | 10181 | 238059 | 0.11 | 1.40 | 0 | 0 |
| Live | Advanced | 8408 | 332332 | 0.96 | 4.88 | 697 | 13 |

Suite Stress (1 conversation, 16 lượt, 3 câu recall):

| Chế độ | Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---|---:|---:|---:|---:|---:|---:|
| Offline | Baseline | 2639 | 21324 | 0.00 | 0.75 | 0 | 0 |
| Offline | Advanced | 2653 | 8234 | 1.00 | 5.00 | 230 | 9 |
| Live, lần 1 | Baseline | 6460 | 124664 | 0.00 | 0.75 | 0 | 0 |
| Live, lần 1 | Advanced | 5627 | 57967 | 1.00 | 5.00 | 294 | 28 |
| Live, lần 2 | Baseline | 6127 | 119503 | 0.00 | 0.50 | 0 | 0 |
| Live, lần 2 | Advanced | 4440 | 57961 | 1.00 | 5.00 | 496 | 28 |

*Nhận xét.*
- **Xu hướng giống offline.** Ở cả hai lần chạy Stress, Advanced đạt recall 1.00 còn Baseline 0.00, và prompt của Advanced thấp hơn Baseline ở luồng dài (lần 1: 57967 so với 124664, giảm khoảng 54%; lần 2: 57961 so với 119503, giảm khoảng 52%; offline giảm khoảng 61%). Ở suite Standard (thread ngắn) Advanced lại tốn prompt hơn Baseline (live 332332 so với 238059, +40%; offline +74%), cùng chiều với offline.
- **Độ ổn định giữa hai lần chạy Stress.** Các số do cơ chế compact quyết định gần như trùng nhau (prompt của Advanced 57967 và 57961, compaction 28 và 28, recall 1.00 cả hai lần), còn các số phụ thuộc đầu ra của model dao động: agent tokens (Advanced 5627 so với 4440; Baseline 6460 so với 6127), quality của Baseline (0.75 so với 0.50) và memory growth của Advanced (294 so với 496 byte). Vì live không xác định, cần đọc live như một khoảng chứ không phải một con số.
- **Memory growth live cao hơn offline** (Standard 697 so với 334 byte; Stress 294 và 496 so với 230). Heuristic một mình cho 334 và 230, nên phần dư nhiều khả năng do model ghi thêm vào `User.md` qua `update_user_profile`. Tôi chưa mở `User.md` của lần chạy live (state nằm trong thư mục tạm và đã bị xoá) nên chưa kiểm được nội dung model ghi có đúng không; đây là rủi ro đã nêu ở trên (ghi qua tool không qua ngưỡng confidence).
- **Standard live không hoàn hảo như offline.** Advanced đạt recall 0.96 (một trong 14 câu chỉ đúng một phần), Baseline đạt 0.11 thay vì 0.00. Tôi chưa đọc từng câu trả lời nên chưa biết nguyên nhân; một giả thuyết (chưa kiểm chứng) là một số chuỗi kỳ vọng ngắn như "ngắn gọn" xuất hiện trong câu từ chối của model mà không phải do nhớ thật, đúng với giới hạn của việc chấm recall bằng so khớp chuỗi.
- **Số tuyệt đối không so được giữa offline và live.** Live dùng `input_tokens` thật của provider, gồm phần chi phí cố định không nhìn thấy (lệnh thử một câu ngắn báo 159 input token cho khoảng 12 token nội dung, tức khoảng 140 token thêm mỗi lần gọi), system prompt và lược đồ tool; câu trả lời live cũng dài hơn nên nhiều compaction hơn (Standard 13 so với 0; Stress 28 so với 9). Chỉ nên so xu hướng. Quality live của Baseline cao hơn offline (1.40 so với 0.75 ở Standard) nhiều khả năng do heuristic chỉ nhận ba cụm "chưa có thông tin/không biết/chưa rõ" nên câu từ chối viết khác bị tính là "tự tin", không phải Baseline tốt lên.

*Chi phí và rủi ro.* Trong hai log live hiện có, tổng `input_tokens` hai agent là khoảng 930 nghìn (lần chạy hai suite: 238059 + 332332 + 124664 + 57967 = 753022; lần chạy lại Stress: 119503 + 57961 = 177464), chưa tính phần output và chưa tính lần chạy thử đầu tiên (log của nó đã bị ghi đè); số tiền thật chỉ xem được ở trang quản lý của relay, không có trong log. Suite Standard live tốn khoảng 570 nghìn input token cho hai agent, gấp nhiều lần suite Stress, và Advanced với tool tốn nhiều hơn Baseline ở thread ngắn. Rủi ro: (1) relay bên thứ ba thấy key và nội dung hội thoại, nên cần đặt hạn mức thấp, chỉ dùng dữ liệu giả và thu hồi key sau khi nộp; (2) tôi không xác minh được model phía sau relay đúng là `claude-haiku-5-5` (lệnh thử yêu cầu "trả lời đúng một từ" nhưng model trả lời cả một câu); (3) kết quả live không xác định (hai lần chạy Stress đã lệch nhau ở các số phụ thuộc đầu ra), và chỉ chạy một lần với suite Standard; (4) model ghi `User.md` qua tool mà không qua ngưỡng confidence nên có thể ghi sai hoặc ghi thừa, và tôi chưa kiểm nội dung; (5) recall chấm bằng so khớp chuỗi trên câu trả lời tự do, nên có thể sai lệch; (6) phụ thuộc mạng và rate limit.

Tự đánh giá tạm cho phần bắt buộc, dựa trên test và log đã chạy (TA sẽ đọc code và vấn đáp để chấm chính thức):

| Mã | Tự chấm | Ghi chú |
|---|---:|---|
| C1 estimator | 5/5 | |
| C2 CRUD hồ sơ, đường dẫn user | 10/10 | |
| C3 compact | 15/15 | summary theo field, giá trị đã đính chính không còn trong summary, kế thừa qua nhiều lần nén (test trong `test_robustness.py`) |
| C4 Baseline | 10/10 | |
| C5 persistent recall | 15/15 | |
| C6 correction, nhiễu, tách user | 10/10 | đã kiểm correction/nhiễu/phủ định với cách nói ngoài dataset; vẫn là heuristic nên cách nói quá khác có thể bị bỏ sót (xem mục giới hạn) |
| C7 định nghĩa chỉ số | 10/10 | |
| C8 giao thức benchmark | 10/10 | |
| C9 test cá nhân | 5/5 | |
| C10 báo cáo và bằng chứng | 10/10 | đủ hai bảng, công thức, phân tích, log thật và hash commit |
| **Tổng** | **100/100** | |

Phần còn thiếu và giới hạn: trích fact vẫn là heuristic nên chưa tổng quát hoá cho mọi cách diễn đạt; decay và confidence chưa được kiểm trên dữ liệu thật; live chỉ chạy một model qua relay bên thứ ba, suite Standard một lần và Stress hai lần, và chưa kiểm nội dung `User.md` mà model ghi qua tool.

## AI, tài liệu tham khảo và khó khăn

**Công cụ AI.** Tôi sử dụng Claude Code (Claude Sonnet 5.5) để trao đổi hướng tiếp cận, tham khảo gợi ý code và hỗ trợ chẩn đoán lỗi khi hoàn thiện các module trong `lab/src/` (`memory_store.py`, `agent_baseline.py`, `agent_advanced.py`, `benchmark.py`), bộ test cá nhân (`test_agents.py`, `test_bonus.py`) cũng như cấu trúc trình bày báo cáo. Các quyết định thiết kế (cấu trúc hồ sơ theo field, cơ chế compact, heuristic trích fact/confidence/decay) đều do tôi lựa chọn, kiểm tra lại logic và điều chỉnh qua từng checkpoint. Tôi trực tiếp chạy toàn bộ lệnh test và benchmark trên máy mình, đọc output để gỡ lỗi và tổng hợp số liệu từ log thật vào báo cáo.

**Nguồn tham khảo.** Tài liệu đề trong repo (`README.md`, `docs/contracts.md`, `docs/student_guide.md`, `docs/CHECKPOINTS.md`, `docs/RUBRIC.md`, `docs/SUBMISSION.md`) và test cố định trong `lab/tests/autograder/`.

**Cách tự kiểm chứng.** Chạy từng nhóm test theo checkpoint (`-m cp1` … `-m cp4`), rồi chạy toàn bộ autograder, test cá nhân và `check_frozen.py`; chạy benchmark nhiều lần và so sánh số liệu; dùng đoạn chẩn đoán in từng câu recall chưa đủ điểm để tìm lỗi regex đồ uống.

**Khó khăn và quyết định.** Khó nhất là viết heuristic trích fact vừa đủ chặt để không lưu câu hỏi/nhiễu nhưng vẫn bắt được correction. Tôi chọn hồ sơ có cấu trúc theo field (thay vì ghi chú nguyên văn) để correction chỉ cần thay một dòng và response có thể nêu đúng giá trị hiện tại, đổi lại phải chấp nhận rủi ro bỏ sót khi người dùng diễn đạt lạ. Tôi chọn compact bằng cách giữ trạng thái fact theo từng field (`Fact[field]`) cộng vài gist ngắn thay vì tóm tắt tự do, để bảo toàn thông tin ổn định qua nhiều lần nén mà không cần model và để fact đã đính chính không nằm lại trong summary.
