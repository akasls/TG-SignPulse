"""Telegram URL, bot deep-link, and group/channel invite link parsing utilities."""

from __future__ import annotations

import random
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence
from urllib.parse import parse_qs, urlparse

_NON_JOINABLE_PATHS = {
    "share",
    "addstickers",
    "addemoji",
    "addtheme",
    "setlanguage",
    "proxy",
    "socks",
    "iv",
    "c",
    "s",
    "bg",
    "login",
    "contact",
    "confirmphone",
    "addlist",
    "boost",
    "giftcode",
    "invoice",
    "nft",
    "m",
    "k",
    "a",
}

_TG_HOSTS = {
    "t.me",
    "www.t.me",
    "telegram.me",
    "www.telegram.me",
    "telegram.dog",
    "www.telegram.dog",
}

_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
_URL_SCAN_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/[^\s<>\"'()\[\]{}]+|tg://[^\s<>\"'()\[\]{}]+",
    re.IGNORECASE,
)
_MENTION_SCAN_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z][A-Za-z0-9_]{3,31})\b")


@dataclass(frozen=True)
class ParsedBotTarget:
    """Parsed bot or chat target from URL, @username, or numeric chat_id."""

    raw: str
    username: Optional[str] = None
    chat_id: Optional[int] = None
    start_param: Optional[str] = None

    @property
    def peer(self) -> int | str:
        if self.chat_id is not None:
            return self.chat_id
        if self.username:
            return self.username
        raise ValueError(f"无法解析目标: {self.raw}")

    @property
    def display(self) -> str:
        if self.username:
            return f"@{self.username}"
        return str(self.chat_id)


@dataclass(frozen=True)
class ParsedJoinTarget:
    """Parsed Telegram group/channel join target (invite link or public username)."""

    target: str
    display: str
    is_invite: bool
    username: Optional[str] = None

    @property
    def dedupe_key(self) -> str:
        if self.is_invite:
            return f"invite:{self.target}"
        return f"user:{(self.username or self.target).lower()}"


def _strip_trailing_punctuation(value: str) -> str:
    return value.strip().rstrip(".,;:!?。，；：！？)）】]\"'")


def _normalize_url(raw: str) -> str:
    text = _strip_trailing_punctuation(raw)
    if re.match(r"^(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/", text, re.IGNORECASE):
        return f"https://{text}"
    return text


def parse_bot_url(raw: str) -> ParsedBotTarget:
    """
    Parse a Telegram bot/chat target from:
    - https://t.me/my_bot?start=ref123
    - t.me/my_bot
    - tg://resolve?domain=my_bot&start=ref123
    - @my_bot
    - my_bot
    - -1001234567890 / 123456789
    """
    text = _strip_trailing_punctuation(str(raw or ""))
    if not text:
        raise ValueError("机器人链接或用户名不能为空")

    # Numeric chat id
    if re.fullmatch(r"-?\d+", text):
        return ParsedBotTarget(raw=raw, chat_id=int(text))

    # Direct @username or plain username
    if text.startswith("@"):
        candidate = text[1:].strip()
        if _USERNAME_RE.match(candidate):
            return ParsedBotTarget(raw=raw, username=candidate)
        raise ValueError(f"无效的 Telegram 用户名: {text}")

    normalized = _normalize_url(text)
    parsed = urlparse(normalized)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.netloc or "").lower()

    if scheme == "tg":
        action = host or parsed.path.lstrip("/").lower()
        qs = parse_qs(parsed.query)
        if action == "resolve":
            domain = (qs.get("domain") or [""])[0].strip().lstrip("@")
            start_param = (
                (qs.get("start") or [None])[0]
                or (qs.get("startgroup") or [None])[0]
                or (qs.get("startapp") or [None])[0]
            )
            if domain and _USERNAME_RE.match(domain):
                return ParsedBotTarget(
                    raw=raw,
                    username=domain,
                    start_param=start_param.strip() if start_param else None,
                )
        raise ValueError(f"不支持的 Telegram 机器人链接: {text}")

    if scheme in ("http", "https") and host in _TG_HOSTS:
        segments = [seg for seg in parsed.path.split("/") if seg]
        if not segments:
            raise ValueError(f"链接缺少机器人用户名: {text}")
        first = segments[0].lstrip("@")
        if first.startswith("+") or first.lower() in _NON_JOINABLE_PATHS or first.lower() == "joinchat":
            raise ValueError(f"该链接不是机器人链接: {text}")
        if not _USERNAME_RE.match(first):
            raise ValueError(f"无效的机器人用户名: {first}")
        qs = parse_qs(parsed.query)
        start_param = (
            (qs.get("start") or [None])[0]
            or (qs.get("startgroup") or [None])[0]
            or (qs.get("startapp") or [None])[0]
        )
        return ParsedBotTarget(
            raw=raw,
            username=first,
            start_param=start_param.strip() if start_param else None,
        )

    if _USERNAME_RE.match(text):
        return ParsedBotTarget(raw=raw, username=text)

    raise ValueError(f"无法识别的机器人链接或目标: {text}")


