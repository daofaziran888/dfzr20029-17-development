"""旧号历史材料场景的确定性种子数据。

场景主线（时间均在 2026-12-08 之前）：

- ``FK-20261120-0001``（反馈表 id=1）是最早一笔反馈，2026-11-20 由旧版
  轻量模型 ``Sentiment-Light-v1.0`` 判为负面（分数与相近样本由真实分类器
  计算），当日经人工何静复核为负面，随后移交离线复查岗。
- 离线复查岗周岚于 2026-11-21 持有当时两份相近样本的已签摘要（SUM-01/02）。
- 2026-11-25 来源端（知乎）撤回了 SUM-02 对应的样本，该摘要在在线台账中
  标记「已撤回」，不能再补作当时依据；SUM-01 仍有合法签署证据。
- 撤回样本的来源核验补件 SUPP-20261125-01 至今停在信源核验岗（王芳）。
- 2026-12-07 出现一条与旧号原文完全同文的新记录 ``FK-20261207-0052``
  （id=52，新模型 v2.2）；下一次模型调用实际命中并采用了旧号的原复核意见。

整批共 52 笔反馈：近期窗口 ``ORDER BY id DESC LIMIT 50`` 只覆盖 id 3..52，
最早的 id=1 落在窗口外，只能按反馈号取回。
"""
from __future__ import annotations

from typing import Any

from app.triage_feature import SAMPLES, classify, tokens
from math import log, sqrt
from collections import Counter

SEED_VERSION = "history-20261208-v1"

CANONICAL_NO = "FK-20261120-0001"
TWIN_NO = "FK-20261207-0052"

# 最早一笔的原文本（刻意保留质量/客服/退货词簇，使真实 TF-IDF 有明确近邻）。
CANONICAL_TEXT = (
    "儿童手表质量差，定位漂移，售后客服处理缓慢，用户强烈不满，要求退货退款。"
)
CANONICAL_AT = "2026-11-20 09:12:36"
CANONICAL_MODEL = "Sentiment-Light-v1.0"
CANONICAL_LABEL = "负面"
CANONICAL_REVIEWER = "何静"
CANONICAL_REVIEW_AT = "2026-11-20 15:40:00"
CANONICAL_OPINION = (
    "定位漂移与售后拖延均有原文支撑，维持负面研判；"
    "相近样本签署摘要随卷移交离线复查岗核对。"
)

