"""旧号定位与历史材料视图测试：52 笔窗口、按号单行取回、签回唯一槽位、
撤回证据、同文近邻只读、复核清单同步与错误码区分。"""
import pytest
from fastapi.testclient import TestClient

from app.history import HistoryError, HistoryService
from app.main import app
from app.routers.history import get_service

NO = "FK-20261120-0001"
TWIN = "FK-20261207-0052"


@pytest.fixture()
def svc(tmp_path):
    service = HistoryService(str(tmp_path / "triage.sqlite3"))
    return service


@pytest.fixture()
def client(svc):
    app.dependency_overrides[get_service] = lambda: svc
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


class TestSeedWindow:
    def test_exactly_52_and_recent_window_50(self, svc):
        state = svc.state()
        assert state["seed_version"] == "history-20261208-v1"
        assert state["total_feedback"] == 52
        assert state["recent_window"] == 50
        assert state["recent_count"] == 50
        assert state["canonical_id"] == 1
        assert state["canonical_in_recent"] is False

    def test_recent_list_is_newest_50_with_twin_first(self, svc):
        recent = svc.recent()
        assert len(recent["items"]) == 50
        assert recent["total"] == 52
        assert recent["items"][0]["feedback_no"] == TWIN
        nos = [row["feedback_no"] for row in recent["items"]]
        assert NO not in nos
        assert TWIN in nos

    def test_lookup_by_number_and_numeric_id(self, svc):
        row = svc.get_by_no(NO)
        assert row is not None
        assert row["id"] == 1
        assert row["model_version"] == "Sentiment-Light-v1.0"
        assert row["original_label"] == "负面"
        assert row["score"] == pytest.approx(0.4011, abs=0.001)
        assert svc.get_by_no("1")["feedback_no"] == NO
        assert svc.get_by_no("FK-NOPE") is None


class TestMaterialView:
    def test_material_sections_and_order(self, svc):
        m = svc.material(NO)
        assert m is not None
        assert m["window"]["in_recent_window"] is False
        # 证据按原始研判次序：原件 → Top1 已签近邻 → Top2 已撤回近邻
        assert [e["evidence_no"] for e in m["evidence"]] == ["EV-001", "EV-002", "EV-003"]
        assert m["evidence"][1]["status"] == "已签"
        assert m["evidence"][2]["status"] == "已撤回"
        # 明确列出哪份摘要已撤回
        assert [s["summary_no"] for s in m["withdrawn_summaries"]] == ["SUM-20261121-02"]
        withdrawn = m["withdrawn_summaries"][0]
        assert withdrawn["usable_as_then_basis"] == 0
        assert withdrawn["withdrawn_at"]
        # 同文新记录作为只读近邻
        assert len(m["same_text_neighbors"]) == 1
        neighbor = m["same_text_neighbors"][0]
        assert neighbor["feedback_no"] == TWIN
        assert neighbor["readonly"] is True
        assert neighbor["text"] == m["original"]["text"]
        # 可办理记录按原始研判次序
        assert [a["seq"] for a in m["actions"]] == [1, 2, 3]
        assert m["actions"][2]["post"] == "信源核验岗"
        assert m["actions"][2]["owner"] == "王芳"
        # 下一次模型调用留痕指向旧号意见
        trace = m["next_usage"]["traces"][0]
        assert trace["used_feedback_no"] == NO
        assert trace["similarity"] == 1.0
        assert m["next_usage"]["live"]["matched_feedback_no"] == NO

    def test_qualification_cross_check(self, svc):
        zhihu = svc.qualification("QUAL-SRC-ZHIHU")
        assert zhihu["status"] == "待核验"
        assert zhihu["check"]["verified"] is False
        weibo = svc.qualification("QUAL-SRC-WEIBO")
        assert weibo["check"]["verified"] is True