def parse_join_target(
    raw: str,
    *,
    allow_plain_username: bool = True,
    exclude_usernames: Optional[Iterable[str]] = None,
    skip_bot_links: bool = True,
) -> Optional[ParsedJoinTarget]:
    """
    Parse a Telegram group/channel join target from an invite link, t.me URL, tg:// URI, or @username.
    Returns None if the input is not a joinable group/channel target.
    """
    text = _strip_trailing_punctuation(str(raw or ""))
    if not text:
        return None

    excluded = {u.strip().lstrip("@").lower() for u in (exclude_usernames or []) if u and u.strip()}

    # Direct @username
    if text.startswith("@"):
        username = text[1:].strip()
        if not _USERNAME_RE.match(username):
            return None
        if username.lower() in excluded:
            return None
        return ParsedJoinTarget(
            target=username,
            display=f"@{username}",
            is_invite=False,
            username=username,
        )

    normalized = _normalize_url(text)
    parsed = urlparse(normalized)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.netloc or "").lower()

    if scheme == "tg":
        action = host or parsed.path.lstrip("/").lower()
        qs = parse_qs(parsed.query)
        if action == "join":
            invite = (qs.get("invite") or [""])[0].strip()
            if invite:
                invite_url = f"https://t.me/+{invite}"
                return ParsedJoinTarget(
                    target=invite_url,
                    display=invite_url,
                    is_invite=True,
                )
            return None
        if action == "resolve":
            if skip_bot_links and (qs.get("start") or qs.get("startapp") or qs.get("startgroup")):
                return None
            domain = (qs.get("domain") or [""])[0].strip().lstrip("@")
            if domain and _USERNAME_RE.match(domain) and domain.lower() not in excluded:
                return ParsedJoinTarget(
                    target=domain,
                    display=f"@{domain}",
                    is_invite=False,
                    username=domain,
                )
        return None

    if scheme in ("http", "https") and host in _TG_HOSTS:
        qs = parse_qs(parsed.query)
        if skip_bot_links and (qs.get("start") or qs.get("startapp") or qs.get("startgroup")):
            return None

        segments = [seg for seg in parsed.path.split("/") if seg]
        if not segments:
            return None

        first = segments[0]
        # Private invite link: t.me/+HASH
        if first.startswith("+") and len(first) > 2:
            invite_hash = first[1:]
            invite_url = f"https://t.me/+{invite_hash}"
            return ParsedJoinTarget(
                target=invite_url,
                display=invite_url,
                is_invite=True,
            )

        # Legacy invite link: t.me/joinchat/HASH
        if first.lower() == "joinchat" and len(segments) >= 2 and segments[1]:
            invite_url = f"https://t.me/joinchat/{segments[1]}"
            return ParsedJoinTarget(
                target=invite_url,
                display=invite_url,
                is_invite=True,
            )

        if first.lower() in _NON_JOINABLE_PATHS:
            return None

        username = first.lstrip("@")
        if not _USERNAME_RE.match(username):
            return None
        if username.lower() in excluded:
            return None
        return ParsedJoinTarget(
            target=username,
            display=f"@{username}",
            is_invite=False,
            username=username,
        )

    if allow_plain_username and _USERNAME_RE.match(text):
        if text.lower() in excluded:
            return None
        return ParsedJoinTarget(
            target=text,
            display=f"@{text}",
            is_invite=False,
            username=text,
        )

    return None


