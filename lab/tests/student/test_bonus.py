"""Test bonus B1 (confidence threshold) và B2 (memory decay). Đều offline, xác định."""
from __future__ import annotations

import unicodedata
from dataclasses import replace
from pathlib import Path

from agent_advanced import AdvancedAgent
from config import LabConfig
from memory_store import extract_scored_updates, field_weight, sentence_confidence
from model_provider import ProviderConfig

DAY = 86400.0


def norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def make_config(tmp_path: Path) -> LabConfig:
    provider = ProviderConfig(provider="openai", model_name="offline-test", temperature=0.0)
    return LabConfig(
        base_dir=tmp_path,
        data_dir=tmp_path,
        state_dir=tmp_path / "state",
        compact_threshold_tokens=600,
        compact_keep_messages=4,
        model=provider,
        judge_model=provider,
        live_mode=False,
    )


def ask(agent: AdvancedAgent, thread: str, question: str) -> str:
    return norm(agent.reply("person", thread, question)["response"])


# ----------------------------------------------------------------------------- B1


def test_confidence_scores_order_hedge_plain_correction() -> None:
    plain = sentence_confidence("Mình đang sống ở Huế.")
    hedged = sentence_confidence("Hình như mình đang sống ở Huế.")
    corrected = sentence_confidence("Mình đính chính: giờ mình đang ở Huế.")
    assert hedged < 0.7 <= plain < corrected

    scored = extract_scored_updates("Hình như mình đang sống ở Huế. Mình tên là Lan Anh.")
    assert scored["location"] == ("Huế", hedged)
    assert scored["name"][0] == "Lan Anh" and scored["name"][1] == plain


def test_threshold_blocks_low_confidence_fact_before_after(tmp_path: Path) -> None:
    default = make_config(tmp_path / "default")  # threshold 0.7: mặc định
    relaxed = replace(make_config(tmp_path / "relaxed"), confidence_threshold=0.4)

    sizes = {}
    for label, config in (("default", default), ("relaxed", relaxed)):
        agent = AdvancedAgent(config, force_offline=True)
        agent.reply("person", "learn", "Mình tên là Lan Anh.")
        sizes[label, "name_only"] = agent.memory_file_size("person")
        agent.reply("person", "learn", "Hình như mình đang sống ở Huế.")
        sizes[label, "after_hedge"] = agent.memory_file_size("person")
        sizes[label, "recall"] = ask(AdvancedAgent(config, force_offline=True), "fresh", "Mình tên gì và ở đâu?")

    # Câu chắc chắn được ghi ở cả hai cấu hình.
    assert sizes["default", "name_only"] > 0 and sizes["relaxed", "name_only"] > 0
    assert "lan anh" in sizes["default", "recall"] and "lan anh" in sizes["relaxed", "recall"]
    # Trước (ngưỡng 0.7): fact ngập ngừng KHÔNG vào hồ sơ. Sau (ngưỡng 0.4): vào hồ sơ.
    assert sizes["default", "after_hedge"] == sizes["default", "name_only"]
    assert sizes["relaxed", "after_hedge"] > sizes["relaxed", "name_only"]
    assert "huế" not in sizes["default", "recall"]
    assert "huế" in sizes["relaxed", "recall"]


def test_threshold_protects_known_fact_from_low_confidence_overwrite(tmp_path: Path) -> None:
    strict = make_config(tmp_path / "strict")
    open_door = replace(make_config(tmp_path / "open"), confidence_threshold=0.0)
    results = {}
    for label, config in (("strict", strict), ("open", open_door)):
        agent = AdvancedAgent(config, force_offline=True)
        agent.reply("person", "learn", "Mình đang sống ở Huế.")
        agent.reply("person", "learn", "Có lẽ mình đang sống ở Đà Nẵng.")
        results[label] = ask(AdvancedAgent(config, force_offline=True), "fresh", "Mình đang ở đâu?")

    assert "huế" in results["strict"] and "đà nẵng" not in results["strict"]
    assert "đà nẵng" in results["open"] and "huế" not in results["open"]  # đối chứng: không có ngưỡng thì bị ghi đè


# ----------------------------------------------------------------------------- B2


def test_field_weight_depends_on_age_and_mentions() -> None:
    assert field_weight(0, 1, 30) == 1.0
    assert field_weight(30 * DAY, 1, 30) == 0.5
    # Nhắc nhiều lần => quên chậm hơn ở cùng một tuổi.
    assert field_weight(30 * DAY, 3, 30) > field_weight(30 * DAY, 1, 30)
    # Tuổi âm (đồng hồ lệch) không làm trọng số vượt 1.
    assert field_weight(-5 * DAY, 1, 30) == 1.0


def test_decay_forgets_rare_old_fact_but_keeps_pinned_and_frequent(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    clock = [1_000_000.0]
    agent = AdvancedAgent(config, force_offline=True, decay_half_life_days=30, now_fn=lambda: clock[0])

    agent.reply("person", "learn", "Mình tên là Lan Anh.")
    for _ in range(4):  # location được nhắc 4 lần => chu kỳ bán rã hiệu dụng 120 ngày
        agent.reply("person", "learn", "Mình đang sống ở Huế.")
    agent.reply("person", "learn", "Mình làm backend engineer.")  # chỉ nhắc 1 lần

    question = "Tên, nơi ở và nghề của mình là gì?"
    clock[0] += 1 * DAY
    fresh = ask(agent, "day1", question)
    assert "lan anh" in fresh and "huế" in fresh and "backend engineer" in fresh

    clock[0] += 99 * DAY  # tổng 100 ngày
    old = ask(agent, "day100", question)
    assert "lan anh" in old  # name được ghim
    assert "huế" in old  # trọng số 0.5 ** (100/120) ~ 0.56 >= 0.25
    assert "backend engineer" not in old  # trọng số 0.5 ** (100/30) ~ 0.10 < 0.25
    assert "chưa có thông tin" in old

    # Quên mềm: dữ liệu vẫn còn trong User.md, chỉ bị ẩn khỏi prompt/response.
    assert "backend engineer" in agent.profile_store.read_text("person")

    # Nhắc lại thì nhớ lại.
    agent.reply("person", "again", "Mình làm backend engineer.")
    assert "backend engineer" in ask(agent, "day100b", question)


def test_decay_off_by_default_and_shrinks_prompt_when_on(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    clock = [0.0]
    decaying = AdvancedAgent(config, force_offline=True, decay_half_life_days=30, now_fn=lambda: clock[0])
    decaying.reply("person", "learn", "Mình làm backend engineer. Mình đang sống ở Huế.")
    clock[0] += 365 * DAY

    # Đối chứng: không bật decay => cùng hồ sơ, một năm sau vẫn trả lời đủ.
    control = AdvancedAgent(config, force_offline=True)
    assert "backend engineer" in ask(control, "c", "Nghề của mình là gì?")

    # Bật decay: fact đã quên, và prompt của lượt hỏi nhỏ hơn vì hồ sơ bị ẩn.
    decayed = ask(decaying, "d", "Nghề của mình là gì?")
    assert "backend engineer" not in decayed
    assert decaying.prompt_token_usage("d") < control.prompt_token_usage("c")
