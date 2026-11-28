"""voteseal-06 红测·争用：两路抢「监护否决互斥」，无锁不得双成。

互斥键 race_guardian_veto。<提案>｜败方只允许写争用痕，
不得落否决记录、不得改提案正式状态。
本模块只核否决号与封口态，不涉执行回执 / 截止禁票 / 同案双入队。
"""
from __future__ import annotations

import threading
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
    tag = f"{int(time.time() * 1_000_000)}"
    snap = client.post(
        "/api/snapshots",
        headers=h,
        json={"code": f"SNAP-R-{tag}", "council_id": 1, "block_label": f"b-{tag}"},
    )
    assert snap.status_code == 200, snap.text
    sid = snap.json()["id"]
    assert client.post(f"/api/snapshots/{sid}/freeze", headers=h).status_code == 200
    prop = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": f"PROP-R-{tag}",
            "council_id": 1,
            "title": "争用否决提案",
            "body": "两路抢监护否决互斥。",
            "calldata_digest": f"cd_r_{tag}",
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
    return pid


def test_guardian_veto_mutual_exclusion(client):
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    pid = _voting_proposal(client, h)

    tag = int(time.time() * 1_000_000)
    payloads = [
        {"code": f"VETO-RACE-A-{tag}", "proposal_id": pid, "reason": "路径A"},
        {"code": f"VETO-RACE-B-{tag}", "proposal_id": pid, "reason": "路径B"},
    ]
    results: list[tuple[int, str]] = [None, None]  # type: ignore[list-item]
    barrier = threading.Barrier(2)

    def worker(i: int) -> None:
        barrier.wait()
        r = client.post("/api/veto", headers=hg, json=payloads[i])
        results[i] = (r.status_code, r.text)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    codes = [s for s, _ in results]
    assert sorted(codes) == [200, 409], results

    # 只允许一条正式否决记录
    records = [x for x in client.get("/api/veto", headers=hg).json() if x["proposal_id"] == pid]
    assert len(records) == 1, records

    # 败方编号不得落库
    winner_idx = codes.index(200)
    loser_idx = 1 - winner_idx
    loser_code = payloads[loser_idx]["code"]
    assert all(x["code"] != loser_code for x in records), records

    # 提案必须已封口
    assert client.get(f"/api/proposals/{pid}", headers=h).json()["status"] == "vetoed"

    # 败方只许留争用痕：审计中出现 race_guardian_veto 争用记录，且不冒充正式否决
    audits = client.get("/api/audit", headers=h).json()
    contend = [
        a
        for a in audits
        if "race_guardian_veto" in (a["action"] + a["detail"]) and str(pid) in a["detail"]
    ]
    assert contend, audits
    assert not any(
        a["action"] == "veto.create" and a["target"] == loser_code for a in audits
    ), audits


def test_guardian_veto_mutual_exclusion_same_holder(client):
    """同持有人（都用 guardian 账号）并发也必须互斥：不得因重入语义双成。"""
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    pid = _voting_proposal(client, h)
    tag = int(time.time() * 1_000_000)
    n = 8
    codes: list[int | None] = [None] * n
    barrier = threading.Barrier(n)

    def worker(i: int) -> None:
        barrier.wait()
        r = client.post(
            "/api/veto",
            headers=hg,
            json={"code": f"VETO-SAME-{tag}-{i}", "proposal_id": pid, "reason": f"w{i}"},
        )
        codes[i] = r.status_code

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert codes.count(200) == 1, codes
    assert codes.count(409) == n - 1, codes
    records = [x for x in client.get("/api/veto", headers=hg).json() if x["proposal_id"] == pid]
    assert len(records) == 1, records
    assert client.get(f"/api/proposals/{pid}", headers=h).json()["status"] == "vetoed"