def parse_join_targets_text(
    raw_text: str,
    *,
    exclude_usernames: Optional[Iterable[str]] = None,
) -> List[ParsedJoinTarget]:
    """Parse multiple newline/comma/whitespace-separated join targets."""
    if not raw_text:
        return []

    tokens = re.split(r"[\r\n,，;；\s]+", str(raw_text).strip())
    results: List[ParsedJoinTarget] = []
    seen: set[str] = set()
    for token in tokens:
        if not token:
            continue
        parsed = parse_join_target(
            token,
            allow_plain_username=True,
            exclude_usernames=exclude_usernames,
            skip_bot_links=False,
        )
        if parsed and parsed.dedupe_key not in seen:
            seen.add(parsed.dedupe_key)
            results.append(parsed)
    return results


def _iter_entity_urls_and_mentions(message: Any) -> List[str]:
    candidates: List[str] = []
    for text_attr, entities_attr in (("text", "entities"), ("caption", "caption_entities")):
        content = getattr(message, text_attr, None) or ""
        entities = getattr(message, entities_attr, None) or []
        for ent in entities:
            url = getattr(ent, "url", None)
            if isinstance(url, str) and url.strip():
                candidates.append(url.strip())
                continue
            ent_type = str(getattr(ent, "type", "") or "").lower()
            offset = getattr(ent, "offset", None)
            length = getattr(ent, "length", None)
            if (
                isinstance(content, str)
                and isinstance(offset, int)
                and isinstance(length, int)
                and offset >= 0
                and length > 0
                and ("url" in ent_type or "mention" in ent_type)
            ):
                # Telegram MessageEntity offset/length are measured in UTF-16 code units
                utf16 = content.encode("utf-16-le")
                snippet = (
                    utf16[offset * 2 : (offset + length) * 2]
                    .decode("utf-16-le", errors="ignore")
                    .strip()
                )
                if snippet:
                    candidates.append(snippet)
    return candidates


def extract_join_targets_from_message(
    message: Any,
    *,
    exclude_usernames: Optional[Iterable[str]] = None,
    skip_bot_usernames: bool = True,
) -> List[ParsedJoinTarget]:
    """
    Extract all joinable group/channel links and @mentions from a Telegram message:
    1. Inline keyboard URL buttons (highest priority - most bots put required channel links here)
    2. Message text_link / url / mention entities
    3. Regex scan of text and caption
    """
    if message is None:
        return []

    raw_candidates: List[tuple[str, bool]] = []  # (raw_value, from_mention_only)

    # 1. Inline keyboard URL buttons
    reply_markup = getattr(message, "reply_markup", None)
    inline_keyboard = getattr(reply_markup, "inline_keyboard", None) or []
    for row in inline_keyboard:
        for btn in row or []:
            btn_url = getattr(btn, "url", None)
            if isinstance(btn_url, str) and btn_url.strip():
                raw_candidates.append((btn_url.strip(), False))

    # 2. Entities
    for item in _iter_entity_urls_and_mentions(message):
        raw_candidates.append((item, item.startswith("@")))

    # 3. Text & caption regex scan
    for text_attr in ("text", "caption"):
        content = getattr(message, text_attr, None)
        if not isinstance(content, str) or not content.strip():
            continue
        for match in _URL_SCAN_RE.finditer(content):
            raw_candidates.append((match.group(0), False))
        for match in _MENTION_SCAN_RE.finditer(content):
            raw_candidates.append((f"@{match.group(1)}", True))

    results: List[ParsedJoinTarget] = []
    seen: set[str] = set()
    for raw_val, from_mention in raw_candidates:
        parsed = parse_join_target(
            raw_val,
            allow_plain_username=False,
            exclude_usernames=exclude_usernames,
            skip_bot_links=True,
        )
        if not parsed:
            continue
        if (
            skip_bot_usernames
            and not parsed.is_invite
            and parsed.username
            and parsed.username.lower().endswith("bot")
            and from_mention
        ):
            continue
        if parsed.dedupe_key not in seen:
            seen.add(parsed.dedupe_key)
            results.append(parsed)

    return results


