from __future__ import annotations

import unicodedata
from pathlib import Path

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import LabConfig
from memory_store import CompactMemoryManager, UserProfileStore
from model_provider import ProviderConfig


def norm(text: str) -> str:
    """NFC + casefold, cùng cách chuẩn hoá với benchmark."""

    return unicodedata.normalize("NFC", text).casefold()


def make_config(tmp_path: Path) -> LabConfig:
    """Config cô lập: state nằm trong tmp_path, ngưỡng compact nhỏ để nén xảy ra nhanh, luôn offline."""

    provider = ProviderConfig(provider="openai", model_name="offline-test", temperature=0.0)
    return LabConfig(
        base_dir=tmp_path,
        data_dir=tmp_path,
        state_dir=tmp_path / "state",
        compact_threshold_tokens=80,
        compact_keep_messages=2,
        model=provider,
        judge_model=provider,
        live_mode=False,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """User.md: đọc file chưa có, ghi, sửa đúng một lần, sửa chuỗi không có, tách user."""

    store = UserProfileStore(tmp_path / "profiles")
    assert store.read_text("alice") == ""  # chưa có file
    assert store.file_size("alice") == 0

    content = "Tên: An\nNơi ở: Huế và Huế"
    path = store.write_text("alice", content)
    assert path.exists() and store.read_text("alice") == content
    assert store.file_size("alice") == len(content.encode("utf-8"))

    # Chỉ lần xuất hiện đầu tiên bị thay.
    assert store.edit_text("alice", "Huế", "Đà Lạt") is True
    assert store.read_text("alice") == "Tên: An\nNơi ở: Đà Lạt và Huế"

    # Chuỗi không tồn tại: trả False và không đổi nội dung.
    before = store.read_text("alice")
    assert store.edit_text("alice", "không có chuỗi này", "x") is False
    assert store.read_text("alice") == before

    # Hai user không dùng chung file; instance mới đọc lại đúng.
    store.write_text("bob", "Tên: Bình")
    assert store.path_for("alice") != store.path_for("bob")
    assert store.read_text("alice") == before
    assert UserProfileStore(tmp_path / "profiles").read_text("bob") == "Tên: Bình"

    # ID có ký tự đường dẫn không được ghi ra ngoài thư mục profiles.
    escaped = store.write_text("../../outside", "x")
    assert escaped.resolve().is_relative_to((tmp_path / "profiles").resolve())


def test_compact_trigger(tmp_path: Path) -> None:
    """Thread dài kích hoạt compact: giữ đúng recent, summary kế thừa fact cũ, thread khác không bị ảnh hưởng."""

    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    manager.append("long", "user", "Mình tên là Ngọc An.")
    filler = [("Bối cảnh kỹ thuật cho lịch sử dài. " * 12) + str(i) for i in range(8)]
    for text in filler:
        manager.append("long", "user", text)

    ctx = manager.context("long")
    assert manager.compaction_count("long") >= 2
    assert ctx["compactions"] == manager.compaction_count("long")
    # Recent: đúng 2 message cuối, đúng nội dung và thứ tự.
    assert ctx["messages"] == [{"role": "user", "content": text} for text in filler[-2:]]
    # Summary có nội dung và vẫn giữ fact từ message đầu sau nhiều lần nén.
    assert isinstance(ctx["summary"], str) and ctx["summary"].strip()
    assert "ngọc an" in norm(ctx["summary"])

    # Thread ngắn: không nén, counter = 0, lịch sử nguyên vẹn.
    manager.append("short", "user", "xin chào")
    assert manager.compaction_count("short") == 0
    assert manager.context("short")["messages"] == [{"role": "user", "content": "xin chào"}]
    assert manager.context("short")["summary"] == ""


def test_cross_session_recall(tmp_path: Path) -> None:
    """Advanced nhớ qua instance + thread mới và cập nhật correction; Baseline quên khi sang thread mới."""

    config = make_config(tmp_path)
    advanced = AdvancedAgent(config, force_offline=True)
    baseline = BaselineAgent(config, force_offline=True)
    for agent in (advanced, baseline):
        agent.reply("person", "learn", "Mình tên là Lan Anh. Mình đang sống ở Nha Trang.")

    # Baseline: nhớ trong cùng thread nhưng quên ở thread mới; không tạo User.md.
    assert "lan anh" in norm(baseline.reply("person", "learn", "Mình tên gì?")["response"])
    assert "lan anh" not in norm(baseline.reply("person", "fresh", "Mình tên gì?")["response"])
    assert baseline.memory_file_size("person") == 0

    # Advanced: instance MỚI + thread MỚI vẫn nhớ (đọc từ file, không phải RAM).
    restarted = AdvancedAgent(config, force_offline=True)
    answer = norm(restarted.reply("person", "fresh", "Tên mình và nơi mình đang sống là gì?")["response"])
    assert "lan anh" in answer and "nha trang" in answer

    # Correction + câu hỏi chứa địa danh cũ: nơi ở mới thay cũ, câu hỏi không ghi đè.
    restarted.reply("person", "fix", "Mình không còn ở Nha Trang, giờ mình chuyển sang sống ở Huế.")
    restarted.reply("person", "ask", "Mình có sống ở Nha Trang không?")
    final = norm(AdvancedAgent(config, force_offline=True).reply("person", "last", "Mình đang ở đâu?")["response"])
    assert "huế" in final
    assert "nha trang" not in final

    # User khác không thấy fact của person.
    other = norm(restarted.reply("someone_else", "t", "Mình tên gì và ở đâu?")["response"])
    assert "lan anh" not in other and "huế" not in other


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """Luồng dài: Advanced nén (compactions > 0) và xử lý ít prompt token hơn Baseline."""

    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    for index in range(30):
        text = ("Tin tức kỹ thuật và bối cảnh dài về một hệ thống phần mềm. " * 6) + str(index)
        baseline.reply("reader", "long", text)
        advanced.reply("reader", "long", text)

    assert advanced.compaction_count("long") > 0
    assert baseline.compaction_count("long") == 0
    assert 0 < advanced.prompt_token_usage("long") < baseline.prompt_token_usage("long")
    # Compact không được cắt bỏ phần recent: ngữ cảnh còn lại nhỏ hơn toàn bộ lịch sử Baseline đang giữ.
    kept = advanced.compact_memory.context("long")["messages"]
    assert 0 < len(kept) < 60