# (日期, 时间, 文本, 人工标注 or None, 模型版本) —— id 2..51 的日常反馈。
FILLERS: list[tuple[str, str, str, str | None, str]] = [
    ("2026-11-21", "08:14:02", "快递延迟五天还没更新物流，客服说催一下就没下文了。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-21", "10:02:41", "新版本App闪退严重，打开订单页就退出，根本没法用。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-21", "11:30:19", "周末线下门店店员态度很好，换货十分钟就办好了。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-22", "09:05:55", "公司发布三季度财报，营收同比增长百分之十八。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-22", "14:20:07", "行业协会发布年度数字化转型白皮书，供企业参考。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-11-22", "16:48:33", "账号被异地登录，验证码短信迟迟收不到，很担心被盗。", "负面", "Sentiment-Light-v1.0"),
    ("2026-11-23", "09:30:26", "客服电话排队四十分钟，接通后问题还是没解决。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-23", "13:12:48", "新品耳机续航符合宣传，佩戴舒适，推荐购买。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-23", "17:55:10", "官网公告系统升级，今晚十点到十二点暂停服务。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-11-24", "08:40:37", "买的洗衣液瓶子漏液，包装盒全湿了，要求补发。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-24", "10:25:52", "物流很快，第二天就送到，包装完整，点赞。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-24", "15:07:24", "听说某平台又泄露用户信息，希望官方尽快说明。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-25", "09:18:40", "参加了品牌开放日，工厂参观流程规范，印象不错。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-25", "11:42:09", "发票开错抬头，联系财务五天还没重开。", "负面", "Sentiment-Light-v1.0"),
    ("2026-11-25", "14:50:31", "行业展会下周开幕，多家厂商将展示最新方案。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-11-26", "09:00:12", "手机充电发热严重，担心安全，已经申请检测。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-26", "10:36:58", "会员续费后权益没有到账，客服核实后当天补齐。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-26", "16:20:44", "政策解读会内容扎实，对合规工作很有帮助。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-11-27", "08:55:27", "外卖餐品里发现异物，拍照留证并投诉。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-27", "12:08:15", "餐厅环境干净，上菜快，味道稳定，会回购。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-27", "18:30:03", "页面价格标错，下单后商家拒发货，沟通无果。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-28", "09:44:51", "模型新版本上线，准确率提升，正在灰度观察。", "中性", "Sentiment-BERT-v2.2"),
    ("2026-11-28", "11:20:36", "售后服务热线打通后一次解决，工程师很专业。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-28", "15:33:22", "直播间宣传的功能与实物不符，感觉被误导。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-29", "10:05:47", "季度市场调研报告显示行业景气指数小幅回升。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-11-29", "14:19:08", "孩子的网课平板卡顿，课程频繁掉线，影响学习。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-29", "19:02:56", "公益捐赠项目公示清晰，善款去向可查，放心。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-11-30", "09:12:30", "退款申请提交一周，原路退回还没到账。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-11-30", "11:47:14", "技术白皮书结构清晰，对架构选型有参考价值。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-11-30", "16:30:49", "快递员提前电话联系，送货上门，服务到位。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-12-01", "08:30:21", "APP推送的活动链接打不开，提示网络错误。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-12-01", "10:15:02", "高负面预警规则触发，值班群已同步处置。", None, "Sentiment-BERT-v2.1"),
    ("2026-12-01", "13:50:38", "产品通过国际权威认证，出口订单同比增长。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-12-01", "17:22:06", "客服态度恶劣挂断电话，已向平台投诉。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-12-02", "09:05:17", "数据安全事件讨论热度上升，需持续监测。", None, "Sentiment-BERT-v2.1"),
    ("2026-12-02", "11:38:42", "换新手机数据迁移顺利，客服指导耐心。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-12-02", "15:56:29", "充电桩故障无法启动，报修两天无人上门。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-12-03", "08:48:11", "企业发布可持续发展报告，披露碳排放数据。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-12-03", "10:26:53", "促销价保申请通过，差价当天退回账户。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-12-03", "14:40:25", "账号被盗后发布可疑内容，已冻结并提交申诉。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-12-04", "09:10:37", "行业论坛讨论数字化转型案例，观点务实。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-12-04", "11:55:04", "酒店房间隔音差，走廊噪音整夜影响休息。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-12-04", "16:02:48", "社区团购团长负责，临期商品主动提醒。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-12-05", "08:20:16", "软件更新后输入法频繁闪退，影响办公。", "负面", "Sentiment-BERT-v2.2"),
    ("2026-12-05", "10:44:30", "协会换届选举产生新一届理事会成员。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-12-05", "15:18:59", "维修点排队但流程透明，维修进度可查。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-12-06", "09:33:22", "供应链延迟导致订单交付推迟，客服主动通知。", "负面", "Sentiment-BERT-v2.1"),
    ("2026-12-06", "13:27:41", "宏观经济数据公布，市场观望情绪浓厚。", "中性", "Sentiment-BERT-v2.1"),
    ("2026-12-06", "17:49:08", "感谢客服深夜协助处理机票退改，非常及时。", "正面", "Sentiment-BERT-v2.1"),
    ("2026-12-07", "09:15:36", "页面加载缓慢，图片经常打不开，体验下降。", "负面", "Sentiment-BERT-v2.1"),
]


def _document_rankings(text: str, examples: list[tuple[str, str]], top_k: int = 3) -> list[dict[str, Any]]:
    """与 triage_feature.classify 同一套 TF-IDF 余弦，返回文档级近邻排序。"""
    documents = [tokens(sample) for _, sample in examples]
    frequency = Counter(term for doc in documents for term in doc)

    def vector(counts: Counter) -> dict[str, float]:
        return {
            term: (1 + log(n)) * (1 + log((1 + len(documents)) / (1 + frequency[term])))
            for term, n in counts.items()
        }

    query = vector(tokens(text))
    query_norm = sqrt(sum(v * v for v in query.values()))
    ranked: list[dict[str, Any]] = []
    for (label, sample), doc_counts in zip(examples, documents):
        vec = vector(doc_counts)
        denom = query_norm * sqrt(sum(v * v for v in vec.values()))
        sim = sum(w * vec.get(term, 0) for term, w in query.items()) / denom if denom else 0.0
        ranked.append({"label": label, "sample": sample, "similarity": round(sim, 4)})
    ranked.sort(key=lambda item: item["similarity"], reverse=True)
    return ranked[:top_k]