def clean_text_for_match(text: str) -> str:
    """Normalize text for resilient button matching (strips emojis, punctuation, spaces)."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    return "".join(
        ch
        for ch in text.lower()
        if not unicodedata.category(ch).startswith(("P", "S", "Z", "C"))
    )


def button_text_matches(target_text: str, button_text: str) -> bool:
    """Check whether a button label matches the user-specified keyword."""
    cleaned_target = clean_text_for_match(target_text)
    cleaned_button = clean_text_for_match(button_text)
    if not cleaned_target or not cleaned_button:
        return False
    if cleaned_target == cleaned_button or cleaned_target in cleaned_button:
        return True
    return len(cleaned_button) >= 2 and cleaned_button in cleaned_target


def parse_delay_seconds(raw: Any, default: float = 0.0, *, maximum: float = 300.0) -> float:
    """Parse a fixed delay ('2') or random range ('1-3') into seconds."""
    if raw is None:
        return max(0.0, min(float(default), maximum))
    text = str(raw).strip()
    if not text:
        return max(0.0, min(float(default), maximum))
    try:
        if "-" in text:
            start_s, end_s = text.split("-", 1)
            start = float(start_s.strip())
            end = float(end_s.strip())
            if end < start:
                start, end = end, start
            val = random.uniform(max(0.0, start), max(0.0, end))
        else:
            val = float(text)
        return max(0.0, min(val, maximum))
    except (TypeError, ValueError):
        return max(0.0, min(float(default), maximum))


_MATH_EXPR_RE = re.compile(
    r"(?<!\d)(-?\d{1,4})\s*([+\-×xX*÷/加减乘除])\s*(-?\d{1,4})(?:\s*([+\-×xX*÷/加减乘除])\s*(-?\d{1,4}))?(?!\d)"
)

_VERIFICATION_TEXT_CUES = (
    "验证",
    "校验",
    "人机",
    "机器人",
    "禁言",
    "解禁",
    "验证码",
    "点击下方",
    "点击按钮",
    "请选择",
    "请计算",
    "请回答",
    "请输入",
    "请回复",
    "图中",
    "算式",
    "等于",
    "入群",
    "加群",
    "新成员",
    "verify",
    "verification",
    "captcha",
    "human",
    "not a bot",
    "not a robot",
    "unmute",
    "muted",
    "solve",
    "click the button",
)

_DIRECT_VERIFY_BUTTON_KEYWORDS = (
    "我不是机器人",
    "不是机器人",
    "我是人类",
    "真人验证",
    "点我验证",
    "点击验证",
    "开始验证",
    "通过验证",
    "完成验证",
    "立即验证",
    "验证",
    "同意群规",
    "同意并加入",
    "同意",
    "确认",
    "解禁",
    "i am human",
    "im human",
    "not a robot",
    "not a bot",
    "human",
    "verify me",
    "verify",
    "unmute",
    "confirm",
    "accept",
    "click to verify",
)


def _apply_math_op(left: int, op: str, right: int) -> Optional[int]:
    if op in ("+", "加"):
        return left + right
    if op in ("-", "减"):
        return left - right
    if op in ("*", "×", "x", "X", "乘"):
        return left * right
    if op in ("/", "÷", "除"):
        if right == 0 or left % right != 0:
            return None
        return left // right
    return None


def solve_simple_math_expression(text: str) -> Optional[str]:
    """
    Safely solve simple arithmetic verification prompts like '12 + 7 = ?', '8 × 6', '15 减 9'.
    Returns integer answer string or None if not a recognizable arithmetic expression.
    """
    if not text:
        return None
    normalized = unicodedata.normalize("NFKC", str(text))
    # Avoid matching dates like 2026-11-29 or times like 12:30
    cleaned = re.sub(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b", " ", normalized)
    cleaned = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", cleaned)

    match = _MATH_EXPR_RE.search(cleaned)
    if not match:
        return None

    a = int(match.group(1))
    op1 = match.group(2)
    b = int(match.group(3))
    op2 = match.group(4)
    c_raw = match.group(5)

    # Ignore bare hyphenated ranges or IDs unless clearly math context
    if op1 == "-" and op2 is None:
        around = cleaned[max(0, match.start() - 8) : min(len(cleaned), match.end() + 8)]
        if not any(ch in around for ch in ("=", "?", "？", " ", "算", "等", "解")):
            return None

    if op2 and c_raw is not None:
        c = int(c_raw)
        mul_ops = {"*", "×", "x", "X", "乘", "/", "÷", "除"}
        if op2 in mul_ops and op1 not in mul_ops:
            rhs = _apply_math_op(b, op2, c)
            if rhs is None:
                return None
            ans = _apply_math_op(a, op1, rhs)
        else:
            lhs = _apply_math_op(a, op1, b)
            if lhs is None:
                return None
            ans = _apply_math_op(lhs, op2, c)
    else:
        ans = _apply_math_op(a, op1, b)

    return str(ans) if ans is not None else None


def extract_bot_start_links_from_message(message: Any) -> List[ParsedBotTarget]:
    """Extract Telegram bot ?start=... deep-link targets from inline URL buttons or entities."""
    if message is None:
        return []

    raw_urls: List[str] = []
    reply_markup = getattr(message, "reply_markup", None)
    inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
    for row in inline_kb:
        for btn in row or []:
            btn_url = getattr(btn, "url", None)
            if isinstance(btn_url, str) and btn_url.strip():
                raw_urls.append(btn_url.strip())

    for item in _iter_entity_urls_and_mentions(message):
        if "t.me/" in item.lower() or "telegram.me/" in item.lower() or item.lower().startswith("tg://"):
            raw_urls.append(item)

    results: List[ParsedBotTarget] = []
    seen: set[tuple[str, str]] = set()
    for url in raw_urls:
        try:
            parsed = parse_bot_url(url)
        except ValueError:
            continue
        if parsed.username and parsed.start_param:
            key = (parsed.username.lower(), parsed.start_param)
            if key not in seen:
                seen.add(key)
                results.append(parsed)
    return results


def message_mentions_user(message: Any, user: Any) -> bool:
    """Check whether a group message mentions, replies to, or embeds the target user's ID/name."""
    if message is None or user is None:
        return False

    user_id = getattr(user, "id", None)
    username = (getattr(user, "username", None) or "").strip().lower()
    first_name = (getattr(user, "first_name", None) or "").strip().lower()

    # 1. Check reply_to_message (e.g., guard bot replying directly to our join service message or our message)
    reply_msg = getattr(message, "reply_to_message", None)
    if reply_msg is not None and user_id is not None:
        reply_from = getattr(reply_msg, "from_user", None)
        if reply_from is not None and getattr(reply_from, "id", None) == user_id:
            return True
        for member in getattr(reply_msg, "new_chat_members", None) or []:
            if getattr(member, "id", None) == user_id:
                return True

    # 2. Check text_mention entities (most guard bots tag user by ID here)
    for ent_attr in ("entities", "caption_entities"):
        for ent in getattr(message, ent_attr, None) or []:
            ent_user = getattr(ent, "user", None)
            if ent_user is not None and user_id is not None and getattr(ent_user, "id", None) == user_id:
                return True

    # 3. Check inline button callback_data / URL / web_app URL for embedded numeric user_id
    if user_id is not None:
        uid_str = str(user_id)
        reply_markup = getattr(message, "reply_markup", None)
        for row in getattr(reply_markup, "inline_keyboard", None) or []:
            for btn in row or []:
                for attr in ("callback_data", "url"):
                    val = getattr(btn, attr, None)
                    if val is not None and uid_str in str(val):
                        return True
                web_app = getattr(btn, "web_app", None)
                web_url = getattr(web_app, "url", None) if web_app is not None else None
                if web_url and uid_str in str(web_url):
                    return True

    # 4. Check text / caption for @username, numeric ID, or first_name
    content = f"{getattr(message, 'text', None) or ''}\n{getattr(message, 'caption', None) or ''}".lower()
    if username and f"@{username}" in content:
        return True
    if user_id is not None and str(user_id) in content:
        return True
    if first_name and len(first_name) >= 2 and first_name in content:
        return True
    return False


