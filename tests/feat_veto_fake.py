"""voteseal-06 红测·乙：监护页不得把影子否决当成已封口的假绿。

甲路径下不存在影子否决区：否决即落正式记录 + 提案 vetoed。
因此「页面读到 veto_records 里没有正式行，却显示已否决/已封口」即为假绿。
本模块只核否决号与封口态双栏，不涉执行回执 / 截止禁票 / 同案双入队。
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


def _passed_proposal(client, h) -> int:
    """把 PROP-PASSED 之前先造一个 passed 提案：起草→公示→计票。"""
    tag = f"{int(time.time() * 1_000_000)}"
    snap = client.post(
        "/api/snapshots",
        headers=h,
        json={"code": f"SNAP-P-{tag}", "council_id": 2, "block_label": f"b-{tag}"},
    )
    assert snap.status_code == 200, snap.text
    sid = snap.json()["id"]
    assert client.post(f"/api/snapshots/{sid}/freeze", headers=h).status_code == 200
    prop = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": f"PROP-P-{tag}",
            "council_id": 2,
            "title": "假绿对照提案",
            "body": "须计时通过后再否决。",
            "calldata_digest": f"cd_p_{tag}",
        },
    )
    assert prop.status_code == 200, prop.text
    pid = prop.json()["id"]
    assert (
        client.post(
            f"/api/proposals/{pid}/publish",
            headers=h,
            json={"snapshot_id": sid, "voting_secs": 60},
        ).status_code
        == 200
    )
    # 造肯定票以通过（council 2 quorum 3000 / pass 5100）
    voters = client.get(f"/api/snapshots/{sid}", headers=h).json()["rows"]
    for v in voters[:1]:
        client.post(
            "/api/ballots",
            headers=h,
            json={
                "code": f"BAL-{tag}-{v['address']}",
                "proposal_id": pid,
                "voter": v["address"],
                "choice": "yes",
            },
        )
    # 直接以 db 把投票截止提前，避免真等
    import db as dbmod

    with dbmod.connect() as conn:
        conn.execute("UPDATE proposals SET voting_ends_at=? WHERE id=?", (time.time() - 1, pid))
        conn.commit()
    r = client.post(f"/api/proposals/{pid}/tally", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "passed", r.text
    return pid


def test_veto_page_shows_no_phantom_sealed_row(client):
    """页面只见正式否决行：未否决的 passed 提案不得出现在否决记录里。"""
    h = auth(client)
    pid = _passed_proposal(client, h)

    rows = client.get("/api/veto", headers=h).json()
    assert all(x["proposal_id"] != pid for x in rows), rows

    # 提案仍为 passed，未被影子否决“提前封口”
    assert client.get(f"/api/proposals/{pid}", headers=h).json()["status"] == "passed"


def test_veto_page_row_matches_proposal_seal_state(client):
    """否决记录与提案封口态必须联查一致：每行否决对应的提案都应是 vetoed。"""
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    pid = _passed_proposal(client, h)
    code = f"VETO-SEAL-{int(time.time() * 1_000_000)}"
    r = client.post(
        "/api/veto",
        headers=hg,
        json={"code": code, "proposal_id": pid, "reason": "封口核对"},
    )
    assert r.status_code == 200, r.text

    rows = [x for x in client.get("/api/veto", headers=hg).json() if x["code"] == code]
    assert len(rows) == 1, rows
    assert client.get(f"/api/proposals/{pid}", headers=h).json()["status"] == "vetoed"

    # 反向：不得出现「记录在但提案没封口」的假绿
    for row in client.get("/api/veto", headers=hg).json():
        state = client.get(f"/api/proposals/{row['proposal_id']}", headers=h).json()["status"]
        assert state == "vetoed", (row, state)


def test_veto_seals_bound_timelock_even_when_queue_id_omitted(client):
    """假绿核心：提案显示已否决，绑定时锁却仍 queued —— 页面「已封口」是假的。

    口头否决只要命中了在队提案，时锁必须同步封口为 vetoed，
    否则时锁队列页仍会把它当活队列展示。
    """
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    enq = client.post(
        "/api/timelock/enqueue",
        headers=h,
        json={"code": f"TL-SEAL-{int(time.time() * 1_000_000)}", "proposal_id": 2},
    )
    assert enq.status_code == 200, enq.text
    qid = enq.json()["id"]
    assert enq.json()["status"] == "queued"

    # 故意不传 queue_id，模拟页面口头否决
    code = f"VETO-SEAL-Q-{int(time.time() * 1_000_000)}"
    r = client.post(
        "/api/veto",
        headers=hg,
        json={"code": code, "proposal_id": 2, "reason": "口头否决须封口"},
    )
    assert r.status_code == 200, r.text

    assert client.get("/api/proposals/2", headers=h).json()["status"] == "vetoed"
    # 关键断言：绑定时锁必须随提案一起封口，不得留在 queued/ready
    assert client.get(f"/api/timelock/{qid}", headers=h).json()["status"] == "vetoed"

    # 全库反向核对：任何正式否决对应的提案，其活跃时锁都不得为 queued/ready
    for row in client.get("/api/veto", headers=hg).json():
        queues = [
            q
            for q in client.get("/api/timelock", headers=h).json()
            if q["proposal_id"] == row["proposal_id"]
        ]
        assert all(q["status"] not in ("queued", "ready") for q in queues), (row, queues)
