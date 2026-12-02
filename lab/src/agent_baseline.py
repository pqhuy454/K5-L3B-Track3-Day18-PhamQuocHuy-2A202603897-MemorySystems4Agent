from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    answer_from_profile,
    apply_profile_updates,
    estimate_tokens,
    extract_profile_updates,
    parse_profile,
)
from model_provider import build_chat_model, input_tokens_from_usage, message_text

# Bonus B3 (live mode): system prompt dùng chung cho cả hai agent khi gọi model thật.
LIVE_SYSTEM_PROMPT = (
    "Bạn là trợ lý hội thoại. Chỉ dựa trên thông tin có trong hội thoại hoặc hồ sơ được cung cấp. "
    "Nếu thông tin mới mâu thuẫn thông tin cũ, ưu tiên thông tin mới nhất. "
    "Nếu chưa biết, nói rõ là chưa biết. Trả lời ngắn gọn bằng tiếng Việt."
)


def live_invoke(model, messages, retries: int = 3):
    """Gọi chat model với retry + backoff. Không ghi log nội dung request (tránh lộ secret/dữ liệu)."""

    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            return model.invoke(messages)
        except Exception as exc:  # lỗi mạng / rate limit
            last_error = exc
            time.sleep(2**attempt)
    raise RuntimeError(f"Live call failed after {retries} attempts: {type(last_error).__name__}") from last_error


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:
    """Agent A: chỉ có within-session memory, không có persistent `User.md`.

    Mỗi `thread_id` là một session độc lập: fact học ở thread này không sang thread khác,
    kể cả cùng user.
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        # Bonus B3: ở live mode, `langchain_agent` là chat model từ `build_chat_model`.
        self.langchain_agent = (
            self._maybe_build_langchain_agent() if (not force_offline and self.config.live_mode) else None
        )

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Trả về dict có `response` (str), `prompt_tokens` (int) và `mode`.

        Có model live (bonus B3) thì gọi model thật; ngược lại đi đường offline xác định.
        """

        if self.langchain_agent is not None:
            return self._reply_live(thread_id, message)
        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        """Tổng token user + assistant tích luỹ của một thread (0 nếu chưa có lượt nào)."""

        session = self.sessions.get(thread_id)
        return session.token_usage if session else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        """Tổng prompt context đã xử lý ở mọi lượt của thread (0 nếu chưa có lượt nào)."""

        session = self.sessions.get(thread_id)
        return session.prompt_tokens_processed if session else 0

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        """Một lượt xác định, chỉ dùng lịch sử của chính thread này.

        Thứ tự: append user -> đo prompt (toàn bộ lịch sử thread, gồm message hiện tại đúng
        một lần) -> sinh response từ fact trong thread -> append assistant -> cộng token.
        """

        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})

        prompt_tokens = sum(estimate_tokens(m["content"]) for m in session.messages)
        session.prompt_tokens_processed += prompt_tokens

        response = answer_from_profile(message, self._facts_in_session(session))

        session.messages.append({"role": "assistant", "content": response})
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": "offline"}

    @staticmethod
    def _facts_in_session(session: SessionState) -> dict[str, str]:
        """Dựng fact từ các message user của CHÍNH thread này (RAM, không ghi file)."""

        text = ""
        for item in session.messages:
            if item["role"] == "user":
                updates = extract_profile_updates(item["content"])
                if updates:
                    text = apply_profile_updates(text, updates)
        return parse_profile(text)

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Optionally wire `create_agent` + `InMemorySaver` here.

        Use `build_chat_model(self.config.model)` so the baseline can run with any supported provider.
        """

        return build_chat_model(self.config.model)

    def _reply_live(self, thread_id: str, message: str) -> dict[str, Any]:
        """Một lượt gọi model thật, chỉ với lịch sử của chính thread (không có profile/summary)."""

        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})

        lc_messages = [("system", LIVE_SYSTEM_PROMPT)] + [(m["role"], m["content"]) for m in session.messages]
        result = live_invoke(self.langchain_agent, lc_messages)
        response = message_text(result)

        # Prompt: ưu tiên input_tokens do provider báo; nếu không có thì dùng estimator chung.
        estimated = estimate_tokens(LIVE_SYSTEM_PROMPT) + sum(estimate_tokens(m["content"]) for m in session.messages)
        prompt_tokens = input_tokens_from_usage([result]) or estimated
        session.prompt_tokens_processed += prompt_tokens

        session.messages.append({"role": "assistant", "content": response})
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": "live"}
