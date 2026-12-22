"""Alpha / Drop Discovery Radar: dedup, ad filtering, AI/heuristic scoring, and workflow drafting."""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.core.database import get_session_local
from backend.models.alpha_drop import AlphaDrop
from backend.utils.time import utc_now

logger = logging.getLogger("backend.alpha_radar")

_BOT_LINK_RE = re.compile(
    r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,32})(?:\?start=([A-Za-z0-9_\-]{1,64}))?",
    flags=re.I,
)
_AT_BOT_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z][A-Za-z0-9_]{3,31}bot)\b", flags=re.I)
_SPAM_KEYWORDS = ("赌博", "博彩", "棋牌", "色情", "裸聊", "刷单", "代孕", "办证", "洗钱", "casino", "gambling")
_HIGH_VALUE_KEYWORDS = (
    ("空投", 2),
    ("airdrop", 2),
    ("福利", 2),
    ("白嫖", 2),
    ("兑换码", 3),
    ("redeem", 3),
    ("限量", 2),
    ("签到", 1),
    ("领取", 1),
    ("红包", 2),
    ("free", 1),
    ("giveaway", 2),
    ("bonus", 1),
    ("tge", 2),
    ("奖励", 1),
    ("限时", 2),
)
_DEADLINE_RE = re.compile(
    r"(?:截止|结束|到期|有效期|deadline|ends?)\s*[:：]?\s*([^\n，,。；;]{3,32})",
    flags=re.I,
)


def _naive_utc_now() -> datetime:
    dt = utc_now()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _as_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def extract_bot_links(text: str) -> List[str]:
    links: List[str] = []
    seen: set[str] = set()
    for m in _BOT_LINK_RE.finditer(str(text or "")):
        uname = m.group(1)
        low = uname.lower()
        if low in ("c", "joinchat", "addlist", "share", "proxy", "socks", "iv"):
            continue
        start_param = m.group(2)
        if start_param:
            url = f"https://t.me/{uname}?start={start_param}"
        else:
            url = f"@{uname}"
        if url.lower() not in seen:
            seen.add(url.lower())
            links.append(url)
        if len(links) >= 6:
            break
    for m_at in _AT_BOT_RE.finditer(str(text or "")):
        if len(links) >= 6:
            break
        handle = f"@{m_at.group(1)}"
        if handle.lower() not in seen:
            seen.add(handle.lower())
            links.append(handle)
    return links


def is_likely_spam_ad(text: str) -> bool:
    raw = str(text or "").strip()
    if len(raw) < 8:
        return True
    low = raw.lower()
    return any(kw in low for kw in _SPAM_KEYWORDS)


def _fingerprint_text(text: str) -> str:
    norm = re.sub(r"\s+", " ", str(text or "")).strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32]


def heuristic_analyze_drop(text: str, source_chat: str = "") -> Dict[str, Any]:
    raw = str(text or "").strip()
    low = raw.lower()
    bot_links = extract_bot_links(raw)

    score = 3
    for kw, pts in _HIGH_VALUE_KEYWORDS:
        if kw in low:
            score += pts
    if bot_links:
        score += 1
    if any(b.lower().endswith("bot") or "bot?start=" in b.lower() for b in bot_links):
        score += 1
    score = max(1, min(score, 10))

    if "兑换码" in low or "redeem" in low:
        category = "code"
    elif "红包" in low or "giveaway" in low:
        category = "giveaway"
    elif "签到" in low or "daily" in low:
        category = "checkin"
    else:
        category = "airdrop"

    m_dl = _DEADLINE_RE.search(raw)
    deadline_hint = m_dl.group(1).strip()[:80] if m_dl else ""

    first_line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), raw)
    title = first_line[:80]
    summary = re.sub(r"\s+", " ", raw)[:260]
    return {
        "title": title,
        "summary": summary,
        "category": category,
        "score": score,
        "bot_links": bot_links,
        "deadline_hint": deadline_hint,
        "source_chat": source_chat,
    }


def serialize_alpha_drop(row: AlphaDrop) -> Dict[str, Any]:
    try:
        links = json.loads(row.bot_links_json or "[]")
        if not isinstance(links, list):
            links = []
    except Exception:
        links = []
    return {
        "id": int(row.id),
        "title": str(row.title or ""),
        "summary": str(row.summary or ""),
        "category": str(row.category or "airdrop"),
        "score": int(row.score or 0),
        "source_chat": str(row.source_chat or ""),
        "source_url": str(row.source_url or ""),
        "bot_links": links,
        "deadline_hint": str(row.deadline_hint or ""),
        "status": str(row.status or "new"),
        "created_at": _as_utc_iso(row.created_at),
    }