def extract_webapp_buttons_from_message(message: Any) -> List[tuple[str, str]]:
    """Extract (button_text, web_app_url) pairs from inline or reply keyboard WebApp buttons."""
    if message is None:
        return []
    results: List[tuple[str, str]] = []
    reply_markup = getattr(message, "reply_markup", None)
    for kb_attr in ("inline_keyboard", "keyboard"):
        for row in getattr(reply_markup, kb_attr, None) or []:
            for btn in row or []:
                if isinstance(btn, str):
                    continue
                label = str(getattr(btn, "text", "") or "").strip()
                web_app = getattr(btn, "web_app", None)
                web_url = getattr(web_app, "url", None) if web_app is not None else None
                if isinstance(web_url, str) and web_url.strip():
                    results.append((label or "WebApp", web_url.strip()))
    return results


def is_verification_message(message: Any) -> bool:
    """Determine if a message looks like a bot/group verification prompt."""
    if message is None:
        return False

    from_user = getattr(message, "from_user", None)
    if getattr(from_user, "is_self", False):
        return False

    content = f"{getattr(message, 'text', None) or ''}\n{getattr(message, 'caption', None) or ''}".lower()
    if any(cue in content for cue in _VERIFICATION_TEXT_CUES):
        return True
    if solve_simple_math_expression(content) is not None:
        return True
    if getattr(message, "photo", None) is not None and getattr(message, "reply_markup", None) is not None:
        return True

    reply_markup = getattr(message, "reply_markup", None)
    inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
    for row in inline_kb:
        for btn in row or []:
            label = str(getattr(btn, "text", "") or "").lower()
            if any(cue in label for cue in _VERIFICATION_TEXT_CUES):
                return True
            if getattr(btn, "web_app", None) is not None:
                return True
            btn_url = str(getattr(btn, "url", "") or "").lower()
            if "start=" in btn_url and ("t.me/" in btn_url or "telegram.me/" in btn_url):
                return True
    return False


