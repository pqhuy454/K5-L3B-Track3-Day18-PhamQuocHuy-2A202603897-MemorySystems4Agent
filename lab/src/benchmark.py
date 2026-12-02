from __future__ import annotations

import argparse
import json
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """Đọc danh sách conversation (JSON, UTF-8) từ đĩa."""

    return json.loads(Path(path).read_text(encoding="utf-8"))


def _norm(text: str) -> str:
    """Chuẩn hoá để so khớp: Unicode NFC rồi casefold."""

    return unicodedata.normalize("NFC", text or "").casefold()


def _count_hits(answer: str, expected: list[str]) -> int:
    haystack = _norm(answer)
    return sum(1 for item in expected if _norm(item) in haystack)


def recall_points(answer: str, expected: list[str]) -> float:
    """1 nếu đủ mọi chuỗi kỳ vọng, 0.5 nếu có một phần, 0 nếu không có / expected rỗng."""

    if not expected:
        return 0.0
    hits = _count_hits(answer, expected)
    if hits == len(expected):
        return 1.0
    return 0.5 if hits > 0 else 0.0


# Cụm cho thấy agent thừa nhận không có thông tin.
_UNCERTAIN_MARKERS = ("chưa có thông tin", "không biết", "chưa rõ")
_QUALITY_MAX_CHARS = 300


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Điểm heuristic 0-5 (chỉ mô phỏng offline, không phải đánh giá ngữ nghĩa của model thật).

    quality = 3.5 * coverage + 0.75 * [không thừa nhận thiếu thông tin] + 0.75 * [gọn <= 300 ký tự]
    - coverage = (số chuỗi kỳ vọng xuất hiện) / (số chuỗi kỳ vọng); 0 nếu expected rỗng.
    - Hai điểm cộng chỉ áp dụng khi answer không rỗng.
    Max = 3.5 + 0.75 + 0.75 = 5.
    """

    answer = answer or ""
    if not answer.strip():
        return 0.0
    coverage = _count_hits(answer, expected) / len(expected) if expected else 0.0
    confident = not any(marker in _norm(answer) for marker in _UNCERTAIN_MARKERS)
    concise = len(answer) <= _QUALITY_MAX_CHARS
    return 3.5 * coverage + 0.75 * confident + 0.75 * concise


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """Đánh giá một agent trên toàn bộ conversation theo cùng giao thức.

    Với mỗi conversation: nạp `turns` vào một training thread riêng, ngay sau đó hỏi từng câu
    recall, mỗi câu một thread MỚI. `expected_contains` chỉ đi vào hàm chấm, không vào agent.
    Token/prompt/compaction cộng trên mọi training + recall thread; memory growth = tổng size
    profile của mọi user sau trừ trước.
    """

    user_ids = sorted({conv["user_id"] for conv in conversations})
    size_before = sum(agent.memory_file_size(user) for user in user_ids)

    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for conv in conversations:
        user_id = conv["user_id"]
        train_thread = f"{conv['id']}-train"
        threads.append(train_thread)
        for turn in conv["turns"]:
            agent.reply(user_id, train_thread, turn)

        for index, item in enumerate(conv.get("recall_questions", []), start=1):
            recall_thread = f"{conv['id']}-recall-{index}"
            threads.append(recall_thread)
            result = agent.reply(user_id, recall_thread, item["question"])
            answer = result["response"]
            expected = item["expected_contains"]
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    size_after = sum(agent.memory_file_size(user) for user in user_ids)
    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(t) for t in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(t) for t in threads),
        recall_score=sum(recall_scores) / len(recall_scores) if recall_scores else 0.0,
        response_quality=sum(quality_scores) / len(quality_scores) if quality_scores else 0.0,
        memory_growth_bytes=size_after - size_before,
        compactions=sum(agent.compaction_count(t) for t in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """Bảng markdown: mỗi hàng một agent, đủ 6 chỉ số."""

    header = (
        "| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall "
        "| Response quality | Memory growth (bytes) | Compactions |"
    )
    separator = "|---|---:|---:|---:|---:|---:|---:|"
    lines = [header, separator]
    for row in rows:
        lines.append(
            f"| {row.agent_name} | {row.agent_tokens_only} | {row.prompt_tokens_processed} "
            f"| {row.recall_score:.2f} | {row.response_quality:.2f} "
            f"| {row.memory_growth_bytes} | {row.compactions} |"
        )
    return "\n".join(lines)


def _run_suite(title: str, path: Path, base_config, live: bool = False, tools: bool = False) -> None:
    conversations = load_conversations(path)
    turns = sum(len(c["turns"]) for c in conversations)
    recalls = sum(len(c.get("recall_questions", [])) for c in conversations)
    print(f"## {title}" + (" [LIVE]" if live else ""))
    print(f"{len(conversations)} conversations, {turns} turns, {recalls} recall questions\n")

    # State tạm riêng cho từng suite: không dùng lại hồ sơ của lần chạy/suite khác.
    with tempfile.TemporaryDirectory() as tmp:
        config = replace(base_config, state_dir=Path(tmp))
        baseline = BaselineAgent(config, force_offline=not live)
        advanced = AdvancedAgent(config, force_offline=not live, live_tools=live and tools)
        rows = [
            run_agent_benchmark("Baseline", baseline, conversations, config),
            run_agent_benchmark("Advanced", advanced, conversations, config),
        ]
    print(format_rows(rows))
    print()


def main(argv: list[str] | None = None) -> None:
    """Chạy hai suite: Standard và Long-Context Stress, mỗi suite so Baseline với Advanced.

    Mặc định (không tham số) chạy offline cả hai suite. Bonus B3: `--live` gọi model thật theo
    cấu hình `.env` (mặc định chỉ suite stress để tiết kiệm chi phí; chọn bằng `--suite`).
    """

    parser = argparse.ArgumentParser(description="Memory benchmark: Baseline vs Advanced")
    parser.add_argument("--live", action="store_true", help="gọi model thật (cần .env, tốn chi phí API)")
    parser.add_argument("--suite", choices=("standard", "stress", "both"), default=None)
    parser.add_argument("--tools", action="store_true", help="(với --live) cho Advanced dùng tool đọc/ghi User.md")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parents[2]
    config = load_config(root)
    suite = args.suite or ("stress" if args.live else "both")

    if args.live:
        if not config.live_mode:
            raise SystemExit(
                "Live mode chưa bật: cần .env với LLM_PROVIDER, key hợp lệ và LAB_FORCE_OFFLINE=0 "
                "(xem lab/config/env.example)."
            )
        host = urlparse(config.model.base_url).netloc if config.model.base_url else "(mặc định của provider)"
        # Chỉ in provider/model/host; tuyệt đối không in API key.
        print(
            f"Live mode: provider={config.model.provider} model={config.model.model_name} "
            f"base_url_host={host} tools={args.tools}\n"
        )

    if suite in ("standard", "both"):
        _run_suite("Standard benchmark", config.data_dir / "conversations.json", config, live=args.live, tools=args.tools)
    if suite in ("stress", "both"):
        _run_suite(
            "Long-context stress benchmark",
            config.data_dir / "advanced_long_context.json",
            config,
            live=args.live,
            tools=args.tools,
        )


if __name__ == "__main__":
    main()