async def ingest_alpha_message(
    *,
    text: str,
    source_chat: str = "",
    source_url: str = "",
    min_score: int = 5,
    push_min_score: int = 8,
    ai_tools: Any = None,
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    """Filter, deduplicate, score, persist, and optionally push an alpha/drop message."""
    raw = str(text or "").strip()
    if not force and is_likely_spam_ad(raw):
        return None
    fp = _fingerprint_text(raw)

    db = get_session_local()()
    try:
        existing = db.query(AlphaDrop).filter(AlphaDrop.fingerprint == fp).first()
        if existing is not None:
            return None
    finally:
        db.close()

    analysis = heuristic_analyze_drop(raw, source_chat=source_chat)
    if ai_tools is not None:
        try:
            import json_repair

            sys_prompt = (
                "你是羊毛线报分析师。提炼消息核心价值，仅返回严格 JSON："
                '{"title":"<=30字标题","summary":"<=120字摘要","category":"airdrop|checkin|code|giveaway","score":1-10,"deadline_hint":"截止时间或空"}'
            )
            sig = inspect.signature(ai_tools.get_reply)
            params = [
                p
                for p in sig.parameters.values()
                if p.name != "self"
                and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if len(params) >= 2:
                raw_reply = await ai_tools.get_reply(sys_prompt, raw[:1200])
            else:
                raw_reply = await ai_tools.get_reply(f"{sys_prompt}\n\n{raw[:1200]}")
            txt_reply = str(raw_reply or "").strip()
            if txt_reply.startswith("```"):
                txt_reply = re.sub(
                    r"^```(?:json)?\s*|\s*```$", "", txt_reply, flags=re.I | re.DOTALL
                ).strip()
            parsed = json_repair.loads(txt_reply)
            if isinstance(parsed, dict):
                if parsed.get("title"):
                    analysis["title"] = str(parsed["title"]).strip()[:120]
                if parsed.get("summary"):
                    analysis["summary"] = str(parsed["summary"]).strip()[:400]
                if parsed.get("category") in ("airdrop", "checkin", "code", "giveaway"):
                    analysis["category"] = str(parsed["category"])
                if parsed.get("score") is not None:
                    analysis["score"] = max(1, min(int(parsed["score"]), 10))
                if parsed.get("deadline_hint"):
                    analysis["deadline_hint"] = str(parsed["deadline_hint"]).strip()[:80]
        except Exception as exc:
            logger.debug("Alpha AI analysis fallback to heuristic: %s", exc)

    if not force and int(analysis["score"]) < max(1, int(min_score or 5)):
        return None

    db2 = get_session_local()()
    try:
        row = AlphaDrop(
            fingerprint=fp,
            title=str(analysis["title"])[:160],
            summary=str(analysis["summary"])[:1000],
            category=str(analysis["category"])[:32],
            score=int(analysis["score"]),
            source_chat=str(source_chat or "")[:128],
            source_url=str(source_url or "")[:500],
            bot_links_json=json.dumps(analysis["bot_links"], ensure_ascii=False),
            deadline_hint=str(analysis.get("deadline_hint") or "")[:80],
            raw_text=raw[:2000],
            status="new",
            created_at=_naive_utc_now(),
        )
        db2.add(row)
        db2.commit()
        db2.refresh(row)
        serialized = serialize_alpha_drop(row)
    except Exception:
        db2.rollback()
        raise
    finally:
        db2.close()

    if int(serialized["score"]) >= max(1, int(push_min_score or 8)):
        try:
            from backend.services.config import get_config_service
            from backend.services.push_notifications import send_system_notification

            links_str = ", ".join(serialized["bot_links"][:3]) or "-"
            await send_system_notification(
                get_config_service().get_global_settings(),
                title=f"🔥 高分线报 ({serialized['score']}/10): {serialized['title'][:40]}",
                body=f"{serialized['summary']}\n入口: {links_str}\n来源: {source_chat or '-'}",
            )
        except Exception as exc:
            logger.debug("Alpha high-score push skipped: %s", exc)

    return serialized


def list_alpha_drops(
    db: Session,
    *,
    status: Optional[str] = None,
    min_score: int = 0,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    query = db.query(AlphaDrop)
    if status in ("new", "drafted", "dismissed"):
        query = query.filter(AlphaDrop.status == status)
    if min_score > 0:
        query = query.filter(AlphaDrop.score >= int(min_score))
    safe_limit = max(1, min(int(limit or 100), 500))
    rows = (
        query.order_by(AlphaDrop.score.desc(), AlphaDrop.created_at.desc(), AlphaDrop.id.desc())
        .limit(safe_limit)
        .all()
    )
    return [serialize_alpha_drop(r) for r in rows]


def update_alpha_drop_status(db: Session, drop_id: int, status: str) -> Optional[AlphaDrop]:
    clean_st = str(status or "").strip().lower()
    if clean_st not in ("new", "drafted", "dismissed"):
        raise ValueError("不支持的状态，仅支持 new / drafted / dismissed")
    row = db.query(AlphaDrop).filter(AlphaDrop.id == int(drop_id)).first()
    if row is None:
        return None
    row.status = clean_st
    db.commit()
    db.refresh(row)
    return row


def delete_alpha_drop(db: Session, drop_id: int) -> bool:
    row = db.query(AlphaDrop).filter(AlphaDrop.id == int(drop_id)).first()
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