class TestSignBackGuardrails:
    def _payload(self, request_id="REQ-T1", channel="desk", operator="陈默", post="研判台"):
        return {
            "label": "负面",
            "opinion": "核对原件与 SUM-01 后同意维持负面，交回签回意见。",
            "operator": operator,
            "post": post,
            "channel": channel,
            "request_id": request_id,
            "evidence_refs": ["EV-001", "EV-002"],
        }

    def test_sign_writes_original_and_syncs_checklist(self, svc):
        result = svc.sign_back(NO, self._payload())
        assert result["duplicated"] is False
        material = result["material"]
        assert material["feedback_no"] == NO
        assert material["status"] == "可入训"
        assert material["trainable"] == 1
        # 原件行被回写，同文新记录标签不被改动
        row = svc.get_by_no(NO)
        assert row["signed_material_no"] == material["material_no"]
        twin = svc.get_by_no(TWIN)
        assert twin["reviewed"] is None
        assert twin["signed_material_no"] is None
        # 复核清单同步（workbench task 模块按舆情编号更新/登记）
        checklist = result["checklist"]
        assert checklist["舆情编号"] == NO
        assert checklist["复核结论"]
        assert checklist["status"] == "已确认"

    def test_same_request_retry_is_idempotent(self, svc):
        first = svc.sign_back(NO, self._payload("REQ-SAME"))
        second = svc.sign_back(NO, self._payload("REQ-SAME"))
        assert first["material"]["material_no"] == second["material"]["material_no"]
        assert second["duplicated"] is True
        with svc.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) c FROM history_sign_material WHERE feedback_no=?", (NO,)
            ).fetchone()["c"]
        assert count == 1

    def test_second_channel_sign_rejected_409(self, svc):
        svc.sign_back(NO, self._payload("REQ-DESK"))
        with pytest.raises(HistoryError) as exc:
            svc.sign_back(NO, self._payload("REQ-OFF", channel="offline", operator="周岚", post="离线复查岗"))
        assert exc.value.status_code == 409
        assert exc.value.code == "DUPLICATE_SIGNBACK"
        assert exc.value.extra["material"]["material_no"]
        with svc.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) c FROM history_sign_material WHERE feedback_no=?", (NO,)
            ).fetchone()["c"]
        assert count == 1

    def test_sign_missing_no_404_and_bad_label_422(self, svc):
        with pytest.raises(HistoryError) as exc:
            svc.sign_back("FK-MISSING", self._payload())
        assert exc.value.status_code == 404
        assert exc.value.code == "FEEDBACK_NOT_FOUND"
        bad = self._payload("REQ-BAD")
        bad["label"] = "不存在"
        with pytest.raises(HistoryError) as exc2:
            svc.sign_back(NO, bad)
        assert exc2.value.status_code == 422

    def test_receipt_and_supplement(self, svc):
        receipt = svc.receive_package(NO, {"receiver": "陈默", "post": "研判台"})
        assert receipt["receipt"]["receiver"] == "陈默"
        assert receipt["receipt"]["item_count"] > 0
        supp = svc.update_supplement(NO, {
            "supplement_no": "SUPP-20261125-01", "status": "已补件", "operator": "王芳",
        })
        assert supp["supplement"]["status"] == "已补件"
        m = svc.material(NO)
        assert m["receipt"] is not None
        assert m["actions"][2]["live_status"].startswith("已补件")


class TestHistoryAPI:
    def test_api_lookup_404_has_code(self, client):
        resp = client.get("/api/triage/feedback/by-no/FK-NOPE")
        assert resp.status_code == 404
        assert resp.json()["code"] == "FEEDBACK_NOT_FOUND"

    def test_api_material_and_aliases(self, client):
        resp = client.get(f"/api/history/feedback/{NO}/material")
        assert resp.status_code == 200
        assert resp.json()["feedback_no"] == NO
        resp2 = client.get(f"/api/triage/feedback/{NO}/material")
        assert resp2.status_code == 200
        resp3 = client.get("/api/triage/feedback/by-no/1")
        assert resp3.status_code == 200
        assert resp3.json()["item"]["feedback_no"] == NO

    def test_api_sign_then_conflict(self, client):
        body = {"label": "负面", "opinion": "接口签回测试意见。", "operator": "陈默",
                "post": "研判台", "channel": "desk", "request_id": "REQ-API-1"}
        r1 = client.post(f"/api/history/feedback/{NO}/sign", json=body)
        assert r1.status_code == 201
        assert r1.json()["material"]["material_no"]
        r2 = client.post(f"/api/triage/feedback/{NO}/sign",
                         json={**body, "request_id": "REQ-API-2", "channel": "offline",
                               "operator": "周岚", "post": "离线复查岗"})
        assert r2.status_code == 409
        assert r2.json()["code"] == "DUPLICATE_SIGNBACK"

    def test_api_retry_same_request_returns_duplicated(self, client):
        body = {"label": "负面", "opinion": "重试幂等测试。", "request_id": "REQ-API-IDEM"}
        r1 = client.post(f"/api/history/feedback/{NO}/sign", json=body)
        assert r1.status_code == 201
        r2 = client.post(f"/api/history/feedback/{NO}/sign", json=body)
        assert r2.status_code == 200
        assert r2.json()["duplicated"] is True

    def test_api_state(self, client):
        resp = client.get("/api/history/state")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_feedback"] == 52
        assert data["canonical_in_recent"] is False
