"""审计查询。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(limit: int = 100, action: str | None = None, user=Depends(current_user)):
    limit = max(1, min(limit, 500))
    with connect() as conn:
        if action:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE action=? ORDER BY id DESC LIMIT ?",
                (action, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return rows_to_list(rows)


@router.get("/vetoes")
def list_veto_audit(limit: int = 100, user=Depends(current_user)):
    """否决专用审计栏：正式落痕（veto.create）与争用痕（veto.contend）分列。

    本枪验收只核否决号与封口态，不并列执行回执 / 截止禁票 / 同案双入队。
    """
    limit = max(1, min(limit, 500))
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_logs WHERE action IN ('veto.create','veto.contend') "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return rows_to_list(rows)
