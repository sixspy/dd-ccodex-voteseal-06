"""监护否决互斥锁压：并发抢 race_guardian_veto:{id}，只许一路成功。

用法：
    PYTHONPATH=backend python scripts/race_guardian_veto.py [并发数] [轮数]

每轮造一个 voting 提案，N 路同时提交否决；断言恰好 1 路 200，
其余 409 且只留争用痕，最终提案 vetoed、绑定时锁 vetoed。
退出码非 0 表示互斥失守。
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "race_guardian_veto.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()
dbmod.init_db()

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402


def auth(client, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def voting_proposal(client, h) -> int:
    tag = f"{int(time.time() * 1_000_000)}"
    snap = client.post(
        "/api/snapshots",
        headers=h,
        json={"code": f"SNAP-RACE-{tag}", "council_id": 1, "block_label": f"b-{tag}"},
    ).json()
    client.post(f"/api/snapshots/{snap['id']}/freeze", headers=h)
    prop = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": f"PROP-RACE-{tag}",
            "council_id": 1,
            "title": "锁压否决",
            "body": "race",
            "calldata_digest": f"cd_race_{tag}",
        },
    ).json()
    client.post(
        f"/api/proposals/{prop['id']}/publish",
        headers=h,
        json={"snapshot_id": snap["id"], "voting_secs": 60},
    )
    return prop["id"]


def one_round(client, ha, hg, workers: int) -> bool:
    pid = voting_proposal(client, ha)
    tag = int(time.time() * 1_000_000)
    results: list[int | None] = [None] * workers
    barrier = threading.Barrier(workers)

    def worker(i: int) -> None:
        barrier.wait()
        r = client.post(
            "/api/veto",
            headers=hg,
            json={"code": f"VETO-RACE-{tag}-{i}", "proposal_id": pid, "reason": f"w{i}"},
        )
        results[i] = r.status_code

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    ok = results.count(200)
    conflict = results.count(409)
    records = [x for x in client.get("/api/veto", headers=hg).json() if x["proposal_id"] == pid]
    state = client.get(f"/api/proposals/{pid}", headers=ha).json()["status"]

    good = ok == 1 and conflict == workers - 1 and len(records) == 1 and state == "vetoed"
    print(
        f"proposal={pid} 200={ok} 409={conflict} records={len(records)} state={state} "
        f"-> {'OK' if good else 'FAIL'}"
    )
    return good


def main() -> int:
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    failed = 0
    with TestClient(app) as client:
        ha = auth(client, "admin", "admin123")
        hg = auth(client, "guardian", "guardian123")
        for i in range(rounds):
            print(f"-- round {i + 1}/{rounds} workers={workers}")
            if not one_round(client, ha, hg, workers):
                failed += 1
    print(f"RESULT: {'PASS' if failed == 0 else 'FAIL'} ({failed} failed rounds)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
