from dataclasses import dataclass
from typing import Literal

Severity = Literal["low", "medium", "high"]
InspectEventKind = Literal["new_message", "edited_message"]


@dataclass(frozen=True)
class ModerationResult:
    is_violation: bool
    severity: Severity
    categories: list[str]
    rationale: str
    recommended_reply: str
    confidence: float = 0.0
    article_id: str | None = None
    method: str | None = None
    # 判定できなかった (LLM の呼び出しの失敗など)。is_violation は False のまま、見逃しにしないよう運営に知らせる
    judge_failed: bool = False


@dataclass(frozen=True)
class InspectEvent:
    kind: InspectEventKind
    team_id: str
    channel_id: str
    user_id: str
    message_ts: str
    text: str
    event_ts: str | None = None
    previous_text: str | None = None
    editor_user_id: str | None = None


@dataclass(frozen=True)
class SlackIdentity:
    profile_name: str
    channel_name: str
    workspace_name: str


def normalize_result(raw: dict) -> ModerationResult:
    is_violation = bool(raw.get("is_violation", False))
    severity = str(raw.get("severity", "low")).lower()
    if severity not in ("low", "medium", "high"):
        severity = "low"

    categories = raw.get("categories") or []
    if not isinstance(categories, list):
        categories = [str(categories)]
    categories = [str(x) for x in categories][:8]

    rationale = str(raw.get("rationale", ""))[:800]

    recommended_reply = str(raw.get("recommended_reply", "")).strip()[:600]
    if not recommended_reply:
        recommended_reply = (
            "この投稿はガイドラインに抵触する可能性があります。"
            "内容をご確認の上、削除または修正をお願いします。"
        )

    method = raw.get("method")
    if method is not None:
        method = str(method).strip() or None

    return ModerationResult(
        is_violation=is_violation,
        severity=severity,  # type: ignore[arg-type]
        categories=categories,
        rationale=rationale,
        recommended_reply=recommended_reply,
        confidence=raw.get("confidence", 0.0),
        article_id=raw.get("article_id"),
        method=method,
        # 判定できなかった結果は違反にしない (警告の対象にはしない)。見逃しにしないための通知は呼び出し側で行う
        judge_failed=bool(raw.get("judge_failed", False)) and not is_violation,
    )


def severity_rank(sev: Severity) -> int:
    return {"low": 0, "medium": 1, "high": 2}[sev]