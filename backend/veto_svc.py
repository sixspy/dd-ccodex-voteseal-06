"""监护否决。

甲路径：否决必须同事务落正式否决记录并改提案态为 vetoed；
若提案绑定活跃时锁（queued/ready），时锁亦同步 vetoed。
缺正式否决行（如编号冲突）则整笔拒写，提案与时锁正式状态零改。
争用键 race_guardian_veto:{proposal_id}，败方只写争用痕。
"""
from __future__ import annotations

import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list
from locks import acquire_for_critical, release
from policies import assert_proposal_status, assert_queue_status

router = APIRouter(prefix="/api/veto", tags=["veto"])

ACTIVE_QUEUE_STATES = ("queued", "ready")


class VetoIn(BaseModel):
    code: str
    proposal_id: int
    queue_id: int | None = None
    reason: str


def _race_key(proposal_id: int) -> str:
    return f"race_guardian_veto:{proposal_id}"


@router.get("")
def list_vetoes(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM veto_records ORDER BY id DESC").fetchall())


@router.post("")
def veto(body: VetoIn, user=Depends(require_roles("admin", "guardian"))):
    key = _race_key(body.proposal_id)
    with connect() as conn:
        if not acquire_for_critical(conn, key, user["username"], "guardian-veto"):
            # 败方只写争用痕，不得落否决记录、不得改提案态
            audit(
                conn,
                user["username"],
                "veto.contend",
                body.code,
                f"race_guardian_veto proposal:{body.proposal_id} 争用失败",
            )
            conn.commit()
            raise HTTPException(409, "监护否决争用中")
        try:
            prop = conn.execute(
                "SELECT * FROM proposals WHERE id=?", (body.proposal_id,)
            ).fetchone()
            if prop is None:
                raise HTTPException(404, "提案不存在")

            # 已有正式否决即视为争用落败：只留争用痕，不重复封口。
            # 此判定必须先于状态闸——并发败方多半会先看到提案已被改成 vetoed。
            already = conn.execute(
                "SELECT 1 FROM veto_records WHERE proposal_id=?", (body.proposal_id,)
            ).fetchone()
            if already:
                audit(
                    conn,
                    user["username"],
                    "veto.contend",
                    body.code,
                    f"race_guardian_veto proposal:{body.proposal_id} 已否决",
                )
                conn.commit()
                raise HTTPException(409, "提案已存在正式否决（争用）")

            assert_proposal_status(prop, "passed", "queued", "voting")

            # 定位要一并封口的活跃时锁
            if body.queue_id is not None:
                q = conn.execute(
                    "SELECT * FROM timelock_queue WHERE id=?", (body.queue_id,)
                ).fetchone()
                assert_queue_status(q, *ACTIVE_QUEUE_STATES)
                if q["proposal_id"] != body.proposal_id:
                    raise HTTPException(409, "时锁与提案不匹配")
                seal_queue_ids = [body.queue_id]
            else:
                seal_queue_ids = [
                    row["id"]
                    for row in conn.execute(
                        "SELECT id FROM timelock_queue WHERE proposal_id=? "
                        "AND status IN ('queued','ready')",
                        (body.proposal_id,),
                    ).fetchall()
                ]

            # 先写正式否决记录：编号冲突即整笔拒写，后续状态零改
            try:
                conn.execute(
                    "INSERT INTO veto_records(code,proposal_id,queue_id,guardian,reason,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        body.code,
                        body.proposal_id,
                        body.queue_id,
                        user["username"],
                        body.reason,
                        time.time(),
                    ),
                )
            except sqlite3.IntegrityError:
                conn.rollback()
                raise HTTPException(409, "否决编号已存在，整笔拒写")

            for qid in seal_queue_ids:
                conn.execute(
                    "UPDATE timelock_queue SET status='vetoed' WHERE id=? "
                    "AND status IN ('queued','ready')",
                    (qid,),
                )
            conn.execute(
                "UPDATE proposals SET status='vetoed' WHERE id=?", (body.proposal_id,)
            )
            detail = body.reason
            if seal_queue_ids:
                detail = f"{body.reason} queue={','.join(str(x) for x in seal_queue_ids)}"
            audit(conn, user["username"], "veto.create", body.code, detail)
            conn.commit()
            return row_to_dict(
                conn.execute("SELECT * FROM veto_records WHERE code=?", (body.code,)).fetchone()
            )
        finally:
            release(conn, key, user["username"])
            conn.commit()
