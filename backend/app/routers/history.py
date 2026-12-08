"""旧号定位 / 历史材料视图 / 签回点收接口。

路径同时挂在 ``/api/history`` 与 ``/api/triage/feedback`` 下，便于研判台
按号查询与既有 triage 接口同域调用；所有按号接口都是单行查询。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.history import HistoryError, HistoryService, history_service

router = APIRouter(tags=["旧件历史材料"])


def get_service() -> HistoryService:
    return history_service


def error_response(exc: HistoryError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "ok": False,
            "code": exc.code,
            "message": exc.message,
            "detail": exc.message,
            **exc.extra,
        },
    )


class SignPayload(BaseModel):
    label: str = Field(min_length=1, max_length=16)
    opinion: str = Field(min_length=1, max_length=2000)
    operator: str = Field(default="经办人", max_length=64)
    post: str = Field(default="研判台", max_length=64)
    channel: str = Field(default="desk", pattern=r"^(desk|offline)$")
    request_id: str | None = Field(default=None, max_length=128)
    evidence_refs: list[str] = Field(default_factory=list)
    note: str | None = None


class ReceivePayload(BaseModel):
    receiver: str = Field(default="经办人", max_length=64)
    post: str = Field(default="研判台", max_length=64)
    note: str | None = None


class SupplementPayload(BaseModel):
    supplement_no: str = Field(min_length=1, max_length=64)
    status: str = Field(min_length=1, max_length=16)
    operator: str | None = Field(default=None, max_length=64)
    note: str | None = None


@router.get("/api/history/state")
def history_state(service: HistoryService = Depends(get_service)) -> dict[str, Any]:
    return {"ok": True, **service.state()}


@router.post("/api/history/seed")
def history_seed(reset: bool = False, service: HistoryService = Depends(get_service)) -> dict[str, Any]:
    """重建确定性的 52 笔场景数据（幂等；reset=true 时强制重灌）。"""
    service.seed_if_needed(force=reset)
    return {"ok": True, "message": "历史场景数据已就绪", **service.state()}


@router.get("/api/history/qualification/{qual_key}")
def qualification(qual_key: str, service: HistoryService = Depends(get_service)) -> JSONResponse:
    qual = service.qualification(qual_key)
    if qual is None:
        return JSONResponse(
            status_code=404,
            content={"ok": False, "code": "QUALIFICATION_NOT_FOUND",
                     "message": f"查无资格核验记录 {qual_key}", "detail": f"查无资格核验记录 {qual_key}"},
        )
    return JSONResponse({"ok": True, "qualification": qual})


@router.get("/api/triage/feedback/by-no/{feedback_no}")
def feedback_by_no(feedback_no: str, service: HistoryService = Depends(get_service)) -> JSONResponse:
    """按反馈号取回单笔原件（兼容纯数字 id）；不触碰近期分页。"""
    row = service.get_by_no(feedback_no)
    if row is None:
        return JSONResponse(
            status_code=404,
            content={
                "ok": False,
                "code": "FEEDBACK_NOT_FOUND",
                "message": f"查无反馈编号 {feedback_no} 的历史记录",
                "detail": f"查无记录：反馈编号 {feedback_no} 不存在",
                "feedback_no": feedback_no,
            },
        )
    return JSONResponse({"ok": True, "item": row})


@router.get("/api/history/feedback/{feedback_no}/material")
@router.get("/api/triage/feedback/{feedback_no}/material")
def history_material(feedback_no: str, service: HistoryService = Depends(get_service)) -> JSONResponse:
    """旧件历史材料视图：本轮证据 → 撤回摘要 → 原始次序可办理记录。"""
    material = service.material(feedback_no)
    if material is None:
        return JSONResponse(
            status_code=404,
            content={
                "ok": False,
                "code": "FEEDBACK_NOT_FOUND",
                "message": f"查无反馈编号 {feedback_no} 的历史材料",
                "detail": f"查无记录：反馈编号 {feedback_no} 不存在",
                "feedback_no": feedback_no,
            },
        )
    return JSONResponse(material)


@router.get("/api/history/feedback/{feedback_no}/next-usage")
def next_usage(feedback_no: str, service: HistoryService = Depends(get_service)) -> JSONResponse:
    material = service.material(feedback_no)
    if material is None:
        return JSONResponse(
            status_code=404,
            content={"ok": False, "code": "FEEDBACK_NOT_FOUND",
                     "message": f"查无反馈编号 {feedback_no}", "detail": "查无记录"},
        )
    return JSONResponse({"ok": True, "feedback_no": feedback_no, **material["next_usage"]})


@router.post("/api/history/feedback/{feedback_no}/sign")
@router.post("/api/triage/feedback/{feedback_no}/sign")
def sign_back(
    feedback_no: str, payload: SignPayload, service: HistoryService = Depends(get_service)
) -> JSONResponse:
    try:
        result = service.sign_back(feedback_no, payload.model_dump())
    except HistoryError as exc:
        return error_response(exc)
    return JSONResponse(result, status_code=200 if result.get("duplicated") else 201)


@router.post("/api/history/feedback/{feedback_no}/receive")
@router.post("/api/triage/feedback/{feedback_no}/receive")
def receive_package(
    feedback_no: str, payload: ReceivePayload, service: HistoryService = Depends(get_service)
) -> JSONResponse:
    try:
        result = service.receive_package(feedback_no, payload.model_dump())
    except HistoryError as exc:
        return error_response(exc)
    return JSONResponse(result)


@router.post("/api/history/feedback/{feedback_no}/supplement")
def update_supplement(
    feedback_no: str, payload: SupplementPayload, service: HistoryService = Depends(get_service)
) -> JSONResponse:
    try:
        result = service.update_supplement(feedback_no, payload.model_dump())
    except HistoryError as exc:
        return error_response(exc)
    return JSONResponse(result)
