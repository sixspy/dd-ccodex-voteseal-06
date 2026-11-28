"""voteseal-06 红测·甲：否决必须落正式记录并改提案态（同事务）。

正确性口径取「甲」：缺否决行则整笔拒写，提案正式状态零改。
本模块只核否决号与封口态，不涉执行回执 / 截止禁票 / 同案双入队。
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def auth(client, username="admin", password="admin123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _voting_proposal(client, h) -> int:
    """造一个处于 voting 的提案（快照冻结 → 起草 → 公示）。"""
    tag = f"{int(time.time() * 1_000_000)}"
    snap = client.post(
        "/api/snapshots",
        headers=h,
        json={"code": f"SNAP-W-{tag}", "council_id": 1, "block_label": f"b-{tag}"},
    )
    assert snap.status_code == 200, snap.text
    sid = snap.json()["id"]
    assert client.post(f"/api/snapshots/{sid}/freeze", headers=h).status_code == 200
    prop = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": f"PROP-W-{tag}",
            "council_id": 1,
            "title": "待监护否决提案",
            "body": "金库拨付类提案，须监护封口。",
            "calldata_digest": f"cd_w_{tag}",
        },
    )
    assert prop.status_code == 200, prop.text
    pid = prop.json()["id"]
    pub = client.post(
        f"/api/proposals/{pid}/publish",
        headers=h,
        json={"snapshot_id": sid, "voting_secs": 60},
    )
    assert pub.status_code == 200, pub.text
    assert pub.json()["status"] == "voting"
    return pid


def test_veto_writes_formal_record_and_vetoes_proposal(client):
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    pid = _voting_proposal(client, h)
    code = f"VETO-WRITE-{int(time.time() * 1_000_000)}"

    r = client.post(
        "/api/veto",
        headers=hg,
        json={"code": code, "proposal_id": pid, "reason": "金库风险超限"},
    )
    assert r.status_code == 200, r.text

    # 正式否决记录必须存在且记录监护人与原因
    records = client.get("/api/veto", headers=hg).json()
    match = [x for x in records if x["code"] == code]
    assert len(match) == 1, records
    assert match[0]["proposal_id"] == pid
    assert match[0]["guardian"] == "guardian"

    # 提案正式状态必须落为 vetoed
    assert client.get(f"/api/proposals/{pid}", headers=h).json()["status"] == "vetoed"

    # 审计必须有正式否决行
    audits = client.get("/api/audit", headers=h).json()
    assert any(
        a["action"] == "veto.create" and a["target"] == code for a in audits
    ), audits


def test_veto_bound_timelock_also_vetoed(client):
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    # PROP-PASSED id=2
    enq = client.post(
        "/api/timelock/enqueue",
        headers=h,
        json={"code": f"TL-V-{int(time.time() * 1_000_000)}", "proposal_id": 2},
    )
    assert enq.status_code == 200, enq.text
    qid = enq.json()["id"]
    code = f"VETO-Q-{int(time.time() * 1_000_000)}"

    r = client.post(
        "/api/veto",
        headers=hg,
        json={"code": code, "proposal_id": 2, "queue_id": qid, "reason": "时锁封口"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["queue_id"] == qid

    assert client.get(f"/api/proposals/2", headers=h).json()["status"] == "vetoed"
    assert client.get(f"/api/timelock/{qid}", headers=h).json()["status"] == "vetoed"


def test_missing_veto_record_rejects_whole_transaction(client):
    """甲路径：正式否决行写不进去（编号冲突）→ 整笔拒写，提案态零改。"""
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")

    first_pid = _voting_proposal(client, h)
    code = f"VETO-DUP-{int(time.time() * 1_000_000)}"
    ok = client.post(
        "/api/veto",
        headers=hg,
        json={"code": code, "proposal_id": first_pid, "reason": "首笔否决"},
    )
    assert ok.status_code == 200, ok.text

    second_pid = _voting_proposal(client, h)
    before = client.get(f"/api/proposals/{second_pid}", headers=h).json()
    assert before["status"] == "voting"

    dup = client.post(
        "/api/veto",
        headers=hg,
        json={"code": code, "proposal_id": second_pid, "reason": "编号冲突"},
    )
    # 必须干净拒绝（而不是 500 泄漏 / 半笔已否决）
    assert dup.status_code == 409, dup.text

    after = client.get(f"/api/proposals/{second_pid}", headers=h).json()
    assert after["status"] == "voting", after
    # 不得留下第二条同号否决记录
    records = [x for x in client.get("/api/veto", headers=hg).json() if x["proposal_id"] == second_pid]
    assert records == [], records
    # 不得为第二提案写 veto.create 审计行
    audits = client.get("/api/audit", headers=h).json()
    assert not any(
        a["action"] == "veto.create" and str(second_pid) in str(a["detail"])
        for a in audits
    ), audits