def find_direct_verify_button(
    message: Any,
    extra_keywords: Sequence[str] = (),
) -> Optional[Any]:
    """Find a direct callback verification button (e.g. '我不是机器人', '点击验证', 'Verify')."""
    if message is None:
        return None
    reply_markup = getattr(message, "reply_markup", None)
    inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
    callback_buttons = []
    for row in inline_kb:
        for btn in row or []:
            if getattr(btn, "callback_data", None) is not None and getattr(btn, "text", None):
                callback_buttons.append(btn)

    if not callback_buttons:
        return None

    keywords = [k.strip() for k in extra_keywords if k and k.strip()] + list(_DIRECT_VERIFY_BUTTON_KEYWORDS)
    for kw in keywords:
        for btn in callback_buttons:
            if button_text_matches(kw, str(btn.text)):
                return btn

    # If there is only 1 callback button on a verification message without a photo/math quiz, click it
    # (never click navigation/cancel buttons like '⬅️ 首页' or '🏠 主菜单')
    if len(callback_buttons) == 1 and not getattr(message, "photo", None):
        lbl = str(callback_buttons[0].text)
        if not any(button_text_matches(ex, lbl) for ex in _POST_VERIFY_EXCLUDE_KEYWORDS):
            content = f"{getattr(message, 'text', None) or ''}\n{getattr(message, 'caption', None) or ''}"
            if solve_simple_math_expression(content) is None:
                return callback_buttons[0]
    return None


_POST_VERIFY_CONFIRM_KEYWORDS = (
    "已验证，继续",
    "已验证,继续",
    "已完成验证",
    "完成验证",
    "我已验证",
    "已验证",
    "验证完成",
    "确认验证",
    "继续签到",
    "继续",
    "重新签到",
    "i have verified",
    "verified",
    "continue",
    "done",
    "check",
    "confirm",
)

_POST_VERIFY_EXCLUDE_KEYWORDS = (
    "主菜单",
    "首页",
    "返回",
    "取消",
    "关闭",
    "帮助",
    "客服",
    "main menu",
    "home",
    "menu",
    "back",
    "cancel",
    "close",
    "help",
)


def find_post_verify_confirm_button(
    message: Any,
    custom_keywords: Sequence[str] = (),
) -> Optional[Any]:
    """Find a callback confirmation button (e.g. '✅ 已验证，继续') on a Mini App verification message."""
    if message is None:
        return None
    reply_markup = getattr(message, "reply_markup", None)
    inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
    callback_buttons = []
    for row in inline_kb:
        for btn in row or []:
            if getattr(btn, "callback_data", None) is not None and getattr(btn, "text", None):
                callback_buttons.append(btn)
    if not callback_buttons:
        return None

    custom = [k.strip() for k in custom_keywords if k and k.strip()]
    if custom:
        for kw in custom:
            for btn in callback_buttons:
                if button_text_matches(kw, str(btn.text)):
                    return btn
        return None

    for kw in _POST_VERIFY_CONFIRM_KEYWORDS:
        for btn in callback_buttons:
            lbl = str(btn.text)
            if any(button_text_matches(ex, lbl) for ex in _POST_VERIFY_EXCLUDE_KEYWORDS):
                continue
            if button_text_matches(kw, lbl):
                return btn
    return None