def build_feedback_rows() -> list[dict[str, Any]]:
    """构造 52 笔反馈行（id 即插入顺序，1 为最早旧号，52 为同文新记录）。"""
    base_examples = [(label, sample) for label, samples in SAMPLES.items() for sample in samples]
    canonical_label, canonical_score, canonical_example = classify(CANONICAL_TEXT, base_examples)
    rankings = _document_rankings(CANONICAL_TEXT, base_examples, top_k=2)
    top1 = rankings[0]
    top2 = rankings[1] if len(rankings) > 1 else {"label": canonical_label, "sample": canonical_example, "similarity": canonical_score}

    rows: list[dict[str, Any]] = [
        {
            "id": 1,
            "feedback_no": CANONICAL_NO,
            "text": CANONICAL_TEXT,
            "suggested": canonical_label or "负面",
            "score": canonical_score,
            "example": canonical_example,
            "reviewed": CANONICAL_LABEL,
            "confidence_correction": 0.9,
            "predicted_at": CANONICAL_AT,
            "model_version": CANONICAL_MODEL,
            "original_label": CANONICAL_LABEL,
            "original_reviewer": CANONICAL_REVIEWER,
            "source_ref": "SOURCE-0001",
            "post": "研判台",
            "signed_material_no": None,
            "_story": {
                "top1": top1,
                "top2": top2,
            },
        }
    ]

    for index, (date, clock, text, reviewed, model) in enumerate(FILLERS, start=2):
        label, score, example = classify(text, base_examples)
        rows.append(
            {
                "id": index,
                "feedback_no": f"FK-{date.replace('-', '')}-{index:04d}",
                "text": text,
                "suggested": label,
                "score": score,
                "example": example,
                "reviewed": reviewed,
                "confidence_correction": None,
                "predicted_at": f"{date} {clock}",
                "model_version": model,
                "original_label": reviewed,
                "original_reviewer": "研判台一班" if reviewed else None,
                "source_ref": None,
                "post": "研判台",
                "signed_material_no": None,
            }
        )

    # id=52：与旧号原文完全同文的新记录（近期窗口内最新一笔）。
    rows.append(
        {
            "id": 52,
            "feedback_no": TWIN_NO,
            "text": CANONICAL_TEXT,
            "suggested": "负面",
            "score": 1.0,
            "example": CANONICAL_TEXT,
            "reviewed": None,
            "confidence_correction": None,
            "predicted_at": "2026-12-07 16:42:10",
            "model_version": "Sentiment-BERT-v2.2",
            "original_label": None,
            "original_reviewer": None,
            "source_ref": None,
            "post": "研判台",
            "signed_material_no": None,
        }
    )
    return rows


