from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    PINNED_FIELDS,
    PROFILE_FIELDS,
    CompactMemoryManager,
    UserProfileStore,
    answer_from_profile,
    apply_profile_updates,
    drop_profile_fields,
    estimate_tokens,
    extract_scored_updates,
    field_weight,
    parse_profile,
)
from agent_baseline import LIVE_SYSTEM_PROMPT, live_invoke
from model_provider import build_chat_model, input_tokens_from_usage, message_text


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """Agent B / Advanced Agent với 3 lớp memory:

    1. within-session memory: recent messages của thread (trong `CompactMemoryManager`)
    2. persistent `User.md`: fact bền vững theo user, sống qua instance/thread mới
    3. compact memory: summary của phần lịch sử cũ khi thread dài
    """

    def __init__(
        self,
        config: LabConfig | None = None,
        force_offline: bool = False,
        decay_half_life_days: float | None = None,
        decay_floor: float = 0.25,
        now_fn: Callable[[], float] = time.time,
        live_tools: bool = False,
    ) -> None:
        # Bonus B2: `decay_half_life_days=None` tắt decay (mặc định). `now_fn` cho phép test
        # dùng đồng hồ giả để kết quả xác định.
        self.decay_half_life_days = decay_half_life_days
        self.decay_floor = decay_floor
        self.now_fn = now_fn
        # Bonus B3: `live_tools=True` cho model live đọc/ghi `User.md` qua tool (chỉ có tác dụng khi live).
        self.live_tools = live_tools
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}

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
            return self._reply_live(user_id, thread_id, message)
        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return self.compact_memory.compaction_count(thread_id)

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Một lượt xác định, theo đúng thứ tự:

        1. trích fact ổn định từ message  2. ghi/cập nhật `User.md`  3. append message user
        4. đo prompt (profile + summary + recent, message hiện tại nằm trong recent đúng một lần)
        5. sinh response từ hồ sơ  6. append assistant  7. cộng token.
        """

        self._learn(user_id, message)

        self.compact_memory.append(thread_id, "user", message)

        prompt_tokens = self._estimate_prompt_context_tokens(user_id, thread_id)
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt_tokens

        response = self._offline_response(user_id, thread_id, message)

        self.compact_memory.append(thread_id, "assistant", response)
        self.thread_tokens[thread_id] = (
            self.thread_tokens.get(thread_id, 0) + estimate_tokens(message) + estimate_tokens(response)
        )
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": "offline"}

    def _learn(self, user_id: str, message: str) -> None:
        """Trích fact từ message và cập nhật `User.md` (dùng chung cho offline và live).

        Bonus B1: chỉ ghi fact có confidence >= config.confidence_threshold.
        """

        scored = extract_scored_updates(message)
        updates = {k: v for k, (v, conf) in scored.items() if conf >= self.config.confidence_threshold}
        if updates:
            current = self.profile_store.read_text(user_id)
            updated = apply_profile_updates(current, updates)
            if updated != current:
                self.profile_store.write_text(user_id, updated)
            self._touch_meta(user_id, updates)

    # -- Bonus B3: tool cho model live đọc/ghi User.md ------------------------------------

    def _tool_read_profile(self, user_id: str) -> str:
        """Nội dung hồ sơ mà tool `read_user_profile` trả cho model (đã áp dụng decay)."""

        return self._active_profile_text(user_id).strip() or "(hồ sơ trống)"

    def _tool_update_profile(self, user_id: str, field: str, value: str) -> str:
        """Ghi một fact vào `User.md` theo yêu cầu của model; kiểm tra field và độ dài để tránh ghi bừa."""

        field, value = (field or "").strip(), (value or "").strip()[:200]
        if field not in PROFILE_FIELDS:
            return f"Field không hợp lệ: {field!r}. Hợp lệ: {', '.join(PROFILE_FIELDS)}."
        if not value:
            return "Giá trị rỗng, không lưu."
        current = self.profile_store.read_text(user_id)
        updated = apply_profile_updates(current, {field: value})
        if updated != current:
            self.profile_store.write_text(user_id, updated)
        self._touch_meta(user_id, {field: value})
        return "Đã lưu."

    def _invoke_with_tools(self, user_id: str, lc_messages: list, max_rounds: int = 3) -> tuple[str, int]:
        """Gọi model live với hai tool (đọc/ghi hồ sơ); trả về (câu trả lời, tổng input_tokens provider báo)."""

        from langchain_core.messages import ToolMessage
        from langchain_core.tools import tool

        @tool
        def read_user_profile() -> str:
            """Đọc hồ sơ User.md của người dùng hiện tại."""
            return self._tool_read_profile(user_id)

        @tool
        def update_user_profile(field: str, value: str) -> str:
            """Lưu hoặc sửa một fact ổn định của người dùng vào User.md.
            field là một trong: name, location, profession, response_style, interests,
            favorite_drink, favorite_food, pet."""
            return self._tool_update_profile(user_id, field, value)

        tools = {t.name: t for t in (read_user_profile, update_user_profile)}
        model = self.langchain_agent.bind_tools(list(tools.values()))
        messages = list(lc_messages)
        provider_tokens = 0
        reply = None
        for _ in range(max_rounds):
            reply = live_invoke(model, messages)
            provider_tokens += input_tokens_from_usage([reply]) or 0
            calls = getattr(reply, "tool_calls", None) or []
            if not calls:
                break
            messages.append(reply)
            for call in calls:
                chosen = tools.get(call["name"])
                output = chosen.invoke(call["args"]) if chosen else "Tool không tồn tại."
                messages.append(ToolMessage(content=str(output), tool_call_id=call["id"]))
        return (message_text(reply) or "Mình đã cập nhật hồ sơ."), provider_tokens

    def _reply_live(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Một lượt gọi model thật với đủ ba lớp memory: hồ sơ + summary + recent messages.

        Việc trích fact vẫn dùng heuristic (xác định); model chỉ sinh câu trả lời.
        """

        self._learn(user_id, message)
        self.compact_memory.append(thread_id, "user", message)
        context = self.compact_memory.context(thread_id)

        system = LIVE_SYSTEM_PROMPT
        profile = self._active_profile_text(user_id).strip()
        if profile:
            system += "\n\nHồ sơ người dùng (User.md):\n" + profile
        if context["summary"]:
            system += "\n\nTóm tắt hội thoại trước đó:\n" + str(context["summary"])

        recent = list(context["messages"])
        while recent and recent[0]["role"] != "user":  # Anthropic yêu cầu message đầu là của user
            recent.pop(0)
        lc_messages = [("system", system)] + [(m["role"], m["content"]) for m in recent]
        if self.live_tools:
            response, provider_tokens = self._invoke_with_tools(user_id, lc_messages)
        else:
            result = live_invoke(self.langchain_agent, lc_messages)
            response = message_text(result)
            provider_tokens = input_tokens_from_usage([result])

        estimated = estimate_tokens(system) + sum(estimate_tokens(m["content"]) for m in recent)
        prompt_tokens = provider_tokens or estimated
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt_tokens

        self.compact_memory.append(thread_id, "assistant", response)
        self.thread_tokens[thread_id] = (
            self.thread_tokens.get(thread_id, 0) + estimate_tokens(message) + estimate_tokens(response)
        )
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": "live"}

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """Context của một lượt = `User.md` + summary + recent messages (mỗi phần đúng một lần)."""

        profile_tokens = estimate_tokens(self._active_profile_text(user_id))
        return profile_tokens + self.compact_memory.context_tokens(thread_id)

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        """Trả lời từ hồ sơ bền vững; chỉ nêu giá trị hiện tại nên không lộ fact đã bị đính chính."""

        profile = parse_profile(self._active_profile_text(user_id))
        return answer_from_profile(message, profile)

    # -- Bonus B2: memory decay (soft forgetting) ---------------------------------------

    def _meta_path(self, user_id: str):
        return self.profile_store.path_for(user_id).with_name("Meta.json")

    def _load_meta(self, user_id: str) -> dict[str, dict[str, float]]:
        path = self._meta_path(user_id)
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def _touch_meta(self, user_id: str, updates: dict[str, str]) -> None:
        """Ghi `last_seen` và đếm số lần nhắc cho các field vừa được nói tới (chỉ khi bật decay)."""

        if self.decay_half_life_days is None:
            return
        meta = self._load_meta(user_id)
        now = self.now_fn()
        for key in updates:
            meta[key] = {"last_seen": now, "mentions": int(meta.get(key, {}).get("mentions", 0)) + 1}
        path = self._meta_path(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(meta, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    def _active_profile_text(self, user_id: str) -> str:
        """Hồ sơ dùng cho prompt/response. Khi bật decay, field có trọng số dưới `decay_floor` bị ẩn.

        Chỉ ẩn khỏi prompt, không xoá khỏi `User.md`: nhắc lại fact sẽ làm nó sống lại.
        `name` được ghim; field chưa có metadata coi như còn mới.
        """

        raw = self.profile_store.read_text(user_id)
        if self.decay_half_life_days is None:
            return raw
        now = self.now_fn()
        stale = {
            field
            for field, info in self._load_meta(user_id).items()
            if field not in PINNED_FIELDS
            and field_weight(now - info["last_seen"], int(info["mentions"]), self.decay_half_life_days)
            < self.decay_floor
        }
        return drop_profile_fields(raw, stale) if stale else raw

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Wire a live agent with tools and compact middleware.

        High-level design:
        - `build_chat_model(self.config.model)` for the selected provider
        - `InMemorySaver` for short-term thread state
        - tool to read `User.md`
        - tool to write/edit `User.md`
        - dynamic prompt that injects profile memory
        - summarization middleware for long threads
        """

        return build_chat_model(self.config.model)
