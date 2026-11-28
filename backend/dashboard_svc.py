"""总览。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import PRODUCT_META, connect

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(user=Depends(current_user)):
    with connect() as conn:
        def c(sql: str) -> int:
            return conn.execute(sql).fetchone()[0]

        by_status = {
            r["status"]: r["c"]
            for r in conn.execute(
                "SELECT status, COUNT(*) c FROM proposals GROUP BY status"
            ).fetchall()
        }
        queue_ready = c("SELECT COUNT(*) FROM timelock_queue WHERE status='ready'")
        queue_queued = c("SELECT COUNT(*) FROM timelock_queue WHERE status='queued'")
        frozen_snaps = c("SELECT COUNT(*) FROM power_snapshots WHERE status='frozen'")
        active_delegates = c("SELECT COUNT(*) FROM delegates WHERE status='active'")
        # 否决封口联查：记录在 + 提案 vetoed + 无活跃时锁 才算真封口
        sealed = c(
            "SELECT COUNT(*) FROM veto_records v "
            "JOIN proposals p ON p.id=v.proposal_id "
            "WHERE p.status='vetoed' AND NOT EXISTS ("
            "  SELECT 1 FROM timelock_queue q WHERE q.proposal_id=p.id "
            "  AND q.status IN ('queued','ready'))"
        )
        total_records = c("SELECT COUNT(*) FROM veto_records")
        return {
            "product": PRODUCT_META["name"],
            "domain": PRODUCT_META["domain"],
            "sub": PRODUCT_META["sub"],
            "skeleton": PRODUCT_META["skeleton"],
            "councils": c("SELECT COUNT(*) FROM councils"),
            "active_delegates": active_delegates,
            "frozen_snapshots": frozen_snaps,
            "proposals_by_status": by_status,
            "timelock_queued": queue_queued,
            "timelock_ready": queue_ready,
            "receipts": c("SELECT COUNT(*) FROM execution_receipts"),
            "vetoes": total_records,
            "veto_sealed": sealed,
            "veto_unsealed": total_records - sealed,
            "open_locks": c("SELECT COUNT(*) FROM resource_locks"),
        }