def build_story_tables(canonical: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """构造证据、已签摘要、资格、补件、研判次序动作与模型使用 trace。"""
    top1 = canonical["_story"]["top1"]
    top2 = canonical["_story"]["top2"]

    qualifications = [
        {
            "qual_key": "QUAL-DESK-01",
            "scope": "post",
            "post": "研判台",
            "holder": "陈默",
            "source_name": "平台研判值班岗",
            "source_ref": "DESK-DUTY",
            "verify_no": "VERIFY-DESK-20261201",
            "checked_at": "2026-12-01 09:30:00",
            "status": "有效",
            "detail": "值班研判岗操作资格已核验，有效期至 2027-06-30；可按反馈号取回原件并交回签回意见。",
        },
        {
            "qual_key": "QUAL-OFFLINE-01",
            "scope": "post",
            "post": "离线复查岗",
            "holder": "周岚",
            "source_name": "离线复查档案库",
            "source_ref": "OFFLINE-ARCHIVE",
            "verify_no": "VERIFY-OFFLINE-20261128",
            "checked_at": "2026-11-28 14:00:00",
            "status": "有效",
            "detail": "离线复查岗签回资格已核验，持有当时相近样本的已签摘要原件。",
        },
        {
            "qual_key": "QUAL-SRC-WEIBO",
            "scope": "evidence",
            "post": "研判台",
            "holder": "张明",
            "source_name": "新浪微博",
            "source_ref": "SOURCE-0001",
            "verify_no": "SOURCE-0001",
            "checked_at": "2026-11-01 10:00:00",
            "status": "有效",
            "detail": "来源已确认且启用，信源核验可信度高；下次核验 2026-12-01 已到期，办理前应回到来源复核。",
        },
        {
            "qual_key": "QUAL-SRC-ZHIHU",
            "scope": "evidence",
            "post": "信源核验岗",
            "holder": "王芳",
            "source_name": "知乎",
            "source_ref": "SOURCE-0003",
            "verify_no": "SOURCE-0003",
            "checked_at": "2026-11-10 16:20:00",
            "status": "待核验",
            "detail": "来源处于待确认/未启用状态，且其样本 S2 已于 2026-11-25 被来源端撤回；该摘要不得补作当时依据。",
        },
    ]

    evidence = [
        {
            "evidence_no": "EV-001",
            "feedback_no": CANONICAL_NO,
            "seq": 1,
            "kind": "original_feedback",
            "title": "旧号原件（原文本/原分数/原复核标签）",
            "ref_no": CANONICAL_NO,
            "text": CANONICAL_TEXT,
            "score": canonical["score"],
            "label": canonical["suggested"],
            "model_version": CANONICAL_MODEL,
            "holder_post": "研判台查询服务（档案快照）",
            "signer": CANONICAL_REVIEWER,
            "signed_at": CANONICAL_REVIEW_AT,
            "status": "档案留存",
            "source_ref": "SOURCE-0001",
            "qual_key": "QUAL-DESK-01",
            "usable_as_basis": 1,
            "payload": {"original_label": CANONICAL_LABEL, "opinion": CANONICAL_OPINION},
        },
        {
            "evidence_no": "EV-002",
            "feedback_no": CANONICAL_NO,
            "seq": 2,
            "kind": "near_sample",
            "title": "本轮 Top1 实际命中的相近样本（附离线已签摘要 SUM-20261121-01）",
            "ref_no": "SMP-20261120-S1",
            "text": top1["sample"],
            "score": top1["similarity"],
            "label": top1["label"],
            "model_version": CANONICAL_MODEL,
            "holder_post": "离线复查岗",
            "signer": "周岚",
            "signed_at": "2026-11-21 10:20:00",
            "status": "已签",
            "source_ref": "SOURCE-0001",
            "qual_key": "QUAL-SRC-WEIBO",
            "usable_as_basis": 1,
            "payload": {"summary_no": "SUM-20261121-01", "rank": 1},
        },
        {
            "evidence_no": "EV-003",
            "feedback_no": CANONICAL_NO,
            "seq": 3,
            "kind": "near_sample",
            "title": "本轮 Top2 相近样本（其摘要 SUM-20261121-02 已被来源撤回）",
            "ref_no": "SMP-20261120-S2",
            "text": top2["sample"],
            "score": top2["similarity"],
            "label": top2["label"],
            "model_version": CANONICAL_MODEL,
            "holder_post": "离线复查岗",
            "signer": "周岚",
            "signed_at": "2026-11-21 10:35:00",
            "status": "已撤回",
            "source_ref": "SOURCE-0003",
            "qual_key": "QUAL-SRC-ZHIHU",
            "usable_as_basis": 0,
            "payload": {"summary_no": "SUM-20261121-02", "rank": 2},
        },
    ]

    summaries = [
        {
            "summary_no": "SUM-20261121-01",
            "feedback_no": CANONICAL_NO,
            "sample_ref": "SMP-20261120-S1",
            "title": "当时相近样本 S1 的已签摘要",
            "text": "客服投诉激增、处理缓慢、用户强烈不满——与旧号原件同属售后处置失效场景，摘要判定负面。",
            "label": "负面",
            "holder_post": "离线复查岗",
            "signer": "周岚",
            "signed_at": "2026-11-21 10:20:00",
            "status": "已签",
            "withdrawn_at": None,
            "withdraw_reason": None,
            "source_ref": "SOURCE-0001",
            "qual_key": "QUAL-OFFLINE-01",
            "historical_copy": 1,
            "usable_as_then_basis": 1,
        },
        {
            "summary_no": "SUM-20261121-02",
            "feedback_no": CANONICAL_NO,
            "sample_ref": "SMP-20261120-S2",
            "title": "当时相近样本 S2 的已签摘要（来源撤回）",
            "text": "产品质量问题导致退货率增加——与旧号原件同属质量退货场景，摘要判定负面。",
            "label": "负面",
            "holder_post": "离线复查岗",
            "signer": "周岚",
            "signed_at": "2026-11-21 10:35:00",
            "status": "已撤回",
            "withdrawn_at": "2026-11-25 18:00:00",
            "withdraw_reason": "来源端（知乎）撤回样本 S2，在线摘要同步撤回；离线历史签署副本仅作档案，不得补作当时依据。",
            "source_ref": "SOURCE-0003",
            "qual_key": "QUAL-SRC-ZHIHU",
            "historical_copy": 1,
            "usable_as_then_basis": 0,
        },
    ]

    supplements = [
        {
            "supplement_no": "SUPP-20261125-01",
            "feedback_no": CANONICAL_NO,
            "title": "撤回样本 S2 的来源核验单补传",
            "post": "信源核验岗",
            "owner": "王芳",
            "status": "待补件",
            "created_at": "2026-11-25 18:20:00",
            "updated_at": "2026-11-25 18:20:00",
            "note": "需回到知乎来源核验撤回范围并补传核验单；补件未完成前，SUM-20261121-02 不得入训。",
        }
    ]

    actions = [
        {
            "action_no": "ACT-001",
            "feedback_no": CANONICAL_NO,
            "seq": 1,
            "record_type": "original_signback",
            "title": "原件签回意见（经办人按原号交回）",
            "ref_no": CANONICAL_NO,
            "post": "研判台",
            "owner": "陈默",
            "seed_status": "待办理",
            "action_key": "signback",
            "qual_key": "QUAL-DESK-01",
            "detail": "以旧号原件档案为对象提交签回；系统按反馈号唯一定位 id=1，绝不落到同文新记录。",
        },
        {
            "action_no": "ACT-002",
            "feedback_no": CANONICAL_NO,
            "seq": 2,
            "record_type": "offline_summary_sign",
            "title": "离线复查已签摘要交回（SUM-20261121-01）",
            "ref_no": "SUM-20261121-01",
            "post": "离线复查岗",
            "owner": "周岚",
            "seed_status": "已签待并入",
            "action_key": "offline_sign",
            "qual_key": "QUAL-OFFLINE-01",
            "detail": "复查端可凭合法已签摘要着手恢复；但同一旧号只允许签出一份可入训材料，与研判台共用唯一槽位。",
        },
        {
            "action_no": "ACT-003",
            "feedback_no": CANONICAL_NO,
            "seq": 3,
            "record_type": "supplement",
            "title": "未完成补件跟进（SUPP-20261125-01）",
            "ref_no": "SUPP-20261125-01",
            "post": "信源核验岗",
            "owner": "王芳",
            "seed_status": "待补件",
            "action_key": "supplement",
            "qual_key": "QUAL-SRC-ZHIHU",
            "detail": "补件停在信源核验岗；操作资格须回到对应来源（知乎/核验记录 SOURCE-0003）核验。",
        },
    ]

    usage_traces = [
        {
            "trace_no": "TRACE-20261207-01",
            "feedback_no": CANONICAL_NO,
            "seq": 1,
            "event": "next_model_use",
            "predicted_at": "2026-12-07 16:42:10",
            "model_version": "Sentiment-BERT-v2.2",
            "input_ref": TWIN_NO,
            "used_feedback_no": CANONICAL_NO,
            "used_summary_no": None,
            "label": CANONICAL_LABEL,
            "matched_text": CANONICAL_TEXT,
            "similarity": 1.0,
            "note": "服务恢复后下一次同文调用（新记录 FK-20261207-0052）实际采用旧号 FK-20261120-0001 的原复核意见；"
            "未使用已撤回的 SUM-20261121-02，也未用最新同文样本另造依据。",
        }
    ]

    return {
        "qualifications": qualifications,
        "evidence": evidence,
        "summaries": summaries,
        "supplements": supplements,
        "actions": actions,
        "usage_traces": usage_traces,
    }
