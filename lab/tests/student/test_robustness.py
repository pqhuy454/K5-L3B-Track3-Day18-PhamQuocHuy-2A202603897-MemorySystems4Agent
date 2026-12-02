"""Test độ bền của việc trích fact và summary với cách diễn đạt NGOÀI dataset, cùng các hàm tool của B3."""
from __future__ import annotations

import unicodedata
from pathlib import Path

from agent_advanced import AdvancedAgent
from config import LabConfig
from memory_store import CompactMemoryManager, extract_profile_updates
from model_provider import ProviderConfig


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


def test_name_variants_and_job_title_is_not_a_name() -> None:
    assert extract_profile_updates("Tôi là Minh Khoa.")["name"] == "Minh Khoa"
    assert extract_profile_updates("Gọi mình là Bảo nhé.")["name"] == "Bảo"
    assert extract_profile_updates("Mình tên là Lan Anh, mình ở Huế.")["name"] == "Lan Anh"
    # Cụm viết hoa đứng trước chức danh là nghề, không phải tên.
    facts = extract_profile_updates("Mình là MLOps engineer.")
    assert "name" not in facts
    assert facts["profession"] == "MLOps engineer"


def test_location_variants_including_places_outside_known_list() -> None:
    assert extract_profile_updates("Tôi đang sống ở Quảng Bình.")["location"] == "Quảng Bình"
    assert extract_profile_updates("Mình chuyển về Thủ Đức.")["location"] == "Thủ Đức"
    assert extract_profile_updates("Mình sống tại Huế.")["location"] == "Huế"
    # Correction với địa danh ngoài danh sách: giá trị mới thắng, giá trị bị phủ định bị bỏ.
    assert extract_profile_updates("Mình không còn ở Quảng Bình, giờ mình ở Vũng Tàu.")["location"] == "Vũng Tàu"
    # Nhiễu và phủ định không ghi thành nơi ở.
    assert "location" not in extract_profile_updates("Mình đang du lịch ở Đà Lạt.")
    assert "location" not in extract_profile_updates("Mình không sống ở Quảng Bình.")


def test_profession_variants_and_correction() -> None:
    assert extract_profile_updates("Mình làm bác sĩ.")["profession"] == "bác sĩ"
    assert extract_profile_updates("Hiện tại mình là giáo viên.")["profession"] == "giáo viên"
    assert extract_profile_updates("Nghề của mình là data scientist.")["profession"] == "data scientist"
    assert extract_profile_updates("Mình không còn làm bác sĩ, giờ mình làm giáo viên.")["profession"] == "giáo viên"
    assert "profession" not in extract_profile_updates("Mình không còn làm bác sĩ.")


def test_interests_pet_and_food_variants() -> None:
    assert extract_profile_updates("Mình thích Rust và Docker.")["interests"] == "Rust; Docker"
    assert extract_profile_updates("Mình có một bé mèo tên Mướp.")["pet"] == "mèo tên Mướp"
    assert extract_profile_updates("Mình thích ăn bún bò.")["favorite_food"] == "bún bò"


def test_questions_and_requests_never_become_facts() -> None:
    for text in ("Tên mình là gì?", "Mình sống ở Quảng Bình phải không?", "Nhắc lại giúp mình nghề của mình."):
        assert extract_profile_updates(text) == {}


def test_summary_keeps_only_current_value_per_field() -> None:
    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    manager.append("t", "user", "Mình đang sống ở Đà Nẵng.")
    manager.append("t", "user", "Mình không còn ở Đà Nẵng, giờ mình chuyển sang sống ở Huế.")
    for index in range(12):
        manager.append("t", "user", ("Bối cảnh kỹ thuật cho lịch sử dài. " * 12) + str(index))
    summary = norm(str(manager.context("t")["summary"]))
    assert manager.compaction_count("t") > 0
    assert "fact[location]: huế" in summary
    assert "đà nẵng" not in summary  # giá trị đã hết hiệu lực không còn trong summary


def test_summary_does_not_promote_hedged_fact() -> None:
    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    manager.append("t", "user", "Có lẽ mình đang sống ở Đà Nẵng.")
    for index in range(6):
        manager.append("t", "user", ("Bối cảnh kỹ thuật cho lịch sử dài. " * 12) + str(index))
    assert manager.compaction_count("t") > 0
    assert "fact[location]" not in norm(str(manager.context("t")["summary"]))


def test_tool_functions_validate_and_write_profile(tmp_path: Path) -> None:
    agent = AdvancedAgent(make_config(tmp_path), force_offline=True)
    assert agent._tool_read_profile("u") == "(hồ sơ trống)"
    assert agent._tool_update_profile("u", "location", "Huế") == "Đã lưu."
    assert "Huế" in agent._tool_read_profile("u")
    assert agent.memory_file_size("u") > 0

    assert "không hợp lệ" in agent._tool_update_profile("u", "salary", "1000").casefold()
    assert agent._tool_update_profile("u", "location", "   ") == "Giá trị rỗng, không lưu."

    agent._tool_update_profile("u", "pet", "x" * 500)  # giá trị quá dài bị cắt
    assert "x" * 201 not in agent.profile_store.read_text("u")

    # Tool ghi theo user: user khác không thấy.
    assert agent._tool_read_profile("other") == "(hồ sơ trống)"
