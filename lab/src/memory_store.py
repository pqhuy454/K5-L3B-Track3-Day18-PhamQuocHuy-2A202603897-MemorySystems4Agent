from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

# Field cộng dồn (gộp giá trị mới vào cũ); các field còn lại: giá trị mới thay giá trị cũ.
UNION_FIELDS = {"response_style", "interests"}
UNION_SEPARATOR = "; "


# ---------------------------------------------------------------------------
# Estimator
# ---------------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    """Ước lượng token: ceil(số ký tự sau strip / 4); chuỗi rỗng = 0.

    Dùng chung cho mọi agent và benchmark để mọi con số cùng một thước đo.
    """

    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(1, math.ceil(len(stripped) / 4))


# ---------------------------------------------------------------------------
# Persistent profile (User.md)
# ---------------------------------------------------------------------------

_SAFE_ID = re.compile(r"[A-Za-z0-9_.\-]+")
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9_\-]")


@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`: mỗi user một file `<root_dir>/<slug>/User.md`."""

    root_dir: Path

    def __post_init__(self) -> None:
        self.root_dir = Path(self.root_dir)

    def path_for(self, user_id: str) -> Path:
        """ID an toàn dùng nguyên văn; ID lạ được chuẩn hoá + hash để không đụng user khác.

        `..`, dấu `/`, `\\`, `:` đều bị thay nên đường dẫn không thể thoát khỏi `root_dir`.
        """

        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("user_id must be a non-empty string")
        if _SAFE_ID.fullmatch(user_id) and user_id.strip(".") != "":
            slug = user_id
        else:
            digest = hashlib.sha1(user_id.encode("utf-8")).hexdigest()[:8]
            slug = f"{_UNSAFE_CHARS.sub('_', user_id).strip('._') or 'user'}-{digest}"
        path = self.root_dir / slug / "User.md"
        if not path.resolve().is_relative_to(self.root_dir.resolve()):
            raise ValueError(f"unsafe user_id: {user_id!r}")
        return path

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        if not path.exists():
            return ""
        return path.read_bytes().decode("utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Ghi bytes để không bị Windows đổi "\n" thành "\r\n" (file_size phải khớp UTF-8 thật).
        path.write_bytes(content.encode("utf-8"))
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        """Thay đúng lần xuất hiện đầu tiên; False nếu không tìm thấy."""

        if not search_text:
            return False
        content = self.read_text(user_id)
        if search_text not in content:
            return False
        self.write_text(user_id, content.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0


# ---------------------------------------------------------------------------
# Profile text <-> dict helpers
# ---------------------------------------------------------------------------

_PROFILE_LINE = re.compile(r"^- ([a-z_]+):[ \t]*(.*)$")


def parse_profile(text: str) -> dict[str, str]:
    """Đọc các dòng `- field: value` trong User.md; bỏ qua dòng khác."""

    profile: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = _PROFILE_LINE.match(line.rstrip())
        if match and match.group(2).strip():
            profile[match.group(1)] = match.group(2).strip()
    return profile


def _union(existing: str, new: str) -> str:
    items = [x.strip() for x in existing.split(UNION_SEPARATOR) if x.strip()]
    for tag in (x.strip() for x in new.split(UNION_SEPARATOR) if x.strip()):
        if tag in items:
            continue
        if tag == "bullet" and any(t.endswith("bullet") for t in items):
            continue
        if tag.endswith(" bullet") and "bullet" in items:
            items.remove("bullet")
        items.append(tag)
    return UNION_SEPARATOR.join(items)


def apply_profile_updates(text: str, updates: dict[str, str]) -> str:
    """Trả về nội dung User.md mới sau khi áp `updates` (giữ nguyên các dòng không liên quan)."""

    lines = (text or "").splitlines()
    if not "".join(lines).strip():
        lines = ["# User Profile", ""]
    current = parse_profile("\n".join(lines))
    for key, value in updates.items():
        if not value:
            continue
        merged = _union(current.get(key, ""), value) if key in UNION_FIELDS else value
        new_line = f"- {key}: {merged}"
        for idx, line in enumerate(lines):
            match = _PROFILE_LINE.match(line.rstrip())
            if match and match.group(1) == key:
                lines[idx] = new_line
                break
        else:
            lines.append(new_line)
        current[key] = merged
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Fact extraction (heuristic)
# ---------------------------------------------------------------------------

_CLAUSE_SPLIT = re.compile(r"[,;:]")
_RECALL_START = re.compile(r"^(?:bạn\s+)?(?:thử\s+)?(?:hãy\s+)?(?:nhắc|nhớ)\s+lại", re.IGNORECASE)
_ASKING = re.compile(r"(?<!\w)là\s+gì(?!\w)", re.IGNORECASE)
_QUESTION_WORDS = {"gì", "ai", "đâu", "nào"}

_NAME_RE = re.compile(
    r"(?:(?:mình|tôi)\s+tên(?:\s+là)?|tên\s+(?:của\s+)?(?:mình|tôi)\s+là)\s+"
    r"([^,.;!?]+?)(?=\s+(?:và|nhưng|hiện|đang|ở|còn|chứ)(?!\w)|[,.;!?]|$)",
    re.IGNORECASE,
)

# Cụm viết hoa (tên riêng): dùng cho tên người ("Tôi là Minh Khoa") và địa danh ngoài KNOWN_LOCATIONS.
_UPPER = "A-ZÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ"
_CAP_NAME = rf"[{_UPPER}][\w'’\-]*(?:\s+[{_UPPER}][\w'’\-]*){{0,3}}"
_NAME_CAP_RE = re.compile(
    r"(?:(?<!\w)(?:[Mm]ình|[Tt]ôi)\s+là|(?:[Gg]ọi|[Kk]êu)\s+(?:mình|tôi)\s+là|[Mm]y\s+name\s+is)\s+"
    rf"({_CAP_NAME})"
)
_GENERIC_PLACE_RE = re.compile(
    r"(?<!\w)(?i:ở\s+tại|ở|sống\s+tại|chuyển\s+(?:sang|về|đến|tới|qua)|dọn\s+(?:sang|về)"
    r"|định\s+cư(?:\s+(?:ở|tại))?|làm\s+việc\s+tại)\s+"
    rf"({_CAP_NAME})"
)

_RESIDENCE_CUE = re.compile(
    r"(?<!\w)(?:ở|sống|chuyển\s+(?:sang|về|đến|tới|qua)|dọn\s+(?:sang|về)|định\s+cư|làm\s+việc\s+tại)(?!\w)",
    re.IGNORECASE,
)
_NEGATION = re.compile(r"(?<!\w)(?:không|chẳng|chưa|đừng|cũ|trước\s+đây|từng)(?!\w)", re.IGNORECASE)
_LOCATION_NOISE = re.compile(r"họp|công\s+tác|du\s+lịch|đi\s+chơi|đùa|chỉ\s+là|bay\s+ra", re.IGNORECASE)

_ROLE_WORDS = (
    "engineer|developer|scientist|analyst|designer|manager|architect|researcher|devops|tester|"
    "founder|freelancer|intern|consultant|specialist|"
    "kỹ\\s+sư|lập\\s+trình\\s+viên"
)
_ROLE_RE = re.compile(
    r"(?<!\w)(?:làm|chuyển\s+sang|chuyển\s+qua|giữ\s+vai\s+trò|là)\s+(?:(?:một|là)\s+)?"
    rf"((?:[\w\-.+#]+\s+){{0,2}}?(?:{_ROLE_WORDS}))(?!\w)",
    re.IGNORECASE,
)
# Nghề tiếng Việt: chỉ nhận khi có cue rõ ("làm", "nghề ... là", "mình là", "chuyển sang") để không bắt
# nhầm câu như "đây là phần sinh viên học được".
_VN_ROLES = (
    r"bác\s+sĩ|dược\s+sĩ|y\s+tá|giáo\s+viên|giảng\s+viên|sinh\s+viên|luật\s+sư|kế\s+toán|họa\s+sĩ|đầu\s+bếp"
    r"|nhà\s+báo|nhà\s+nghiên\s+cứu|nhà\s+thiết\s+kế|lập\s+trình\s+viên"
    r"|kỹ\s+sư(?:\s+(?:phần\s+mềm|dữ\s+liệu|xây\s+dựng|cơ\s+khí|điện|hệ\s+thống))?"
    r"|nhân\s+viên(?:\s+(?:văn\s+phòng|ngân\s+hàng|kinh\s+doanh|bán\s+hàng))?"
)
_VN_ROLE_RE = re.compile(
    r"(?<!\w)(?:(?:mình|tôi)\s+(?:hiện\s+)?(?:đang\s+)?là|làm(?:\s+nghề)?"
    r"|nghề(?:\s+nghiệp)?(?:\s+của\s+(?:mình|tôi)|\s+hiện\s+tại)?(?:\s+vẫn)?\s+là"
    r"|chuyển\s+(?:sang|qua)(?:\s+nghề)?|giữ\s+vai\s+trò)\s+(?:một\s+)?"
    rf"({_VN_ROLES})(?!\w)",
    re.IGNORECASE,
)
_ROLE_NOISE = re.compile(r"đùa|chỉ\s+là|giả\s+sử|ví\s+dụ|nếu", re.IGNORECASE)

_STYLE_CUE = re.compile(
    r"trả\s+lời|giải\s+thích|style|phong\s+cách|trình\s+bày|câu\s+trả\s+lời|bullet", re.IGNORECASE
)
_INTEREST_CUE = re.compile(
    r"(?<!\w)(?:thích|quan\s+tâm|đam\s+mê|học|ôn|nghiên\s+cứu)(?!\w)", re.IGNORECASE
)
_INTEREST_RE = re.compile(
    r"(?<!\w)(?:AI ứng dụng|AI agent|Python|python|MLOps|RAG|JavaScript|TypeScript|Java|Rust|Golang|SQL"
    r"|Docker|Kubernetes|DevOps|NLP|LLM|(?i:machine learning|deep learning|data science)|AI)(?!\w)"
)

_END = r"(?=\s+(?:và|nhưng|như|vì)(?!\w)|[,.;!?]|$)"
_DRINK_RES = (
    re.compile(r"đồ\s+uống(?:\s+yêu\s+thích)?(?:\s+của\s+mình)?\s+là\s+([^,.;!?]+?)" + _END, re.IGNORECASE),
    # "uống" là động từ (không phải danh từ "đồ uống"); bỏ qua "đồ uống và ..." / "uống yêu thích".
    re.compile(r"(?<!đồ\s)(?<!\w)uống\s+(?!(?:và|yêu)(?!\w))([^,.;!?]+?)" + _END, re.IGNORECASE),
)
_FOOD_RE = re.compile(r"món\s+ăn(?:\s+yêu\s+thích)?(?:\s+của\s+mình)?\s+là\s+([^,.;!?]+?)" + _END, re.IGNORECASE)
_PET_RE = re.compile(r"(?<!\w)nuôi\s+(?:một\s+|1\s+)?(?:bé\s+|con\s+)?([^,.;!?]+?)(?=[,.;!?]|$)", re.IGNORECASE)
_PET_HAVE_RE = re.compile(
    r"(?<!\w)có\s+(?:một\s+|1\s+)?(?:bé\s+|con\s+)"
    r"((?:chó|mèo|cún|thỏ|vẹt|hamster|corgi|poodle|husky|golden)(?!\w)[^,.;!?]*?)(?=[,.;!?]|$)",
    re.IGNORECASE,
)
_FOOD_LIKE_RE = re.compile(r"(?<!\w)(?:thích|hay)\s+ăn\s+([^,.;!?]+?)" + _END, re.IGNORECASE)


def _valid_value(value: str | None) -> str:
    value = (value or "").strip(" \"'“”")
    if not value or len(value) > 60 or value.casefold() in _QUESTION_WORDS:
        return ""
    return value


def _is_question_or_request(sentence: str) -> bool:
    return "?" in sentence or bool(_RECALL_START.match(sentence)) or bool(_ASKING.search(sentence))


_NON_NAME_WORDS = {
    w.casefold()
    for w in ("Python", "AI", "MLOps", "RAG", "NASA", "Java", "JavaScript", "TypeScript", "Docker", "Kubernetes",
              "DevOps", "NLP", "LLM", "SQL", "Rust")
}


def _is_not_a_name_or_place(candidate: str) -> bool:
    """Cụm viết hoa nhưng là công nghệ/chức danh, không phải tên người hay địa danh."""

    return candidate.casefold() in _NON_NAME_WORDS or bool(re.search(_ROLE_WORDS, candidate, re.IGNORECASE))


def _extract_name(sentence: str) -> str:
    match = _NAME_RE.search(sentence)
    if match:
        return _valid_value(match.group(1))
    # Cách nói khác: "Tôi là Minh Khoa", "Gọi mình là Bảo", "My name is An".
    for match in _NAME_CAP_RE.finditer(sentence):
        candidate = match.group(1).strip()
        if _is_not_a_name_or_place(candidate) or find_known_locations(candidate):
            continue
        # "Mình là MLOps engineer": cụm viết hoa đứng ngay trước chức danh thì đó là nghề, không phải tên.
        if re.search(rf"(?<!\w){re.escape(candidate)}(?:\s+\w+)?\s+(?:{_ROLE_WORDS})(?!\w)", sentence, re.IGNORECASE):
            continue
        value = _valid_value(candidate)
        if value:
            return value
    return ""


def _extract_location(clauses: list[str]) -> str:
    """Nơi ở = địa danh đứng sau từ chỉ cư trú (ở/sống/chuyển sang), không bị phủ định
    (`không còn ở X`) và không nằm trong mệnh đề nhiễu (họp, công tác...). Lấy địa danh cuối cùng."""

    result = ""
    for clause in clauses:
        if _LOCATION_NOISE.search(clause):
            continue
        candidates = find_known_locations(clause)
        if not candidates:
            # Địa danh ngoài KNOWN_LOCATIONS: lấy cụm viết hoa ngay sau từ chỉ cư trú ("sống ở Quảng Bình").
            candidates = [
                (m.group(1).strip(), m.start(1))
                for m in _GENERIC_PLACE_RE.finditer(clause)
                if not _is_not_a_name_or_place(m.group(1).strip())
            ]
        previous_end = 0
        for name, position in candidates:
            segment = clause[previous_end:position]
            previous_end = position + len(name)
            if _RESIDENCE_CUE.search(segment) and not _NEGATION.search(segment):
                result = name
    return result


def _extract_profession(clauses: list[str]) -> str:
    result = ""
    for clause in clauses:
        if _ROLE_NOISE.search(clause):
            continue
        matches = sorted(
            (m.start(), m.end(), m.group(1)) for rx in (_ROLE_RE, _VN_ROLE_RE) for m in rx.finditer(clause)
        )
        previous_end = 0
        for start, end, value in matches:
            segment = clause[previous_end:start]
            previous_end = max(previous_end, end)
            if not _NEGATION.search(segment):
                result = value.strip()
    return result


def _extract_style(sentence: str) -> str:
    if not _STYLE_CUE.search(sentence):
        return ""
    tags: list[str] = []
    if re.search(r"ngắn\s+gọn|(?<!\w)ngắn(?!\w)|(?<!\w)gọn(?!\w)", sentence, re.IGNORECASE):
        tags.append("ngắn gọn")
    bullet = re.search(r"(\d+)\s*bullet", sentence, re.IGNORECASE)
    if bullet:
        tags.append(f"{bullet.group(1)} bullet")
    elif re.search(r"bullet", sentence, re.IGNORECASE):
        tags.append("bullet")
    example = re.search(r"ví\s+dụ\s+(thực\s+chiến|thực\s+tế)", sentence, re.IGNORECASE)
    if example:
        tags.append("ví dụ " + re.sub(r"\s+", " ", example.group(1).lower()))
    if re.search(r"trade-?off", sentence, re.IGNORECASE):
        tags.append("trade-off")
    if re.search(r"cấu\s+trúc", sentence, re.IGNORECASE):
        tags.append("có cấu trúc")
    return UNION_SEPARATOR.join(tags)


def _extract_interests(sentence: str) -> str:
    if not _INTEREST_CUE.search(sentence):
        return ""
    found: list[str] = []
    for match in _INTEREST_RE.finditer(sentence):
        if match.group(0) not in found:
            found.append(match.group(0))
    return UNION_SEPARATOR.join(found)


def _first_group(patterns, sentence: str) -> str:
    for pattern in patterns:
        for match in pattern.finditer(sentence):
            if re.search(r"(?<!\w)không\s+(?:còn\s+)?$", sentence[: match.start()], re.IGNORECASE):
                continue
            value = _valid_value(match.group(1))
            if value:
                return value
    return ""


def extract_profile_updates(message: str) -> dict[str, str]:
    """Trích fact ổn định từ câu khẳng định của người dùng.

    - Bỏ câu hỏi (`?`), câu yêu cầu nhắc lại và câu dạng "... là gì".
    - Nơi ở / nghề: bỏ giá trị bị phủ định ("không còn ở X"), nhiễu (họp, câu đùa) và lấy
      giá trị xuất hiện cuối cùng => correction thay fact cũ.
    - style / interests: gộp nhiều lượt (xem `apply_profile_updates`).
    """

    updates: dict[str, str] = {}

    def put(key: str, value: str) -> None:
        if not value:
            return
        updates[key] = _union(updates.get(key, ""), value) if key in UNION_FIELDS else value

    for sentence in split_sentences(message):
        if _is_question_or_request(sentence):
            continue
        clauses = [normalize_text(c) for c in _CLAUSE_SPLIT.split(sentence) if c.strip()]
        put("name", _extract_name(sentence))
        put("location", _extract_location(clauses))
        put("profession", _extract_profession(clauses))
        put("response_style", _extract_style(sentence))
        put("interests", _extract_interests(sentence))
        put("favorite_drink", _first_group(_DRINK_RES, sentence))
        put("favorite_food", _first_group((_FOOD_RE, _FOOD_LIKE_RE), sentence))
        put("pet", _first_group((_PET_RE, _PET_HAVE_RE), sentence))
    return updates


# ---------------------------------------------------------------------------
# Summary + compact memory
# ---------------------------------------------------------------------------

SUMMARY_FACT_CHARS = 200
SUMMARY_NOTE_CHARS = 80
SUMMARY_MIN_CONFIDENCE = 0.7  # câu ngập ngừng không được đưa vào phần Fact của summary
_SUMMARY_FACT_LINE = re.compile(r"^Fact\[([a-z_]+)\]: (.*)$")


def _truncate(text: str, limit: int) -> str:
    text = normalize_text(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Tóm tắt heuristic các message cũ thành các dòng `Fact[field]: value` và `Note: ...`.

    - `Fact[field]`: trạng thái fact ổn định của user, mỗi field đúng một dòng. Fact mới ghi đè fact cũ
      cùng field (correction) nên summary không giữ giá trị đã hết hiệu lực; style/interests cộng dồn.
      Chỉ các câu có confidence >= `SUMMARY_MIN_CONFIDENCE` được tính.
    - `Note`: 1 dòng ngắn cho mỗi message user (câu đầu không mang fact chắc chắn, vì fact đã nằm ở
      `Fact[...]`), chỉ giữ `max_items` dòng gần nhất.
    - Một message có role `summary` mang summary của lần compact trước: các dòng cũ được kế thừa.
    """

    facts: dict[str, str] = {}
    notes: list[str] = []

    for message in messages:
        role, content = message.get("role"), message.get("content", "")
        if role == "summary":
            for line in content.splitlines():
                fact_line = _SUMMARY_FACT_LINE.match(line)
                if fact_line:
                    facts[fact_line.group(1)] = fact_line.group(2)
                elif line.startswith("Note: "):
                    notes.append(line[6:])
            continue
        if role != "user":
            continue
        gist = ""
        for sentence in split_sentences(content):
            updates = extract_profile_updates(sentence)
            if updates and sentence_confidence(sentence) >= SUMMARY_MIN_CONFIDENCE:
                for key, value in updates.items():
                    facts[key] = _union(facts.get(key, ""), value) if key in UNION_FIELDS else value
            elif not gist:
                gist = sentence  # câu đầu không mang fact chắc chắn: giữ lại làm ngữ cảnh
        if gist:
            notes.append(_truncate(gist, SUMMARY_NOTE_CHARS))

    deduped_notes: list[str] = []
    for note in notes:
        if not deduped_notes or deduped_notes[-1] != note:
            deduped_notes.append(note)
    lines = [f"Fact[{key}]: {_truncate(value, SUMMARY_FACT_CHARS)}" for key, value in facts.items()]
    lines += [f"Note: {n}" for n in deduped_notes[-max_items:]]
    return "\n".join(lines)


@dataclass
class CompactMemoryManager:
    """Compact memory cho thread dài.

    - Giữ `keep_messages` message gần nhất nguyên văn.
    - Khi (summary + messages) vượt `threshold_tokens` và còn message cũ hơn recent,
      nén phần cũ vào summary (kế thừa summary trước) và tăng counter của thread đó.
    """

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self.state.setdefault(thread_id, {"messages": [], "summary": "", "compactions": 0})
        thread["messages"].append({"role": role, "content": content})
        self._maybe_compact(thread)

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if thread is None:
            return {"messages": [], "summary": "", "compactions": 0}
        return {
            "messages": [dict(m) for m in thread["messages"]],
            "summary": thread["summary"],
            "compactions": thread["compactions"],
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        return int(thread["compactions"]) if thread else 0

    def context_tokens(self, thread_id: str) -> int:
        """Token của summary + recent messages (không gồm profile)."""

        thread = self.state.get(thread_id)
        if not thread:
            return 0
        return estimate_tokens(str(thread["summary"])) + sum(
            estimate_tokens(m["content"]) for m in thread["messages"]
        )

    def _maybe_compact(self, thread: dict[str, object]) -> None:
        messages = thread["messages"]
        keep = max(self.keep_messages, 0)
        if len(messages) <= keep:
            return
        total = estimate_tokens(str(thread["summary"])) + sum(estimate_tokens(m["content"]) for m in messages)
        if total <= self.threshold_tokens:
            return
        old = messages[: len(messages) - keep]
        recent = messages[len(messages) - keep :]
        previous = str(thread["summary"])
        source = ([{"role": "summary", "content": previous}] if previous else []) + old
        thread["summary"] = summarize_messages(source)
        thread["messages"] = recent
        thread["compactions"] = int(thread["compactions"]) + 1


# ---------------------------------------------------------------------------
# Offline answer builder (dùng chung Baseline + Advanced)
# ---------------------------------------------------------------------------

_RECALL_REQUEST = re.compile(r"nhắc\s+lại|nhớ\s+lại|tóm\s+tắt|cho\s+mình\s+biết", re.IGNORECASE)
_TOPICS = (
    ("name", re.compile(r"(?<!\w)tên(?!\w)|là\s+ai", re.IGNORECASE)),
    ("location", re.compile(r"nơi\s+ở|(?<!\w)ở(?!\w)|(?<!\w)sống(?!\w)", re.IGNORECASE)),
    ("profession", re.compile(r"nghề|làm\s+gì|công\s+việc", re.IGNORECASE)),
    (
        "response_style",
        re.compile(r"style|phong\s+cách|(?:kiểu|cách)\s+trả\s+lời|trả\s+lời\s+(?:như|kiểu)", re.IGNORECASE),
    ),
    ("favorite_drink", re.compile(r"đồ\s+uống|(?<!\w)uống(?!\w)", re.IGNORECASE)),
    ("favorite_food", re.compile(r"món\s+ăn", re.IGNORECASE)),
    ("pet", re.compile(r"nuôi|thú\s+cưng|con\s+gì", re.IGNORECASE)),
    ("interests", re.compile(r"quan\s+tâm|sở\s+thích", re.IGNORECASE)),
)


def answer_from_profile(message: str, profile: dict[str, str]) -> str:
    """Trả lời xác định (offline) dựa trên `profile` (dict field -> value).

    - Câu khẳng định (không phải câu hỏi/yêu cầu nhắc lại): chỉ xác nhận đã ghi nhận.
    - Câu hỏi: nêu giá trị HIỆN TẠI của các field được hỏi, không nhắc giá trị cũ.
    - Field chưa có thông tin: ghi "chưa có thông tin" (không bịa).
    """

    if "?" not in message and not _RECALL_REQUEST.search(message):
        return "Mình đã ghi nhận."
    fields = [key for key, pattern in _TOPICS if pattern.search(message)]
    if not fields:
        fields = [key for key in PROFILE_FIELDS if key in profile]
    if not fields:
        return "Mình chưa có thông tin phù hợp."
    parts = [f"{PROFILE_FIELDS[key]}: {profile.get(key) or 'chưa có thông tin'}" for key in fields]
    return "; ".join(parts) + "."


# ---------------------------------------------------------------------------
# Bonus B1: confidence của từng fact
# ---------------------------------------------------------------------------

CONFIDENCE_DEFAULT = 0.9      # câu khẳng định bình thường
CONFIDENCE_HEDGED = 0.5       # câu có từ ngập ngừng: "hình như", "có lẽ"...
CONFIDENCE_CORRECTION = 0.95  # người dùng chủ động đính chính

_HEDGE = re.compile(
    r"(?<!\w)(?:chắc là|hình như|có lẽ|đoán là|nghe nói|không chắc|tạm thời)(?!\w)", re.IGNORECASE
)
_EXPLICIT_CORRECTION = re.compile(r"đính\s+chính|chính\s+xác\s+là|cập\s+nhật", re.IGNORECASE)


def sentence_confidence(sentence: str) -> float:
    """Độ tin cậy của fact rút ra từ một câu: ngập ngừng < khẳng định < đính chính rõ ràng."""

    if _HEDGE.search(sentence):
        return CONFIDENCE_HEDGED
    if _EXPLICIT_CORRECTION.search(sentence):
        return CONFIDENCE_CORRECTION
    return CONFIDENCE_DEFAULT


def extract_scored_updates(message: str) -> dict[str, tuple[str, float]]:
    """Như `extract_profile_updates` nhưng trả `field -> (value, confidence)`.

    Confidence tính theo từng câu. Field cộng dồn (style/interests) lấy confidence cao nhất.
    """

    scored: dict[str, tuple[str, float]] = {}
    for sentence in split_sentences(message):
        facts = extract_profile_updates(sentence)
        if not facts:
            continue
        confidence = sentence_confidence(sentence)
        for key, value in facts.items():
            if key in UNION_FIELDS and key in scored:
                old_value, old_conf = scored[key]
                scored[key] = (_union(old_value, value), max(old_conf, confidence))
            else:
                scored[key] = (value, confidence)
    return scored


# ---------------------------------------------------------------------------
# Bonus B2: memory decay
# ---------------------------------------------------------------------------

# Field không bao giờ decay: tên gần như không đổi nên quên nó là lỗi, không phải tiết kiệm.
PINNED_FIELDS = {"name"}
SECONDS_PER_DAY = 86400.0


def field_weight(age_seconds: float, mentions: int, half_life_days: float) -> float:
    """Trọng số của một field theo thời gian và tần suất: 0.5 ** (tuổi / (half_life * số lần nhắc)).

    Nhắc càng nhiều lần thì chu kỳ bán rã càng dài (fact được củng cố quên chậm hơn).
    """

    age_days = max(age_seconds, 0.0) / SECONDS_PER_DAY
    effective_half_life = half_life_days * max(mentions, 1)
    return 0.5 ** (age_days / effective_half_life)


def drop_profile_fields(text: str, fields: set[str]) -> str:
    """Bỏ các dòng `- field: value` của `fields` khỏi nội dung hồ sơ (không sửa file gốc)."""

    kept = []
    for line in (text or "").splitlines():
        match = _PROFILE_LINE.match(line.rstrip())
        if match and match.group(1) in fields:
            continue
        kept.append(line)
    return "\n".join(kept) + ("\n" if kept else "")
