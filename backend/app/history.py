"""旧号定位与历史材料领域服务。

数据落在研判台同一个 SQLite（``TRIAGE_DB``，默认 ``runtime/triage.sqlite3``），
这样 ``/api/triage/recent`` 的 50 笔窗口与按号取回读取的是同一批反馈；
签回结果再同步到 ``workbench.sqlite3`` 的 ``task`` 复核清单。

核心不变量：

* 按反馈号是单行精确定位（``WHERE feedback_no=?``），绝不翻页拉取历史；
* 同一旧号在 ``history_sign_material`` 中只有唯一槽位，两端都可发起恢复，
  但第二次不同请求的签回返回 409，绝不签出两份可入训材料；
* 同文近邻只作只读对照，签回只写回反馈号对应的那一行。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from app.history_seed import (
    CANONICAL_NO,
    SEED_VERSION,
    build_feedback_rows,
    build_story_tables,
)
from app.triage_feature import SAMPLES, classify

RECENT_WINDOW = 50
BUSINESS_TODAY = "2026-12-08"


class HistoryError(Exception):
    """带稳定业务码的接口错误，路由层据此返回 HTTP 状态。"""

    def __init__(self, status_code: int, code: str, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}


def _db_path() -> str:
    return os.environ.get("HISTORY_DB") or os.environ.get("TRIAGE_DB") or "runtime/triage.sqlite3"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(value: Any, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default


class HistoryService:
    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or _db_path()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.ensure_schema()
        self.seed_if_needed()

    # ------------------------------------------------------------------ schema
    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def ensure_schema(self, db: sqlite3.Connection | None = None) -> None:
        own = db is None
        db = db or self.connect()
        try:
            # 与 triage_feature.connect 的 feedback 表同源，并带上旧号定位所需列。
            db.execute(
                "CREATE TABLE IF NOT EXISTS feedback ("
                "id INTEGER PRIMARY KEY, "
                "text TEXT NOT NULL, "
                "suggested TEXT, score REAL, example TEXT, "
                "reviewed TEXT, confidence_correction REAL, "
                "feedback_no TEXT, predicted_at TEXT, model_version TEXT, "
                "original_label TEXT, original_reviewer TEXT, "
                "source_ref TEXT, post TEXT, signed_material_no TEXT)"
            )
            existing = {row[1] for row in db.execute("PRAGMA table_info(feedback)")}
            additions = {
                "feedback_no": "TEXT",
                "predicted_at": "TEXT",
                "model_version": "TEXT",
                "original_label": "TEXT",
                "original_reviewer": "TEXT",
                "source_ref": "TEXT",
                "post": "TEXT",
                "signed_material_no": "TEXT",
            }
            for column, decl in additions.items():
                if column not in existing:
                    db.execute(f"ALTER TABLE feedback ADD COLUMN {column} {decl}")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_feedback_no ON feedback(feedback_no)")
            db.execute("CREATE TABLE IF NOT EXISTS history_meta (key TEXT PRIMARY KEY, value TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_qualification ("
                "qual_key TEXT PRIMARY KEY, scope TEXT, post TEXT, holder TEXT, "
                "source_name TEXT, source_ref TEXT, verify_no TEXT, checked_at TEXT, "
                "status TEXT, detail TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_evidence ("
                "evidence_no TEXT PRIMARY KEY, feedback_no TEXT NOT NULL, seq INTEGER, "
                "kind TEXT, title TEXT, ref_no TEXT, text TEXT, score REAL, label TEXT, "
                "model_version TEXT, holder_post TEXT, signer TEXT, signed_at TEXT, "
                "status TEXT, source_ref TEXT, qual_key TEXT, usable_as_basis INTEGER, "
                "payload TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_summary ("
                "summary_no TEXT PRIMARY KEY, feedback_no TEXT, sample_ref TEXT, title TEXT, "
                "text TEXT, label TEXT, holder_post TEXT, signer TEXT, signed_at TEXT, "
                "status TEXT, withdrawn_at TEXT, withdraw_reason TEXT, source_ref TEXT, "
                "qual_key TEXT, historical_copy INTEGER, usable_as_then_basis INTEGER)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_supplement ("
                "supplement_no TEXT PRIMARY KEY, feedback_no TEXT, title TEXT, post TEXT, "
                "owner TEXT, status TEXT, created_at TEXT, updated_at TEXT, note TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_action ("
                "action_no TEXT PRIMARY KEY, feedback_no TEXT, seq INTEGER, record_type TEXT, "
                "title TEXT, ref_no TEXT, post TEXT, owner TEXT, seed_status TEXT, "
                "action_key TEXT, qual_key TEXT, detail TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_sign_material ("
                "material_no TEXT PRIMARY KEY, feedback_no TEXT NOT NULL UNIQUE, "
                "request_id TEXT UNIQUE, label TEXT, opinion TEXT, operator TEXT, post TEXT, "
                "channel TEXT, evidence_refs TEXT, qual_key TEXT, signed_at TEXT, "
                "trainable INTEGER DEFAULT 1, status TEXT DEFAULT '可入训')"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_receipt ("
                "feedback_no TEXT PRIMARY KEY, receiver TEXT, post TEXT, received_at TEXT, "
                "item_count INTEGER, manifest_hash TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history_usage_trace ("
                "trace_no TEXT PRIMARY KEY, feedback_no TEXT, seq INTEGER, event TEXT, "
                "predicted_at TEXT, model_version TEXT, input_ref TEXT, used_feedback_no TEXT, "
                "used_summary_no TEXT, label TEXT, matched_text TEXT, similarity REAL, note TEXT)"
            )
            if own:
                db.commit()
        finally:
            if own:
                db.close()

    # -------------------------------------------------------------------- seed
    def seed_if_needed(self, force: bool = False) -> bool:
        with closing(self.connect()) as db, db:
            self.ensure_schema(db)
            row = db.execute(
                "SELECT value FROM history_meta WHERE key='seed_version'"
            ).fetchone()
            if not force and row is not None and row["value"] == SEED_VERSION:
                return False
            self._write_seed(db)
            db.execute(
                "INSERT INTO history_meta(key,value) VALUES('seed_version',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (SEED_VERSION,),
            )
            db.execute(
                "INSERT INTO history_meta(key,value) VALUES('canonical_no',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (CANONICAL_NO,),
            )
        return True

    def reset(self) -> dict[str, Any]:
        self.seed_if_needed(force=True)
        return self.state()

    def _write_seed(self, db: sqlite3.Connection) -> None:
        for table in (
            "history_usage_trace",
            "history_receipt",
            "history_sign_material",
            "history_action",
            "history_supplement",
            "history_summary",
            "history_evidence",
            "history_qualification",
            "feedback",
        ):
            db.execute(f"DELETE FROM {table}")

        rows = build_feedback_rows()
        canonical = next(row for row in rows if row["feedback_no"] == CANONICAL_NO)
        story = build_story_tables(canonical)

        for row in rows:
            story_meta = row.pop("_story", None)
            db.execute(
                "INSERT INTO feedback (id,text,suggested,score,example,reviewed,"
                "confidence_correction,feedback_no,predicted_at,model_version,"
                "original_label,original_reviewer,source_ref,post,signed_material_no) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    row["id"], row["text"], row["suggested"], row["score"], row["example"],
                    row["reviewed"], row["confidence_correction"], row["feedback_no"],
                    row["predicted_at"], row["model_version"], row["original_label"],
                    row["original_reviewer"], row["source_ref"], row["post"],
                    row["signed_material_no"],
                ),
            )
            # _story 仅用于构造证据，不落 feedback 表。
            _ = story_meta

        for item in story["qualifications"]:
            db.execute(
                "INSERT INTO history_qualification VALUES (?,?,?,?,?,?,?,?,?,?)",
                (item["qual_key"], item["scope"], item["post"], item["holder"],
                 item["source_name"], item["source_ref"], item["verify_no"],
                 item["checked_at"], item["status"], item["detail"]),
            )
        for item in story["evidence"]:
            db.execute(
                "INSERT INTO history_evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item["evidence_no"], item["feedback_no"], item["seq"], item["kind"],
                 item["title"], item["ref_no"], item["text"], item["score"], item["label"],
                 item["model_version"], item["holder_post"], item["signer"], item["signed_at"],
                 item["status"], item["source_ref"], item["qual_key"],
                 item["usable_as_basis"], _dumps(item.get("payload", {}))),
            )
        for item in story["summaries"]:
            db.execute(
                "INSERT INTO history_summary VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item["summary_no"], item["feedback_no"], item["sample_ref"], item["title"],
                 item["text"], item["label"], item["holder_post"], item["signer"],
                 item["signed_at"], item["status"], item["withdrawn_at"],
                 item["withdraw_reason"], item["source_ref"], item["qual_key"],
                 item["historical_copy"], item["usable_as_then_basis"]),
            )
        for item in story["supplements"]:
            db.execute(
                "INSERT INTO history_supplement VALUES (?,?,?,?,?,?,?,?,?)",
                (item["supplement_no"], item["feedback_no"], item["title"], item["post"],
                 item["owner"], item["status"], item["created_at"], item["updated_at"],
                 item["note"]),
            )
        for item in story["actions"]:
            db.execute(
                "INSERT INTO history_action VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (item["action_no"], item["feedback_no"], item["seq"], item["record_type"],
                 item["title"], item["ref_no"], item["post"], item["owner"],
                 item["seed_status"], item["action_key"], item["qual_key"], item["detail"]),
            )
        for item in story["usage_traces"]:
            db.execute(
                "INSERT INTO history_usage_trace VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item["trace_no"], item["feedback_no"], item["seq"], item["event"],
                 item["predicted_at"], item["model_version"], item["input_ref"],
                 item["used_feedback_no"], item["used_summary_no"], item["label"],
                 item["matched_text"], item["similarity"], item["note"]),
            )

    # ------------------------------------------------------------------ queries
    def state(self) -> dict[str, Any]:
        with closing(self.connect()) as db:
            total = db.execute("SELECT COUNT(*) AS c FROM feedback").fetchone()["c"]
            seeded = db.execute(
                "SELECT value FROM history_meta WHERE key='seed_version'"
            ).fetchone()
            canonical = self._get_row(db, CANONICAL_NO)
            recent_ids = [
                r["id"]
                for r in db.execute("SELECT id FROM feedback ORDER BY id DESC LIMIT ?", (RECENT_WINDOW,))
            ]
        return {
            "seed_version": seeded["value"] if seeded else None,
            "total_feedback": total,
            "recent_window": RECENT_WINDOW,
            "recent_count": min(total, RECENT_WINDOW),
            "canonical_no": CANONICAL_NO,
            "canonical_id": canonical["id"] if canonical else None,
            "canonical_in_recent": bool(canonical and canonical["id"] in recent_ids),
            "window_outside_count": max(0, total - RECENT_WINDOW),
        }

    @staticmethod
    def _get_row(db: sqlite3.Connection, feedback_no: str) -> dict[str, Any] | None:
        no = str(feedback_no or "").strip()
        if not no:
            return None
        row = db.execute("SELECT * FROM feedback WHERE feedback_no=?", (no,)).fetchone()
        if row is None and no.isdigit():
            row = db.execute("SELECT * FROM feedback WHERE id=?", (int(no),)).fetchone()
        return dict(row) if row else None

    def get_by_no(self, feedback_no: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            return self._get_row(db, feedback_no)

    def recent(self, limit: int = RECENT_WINDOW) -> dict[str, Any]:
        with closing(self.connect()) as db:
            total = db.execute("SELECT COUNT(*) AS c FROM feedback").fetchone()["c"]
            rows = [dict(r) for r in db.execute(
                "SELECT * FROM feedback ORDER BY id DESC LIMIT ?", (limit,)
            )]
        return {"items": rows, "total": total, "limit": limit}

    def _qualification_map(self, db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for row in db.execute("SELECT * FROM history_qualification ORDER BY qual_key"):
            qual = dict(row)
            qual["check"] = self._source_check(qual)
            result[qual["qual_key"]] = qual
        return result

    @staticmethod
    def _source_check(qual: dict[str, Any]) -> dict[str, Any]:
        """操作资格回到相应来源核验：交叉读取工作台 source / verify 模块。"""
        check: dict[str, Any] = {"source_record": None, "verify_record": None, "verified": False, "reasons": []}
        try:
            from app.store import store

            source_rows = store.rows("source")
            verify_rows = store.rows("verify")
        except Exception:  # 工作台库不可用时不阻断材料读取
            return check

        source = next((r for r in source_rows if r.get("源名称") == qual.get("source_name")), None)
        if source:
            check["source_record"] = {
                "id": source.get("id"),
                "源名称": source.get("源名称"),
                "status": source.get("status"),
                "是否启用": source.get("是否启用"),
                "负责人": source.get("负责人"),
            }
            if source.get("status") == "已确认" and source.get("是否启用") == "是":
                check["reasons"].append("来源已确认且启用")
            else:
                check["reasons"].append(f"来源状态为「{source.get('status')}」、启用={source.get('是否启用')}")

        verify_no = qual.get("verify_no")
        verify = next((r for r in verify_rows if r.get("信息源编号") == verify_no), None)
        if verify:
            next_check = str(verify.get("下次核验") or "")
            overdue = bool(next_check) and next_check[:10] < BUSINESS_TODAY
            check["verify_record"] = {
                "信息源编号": verify.get("信息源编号"),
                "核验日期": verify.get("核验日期"),
                "可信度评级": verify.get("可信度评级"),
                "核验人": verify.get("核验人"),
                "下次核验": verify.get("下次核验"),
                "overdue": overdue,
            }
            check["reasons"].append(
                f"核验记录 {verify_no}：可信度 {verify.get('可信度评级')}，核验人 {verify.get('核验人')}"
                + ("，下次核验已到期需回源复核" if overdue else "")
            )

        registry_ok = qual.get("status") == "有效"
        source_ok = check["source_record"] is None or (
            check["source_record"].get("status") == "已确认"
            and check["source_record"].get("是否启用") == "是"
        )
        check["verified"] = bool(registry_ok and source_ok)
        return check

    def qualification(self, qual_key: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT * FROM history_qualification WHERE qual_key=?", (qual_key,)
            ).fetchone()
            if row is None:
                return None
            qual = dict(row)
            qual["check"] = self._source_check(qual)
            return qual

    def _live_next_usage(self, db: sqlite3.Connection, original: dict[str, Any]) -> dict[str, Any]:
        """按当前已签意见重建分类语料，实跑一次分类，回答「下一次实际用哪份意见」。"""
        corpus: dict[str, str] = {
            sample: label for label, samples in SAMPLES.items() for sample in samples
        }
        text_owner: dict[str, str] = {}
        for row in db.execute(
            "SELECT id,text,reviewed,feedback_no FROM feedback "
            "WHERE reviewed IS NOT NULL AND reviewed != '' ORDER BY id"
        ):
            corpus[row["text"]] = row["reviewed"]
            text_owner[row["text"]] = row["feedback_no"] or f"feedback-id={row['id']}"
        label, score, matched = classify(original["text"], [(k, s) for s, k in corpus.items()])
        return {
            "engine": "local-tfidf-cosine",
            "model_version": "Sentiment-Light-v1.0 / 本地 TF-IDF 分类器",
            "query_text": original["text"],
            "used_label": label,
            "score": score,
            "matched_text": matched,
            "matched_feedback_no": text_owner.get(matched) if matched else None,
            "current_no_reviewed": original.get("reviewed"),
            "note": "语料包含该旧号当前签回标签；若签回改变标签，下一次同文调用即采用新意见。",
        }

    def material(self, feedback_no: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            original = self._get_row(db, feedback_no)
            if original is None:
                return None

            evidence = [dict(r) for r in db.execute(
                "SELECT * FROM history_evidence WHERE feedback_no=? ORDER BY seq", (original["feedback_no"],)
            )]
            for item in evidence:
                item["payload"] = _loads(item.get("payload"), {})

            summaries = [dict(r) for r in db.execute(
                "SELECT * FROM history_summary WHERE feedback_no=? ORDER BY signed_at",
                (original["feedback_no"],),
            )]
            withdrawn = [s for s in summaries if s.get("status") == "已撤回"]

            neighbors = [
                dict(r) for r in db.execute(
                    "SELECT id,feedback_no,text,suggested,score,example,reviewed,"
                    "original_label,model_version,predicted_at,post FROM feedback "
                    "WHERE text=? AND feedback_no IS NOT NULL AND feedback_no!=? ORDER BY id",
                    (original["text"], original["feedback_no"]),
                )
            ]
            for neighbor in neighbors:
                neighbor["readonly"] = True
                neighbor["readonly_reason"] = "同文近邻仅供对照；旧号定位/签回按反馈号精确写回，不能借旧号改动它的标签。"

            actions = [dict(r) for r in db.execute(
                "SELECT * FROM history_action WHERE feedback_no=? ORDER BY seq", (original["feedback_no"],)
            )]
            supplements = [dict(r) for r in db.execute(
                "SELECT * FROM history_supplement WHERE feedback_no=? ORDER BY created_at",
                (original["feedback_no"],),
            )]
            qualifications = self._qualification_map(db)
            traces = [dict(r) for r in db.execute(
                "SELECT * FROM history_usage_trace WHERE feedback_no=? ORDER BY seq",
                (original["feedback_no"],),
            )]
            materials = [dict(r) for r in db.execute(
                "SELECT * FROM history_sign_material WHERE feedback_no=? ORDER BY signed_at",
                (original["feedback_no"],),
            )]
            receipt_row = db.execute(
                "SELECT * FROM history_receipt WHERE feedback_no=?", (original["feedback_no"],)
            ).fetchone()
            receipt = dict(receipt_row) if receipt_row else None
            total = db.execute("SELECT COUNT(*) AS c FROM feedback").fetchone()["c"]
            recent_ids = [
                r["id"] for r in db.execute(
                    "SELECT id FROM feedback ORDER BY id DESC LIMIT ?", (RECENT_WINDOW,)
                )
            ]
            live_usage = self._live_next_usage(db, original)

        # 动作队列叠加实时状态（原始研判次序由 seq 固定）。
        ledger = materials[0] if materials else None
        for action in actions:
            action["live_status"] = action["seed_status"]
            action["qualification"] = qualifications.get(action.get("qual_key"), {})
            if action["action_key"] == "signback" and ledger:
                action["live_status"] = f"已签回：{ledger['material_no']}（{ledger['operator']}·{ledger['post']}）"
            elif action["action_key"] == "offline_sign" and ledger:
                if ledger["channel"] == "offline":
                    action["live_status"] = f"已交回：{ledger['material_no']}（{ledger['operator']}）"
                else:
                    action["live_status"] = (
                        f"唯一材料槽已由{ledger['post']} {ledger['operator']}签出 {ledger['material_no']}；"
                        "离线端可恢复但不得再签第二份"
                    )
            elif action["action_key"] == "supplement":
                supp = next((s for s in supplements if s["supplement_no"] == action["ref_no"]), None)
                if supp:
                    action["live_status"] = f"{supp['status']}（{supp['post']}·{supp['owner']}）"

        for item in evidence:
            item["qualification"] = qualifications.get(item.get("qual_key"), {})
        for item in summaries:
            item["qualification"] = qualifications.get(item.get("qual_key"), {})
        qual_list = [qualifications[key] for key in sorted(qualifications)]

        checklist = self._checklist_snapshot(original["feedback_no"])

        manifest_parts = [original["feedback_no"], SEED_VERSION]
        manifest_parts.extend(e["evidence_no"] for e in evidence)
        manifest_parts.extend(a["action_no"] for a in actions)
        manifest_hash = _sha256("|".join(manifest_parts))

        original_view = {
            "id": original["id"],
            "feedback_no": original["feedback_no"],
            "text": original["text"],
            "suggested": original["suggested"],
            "score": original["score"],
            "example": original["example"],
            "reviewed": original["reviewed"],
            "original_label": original.get("original_label"),
            "original_reviewer": original.get("original_reviewer"),
            "model_version": original.get("model_version"),
            "predicted_at": original.get("predicted_at"),
            "post": original.get("post"),
            "source_ref": original.get("source_ref"),
            "signed_material_no": original.get("signed_material_no"),
            "identity": {
                "text_sha256": _sha256(original["text"]),
                "resolved_by": "feedback_no",
                "archive_intact": True,
            },
        }

        return {
            "ok": True,
            "feedback_no": original["feedback_no"],
            "generated_at": _now(),
            "seed_version": SEED_VERSION,
            "manifest_hash": manifest_hash,
            "window": {
                "recent_limit": RECENT_WINDOW,
                "total_feedback": total,
                "in_recent_window": original["id"] in recent_ids,
                "reason": "近期列表固定按 id 倒序取 50 条；旧号仅在提交查询时单行读取。",
            },
            "original": original_view,
            "evidence": evidence,
            "summaries": summaries,
            "withdrawn_summaries": withdrawn,
            "same_text_neighbors": neighbors,
            "actions": actions,
            "supplements": supplements,
            "qualifications": qual_list,
            "next_usage": {"traces": traces, "live": live_usage},
            "sign_materials": materials,
            "receipt": receipt,
            "checklist": checklist,
        }

    # ------------------------------------------------------------- checklist sync
    @staticmethod
    def _checklist_snapshot(feedback_no: str) -> dict[str, Any] | None:
        try:
            from app.store import store

            for row in store.rows("task"):
                if row.get("舆情编号") == feedback_no:
                    return {
                        "module": "task",
                        "task_id": row.get("id"),
                        "任务编号": row.get("任务编号"),
                        "舆情编号": row.get("舆情编号"),
                        "status": row.get("status"),
                        "分派人员": row.get("分派人员"),
                        "完成时间": row.get("完成时间"),
                        "复核结论": row.get("复核结论"),
                        "synced": bool(row.get("复核结论")),
                    }
        except Exception:
            return None
        return None

    def sync_checklist(
        self, feedback_no: str, label: str, opinion: str, operator: str,
        post: str, signed_at: str, material_no: str,
    ) -> dict[str, Any]:
        """把签回结果写入复核清单（workbench 的 task 模块），按反馈号幂等更新。"""
        from app.store import store

        with store.edit("task"):
            rows = store.rows("task")
            target = next((r for r in rows if r.get("舆情编号") == feedback_no), None)
            if target is None:
                new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
                target = {
                    "id": new_id,
                    "status": "已确认",
                    "pending": False,
                    "abnormal": False,
                    "任务编号": f"TASK-{feedback_no.replace('FK-', '').replace('-', '')}",
                    "舆情编号": feedback_no,
                    "复核原因": "旧号按号定位后的签回结果同步",
                    "分派人员": f"{operator}（{post}）",
                    "分派时间": signed_at,
                    "完成时间": signed_at,
                    "复核结论": opinion,
                    "签回标签": label,
                    "签回材料": material_no,
                }
                rows.append(target)
            else:
                target["复核结论"] = opinion
                target["完成时间"] = signed_at
                target["status"] = "已确认"
                target["pending"] = False
                target["abnormal"] = False
                target["签回标签"] = label
                target["签回材料"] = material_no
                if not target.get("分派人员"):
                    target["分派人员"] = f"{operator}（{post}）"
            return dict(target)

    # ------------------------------------------------------------------- sign
    def sign_back(self, feedback_no: str, payload: dict[str, Any]) -> dict[str, Any]:
        no = str(feedback_no or "").strip()
        label = str(payload.get("label") or "").strip()
        opinion = str(payload.get("opinion") or "").strip()
        operator = str(payload.get("operator") or "经办人").strip()
        post = str(payload.get("post") or "研判台").strip()
        channel = str(payload.get("channel") or "desk").strip()
        request_id = str(payload.get("request_id") or "").strip()
        evidence_refs = payload.get("evidence_refs") or []

        if label not in SAMPLES:
            raise HistoryError(422, "INVALID_LABEL", f"未知情感类别：{label}（允许：{'、'.join(SAMPLES)}）")
        if not opinion:
            raise HistoryError(422, "EMPTY_OPINION", "签回意见不能为空")

        with closing(self.connect()) as db, db:
            original = self._get_row(db, no)
            if original is None:
                raise HistoryError(404, "FEEDBACK_NOT_FOUND", f"查无反馈编号 {no} 的历史记录")

            qual_key = None
            qual_row = db.execute(
                "SELECT * FROM history_qualification WHERE scope='post' AND post=?", (post,)
            ).fetchone()
            if qual_row is not None:
                qual = dict(qual_row)
                qual_key = qual["qual_key"]
                if qual.get("status") == "已失效":
                    raise HistoryError(
                        403, "QUALIFICATION_INVALID",
                        f"岗位「{post}」的操作资格已失效，须回到来源重新核验后再签回",
                        {"qualification": qual},
                    )

            existing = db.execute(
                "SELECT * FROM history_sign_material WHERE feedback_no=?", (original["feedback_no"],)
            ).fetchone()
            if existing is not None:
                existing_mat = dict(existing)
                # 同一请求重试（如签回响应中断后用同一 request_id 重发）：幂等返回。
                if request_id and existing_mat.get("request_id") == request_id:
                    refreshed = self._get_row(db, original["feedback_no"])
                    return {
                        "ok": True,
                        "duplicated": True,
                        "message": f"同一签回请求已登记为 {existing_mat['material_no']}，无需重复签出",
                        "material": existing_mat,
                        "original": refreshed,
                        "checklist": self._checklist_snapshot(original["feedback_no"]),
                    }
                raise HistoryError(
                    409,
                    "DUPLICATE_SIGNBACK",
                    f"同一旧号 {original['feedback_no']} 已签出可入训材料 {existing_mat['material_no']}"
                    f"（{existing_mat['post']}·{existing_mat['operator']}）；两端均可恢复，但不得签出两份",
                    {"material": existing_mat},
                )

            if not request_id:
                request_id = f"REQ-{datetime.now().strftime('%Y%m%d%H%M%S')}-{_sha256(no + opinion + operator)[:10]}"

            suffix = original["feedback_no"].split("-")[-1]
            date_part = "".join(ch for ch in original["feedback_no"] if ch.isdigit())[:8]
            material_no = f"MAT-{date_part}-{suffix}"
            signed_at = _now()
            try:
                db.execute(
                    "INSERT INTO history_sign_material ("
                    "material_no,feedback_no,request_id,label,opinion,operator,post,channel,"
                    "evidence_refs,qual_key,signed_at,trainable,status) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,1,'可入训')",
                    (material_no, original["feedback_no"], request_id, label, opinion,
                     operator, post, channel, _dumps(evidence_refs), qual_key, signed_at),
                )
            except sqlite3.IntegrityError as exc:
                raise HistoryError(409, "DUPLICATE_SIGNBACK", "该旧号或请求已存在签出材料", {}) from exc

            # 回写原件行：只更新反馈号精确定位的那一行，同文近邻不受影响。
            db.execute(
                "UPDATE feedback SET reviewed=?, signed_material_no=? WHERE feedback_no=?",
                (label, material_no, original["feedback_no"]),
            )
            material = dict(db.execute(
                "SELECT * FROM history_sign_material WHERE material_no=?", (material_no,)
            ).fetchone())
            refreshed = self._get_row(db, original["feedback_no"])

        checklist = self.sync_checklist(
            original["feedback_no"], label, opinion, operator, post, signed_at, material_no
        )
        return {
            "ok": True,
            "duplicated": False,
            "message": f"签回已登记：可入训材料 {material_no} 已生成，结果已同步复核清单 {checklist.get('任务编号')}",
            "material": material,
            "original": {
                "feedback_no": refreshed["feedback_no"],
                "id": refreshed["id"],
                "text": refreshed["text"],
                "score": refreshed["score"],
                "suggested": refreshed["suggested"],
                "reviewed": refreshed["reviewed"],
                "original_label": refreshed.get("original_label"),
                "signed_material_no": refreshed.get("signed_material_no"),
                "model_version": refreshed.get("model_version"),
            },
            "checklist": checklist,
        }

    # ---------------------------------------------------------------- receipt
    def receive_package(self, feedback_no: str, payload: dict[str, Any]) -> dict[str, Any]:
        material = self.material(feedback_no)
        if material is None:
            raise HistoryError(404, "FEEDBACK_NOT_FOUND", f"查无反馈编号 {feedback_no} 的历史材料")
        receiver = str(payload.get("receiver") or "经办人").strip()
        post = str(payload.get("post") or "研判台").strip()
        received_at = _now()
        item_count = (
            len(material["evidence"])
            + len(material["summaries"])
            + len(material["actions"])
            + len(material["same_text_neighbors"])
        )
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO history_receipt(feedback_no,receiver,post,received_at,item_count,manifest_hash) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(feedback_no) DO UPDATE SET "
                "receiver=excluded.receiver,post=excluded.post,received_at=excluded.received_at,"
                "item_count=excluded.item_count,manifest_hash=excluded.manifest_hash",
                (material["feedback_no"], receiver, post, received_at, item_count,
                 material["manifest_hash"]),
            )
            receipt = dict(db.execute(
                "SELECT * FROM history_receipt WHERE feedback_no=?", (material["feedback_no"],)
            ).fetchone())
        return {"ok": True, "receipt": receipt, "manifest_hash": material["manifest_hash"],
                "message": f"历史材料已点收：{item_count} 项，接收人 {receiver}（{post}）"}

    def update_supplement(self, feedback_no: str, payload: dict[str, Any]) -> dict[str, Any]:
        supplement_no = str(payload.get("supplement_no") or "").strip()
        status = str(payload.get("status") or "").strip()
        operator = str(payload.get("operator") or "经办人").strip()
        note = str(payload.get("note") or "").strip()
        if status not in {"待补件", "已补件", "已完成"}:
            raise HistoryError(422, "INVALID_STATUS", f"补件状态非法：{status}")
        with closing(self.connect()) as db, db:
            row = db.execute(
                "SELECT * FROM history_supplement WHERE supplement_no=? AND feedback_no=?",
                (supplement_no, str(feedback_no).strip()),
            ).fetchone()
            if row is None:
                raise HistoryError(404, "SUPPLEMENT_NOT_FOUND", f"查无补件 {supplement_no}")
            db.execute(
                "UPDATE history_supplement SET status=?, updated_at=?, note=? WHERE supplement_no=?",
                (status, _now(), note or row["note"], supplement_no),
            )
            updated = dict(db.execute(
                "SELECT * FROM history_supplement WHERE supplement_no=?", (supplement_no,)
            ).fetchone())
        updated["operator"] = operator
        return {"ok": True, "supplement": updated, "message": f"补件 {supplement_no} 已登记为「{status}」"}


history_service = HistoryService()
