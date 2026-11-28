"""voteseal-06 守卫：否决封口与页面联查不可回退。

覆盖本迭代验收口径：否决必落正式记录 + 提案 vetoed + 绑定时锁 vetoed；
总览页封口计数须真实；否决审计专栏只含否决落痕与争用痕。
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


def test_dashboard_veto_seal_counts(client):
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    # PROP-TREASURY id=1 处于 voting，直接口头否决（须连同绑定时锁一起封口）
    d0 = client.get("/api/dashboard", headers=h).json()
    r = client.post(
        "/api/veto",
        headers=hg,
        json={"code": f"VETO-DASH-{int(time.time() * 1_000_000)}", "proposal_id": 1, "reason": "总览核对"},
    )
    assert r.status_code == 200, r.text
    d1 = client.get("/api/dashboard", headers=h).json()

    assert d1["vetoes"] == d0["vetoes"] + 1
    assert d1["veto_unsealed"] == 0
    assert d1["veto_sealed"] == d1["vetoes"]


def test_veto_audit_endpoint_only_veto_rows(client):
    h = auth(client)
    rows = client.get("/api/audit/vetoes", headers=h).json()
    assert rows, rows
    assert all(a["action"] in ("veto.create", "veto.contend") for a in rows), rows
    # 本栏不得混入执行回执 / 截止禁票 / 同案双入队
    for a in rows:
        blob = a["action"] + a["detail"]
        assert "exec" not in a["action"]
        assert "截止" not in blob


def test_proposal_detail_exposes_seal_join(client):
    h = auth(client)
    hg = auth(client, "guardian", "guardian123")
    # PROP-PASSED id=2 先入队再口头否决，验证提案详情联查封口
    enq = client.post(
        "/api/timelock/enqueue",
        headers=h,
        json={"code": f"TL-JOIN-{int(time.time() * 1_000_000)}", "proposal_id": 2},
    )
    assert enq.status_code == 200, enq.text
    code = f"VETO-JOIN-{int(time.time() * 1_000_000)}"
    assert (
        client.post(
            "/api/veto",
            headers=hg,
            json={"code": code, "proposal_id": 2, "reason": "详情联查"},
        ).status_code
        == 200
    )
    d = client.get("/api/proposals/2", headers=h).json()
    assert d["status"] == "vetoed"
    assert d["sealed"] is True
    assert d["veto"] and d["veto"]["code"] == code
    assert all(q["status"] not in ("queued", "ready") for q in d["timelock"])
