# 网络舆情智能预警平台

采集多源舆情数据，用本地文本分类模型判断情感倾向与预警等级，低置信度转人工研判。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/history.py  旧号定位/历史材料/签回点收接口
│   ├── app/history.py          旧号材料领域服务（52 笔种子、唯一签回槽、清单同步）
│   ├── app/history_seed.py      52 笔反馈与交接故事的确定性数据
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── frontend/public/desk/     研判台静态页（index 近期反馈 + history 旧号材料视图）
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 信息源管理 | `source` | 信息源 | 源名称、源类型、URL |
| 采集任务 | `crawl` | 采集任务 | 任务名称、信息源、关键词 |
| 舆情收录 | `inbox` | 舆情条目 | 标题、来源、URL |
| 情感模型 | `model` | 模型版本 | 模型名称、算法类型、训练样本数 |
| 情感分析 | `predict` | 分析结果 | 舆情编号、预测情感、置信度 |
| 预警规则 | `rule` | 预警规则 | 规则名称、触发条件、预警等级 |
| 预警事件 | `alert` | 预警事件 | 事件编号、舆情编号、预警等级 |
| 专题追踪 | `topic` | 专题 | 专题名称、关键词组合、创建日期 |
| 人工研判 | `review` | 研判记录 | 舆情编号、研判人、研判意见 |
| 复核任务 | `task` | 复核单 | 任务编号、舆情编号、复核原因 |
| 标签字典 | `label` | 标签 | 标签名称、标签类别、判定说明 |
| 关键词库 | `keyword` | 关键词 | 关键词、词性、权重 |
| 舆情报告 | `report` | 舆情报告 | 报告名称、报告周期、统计范围 |
| 趋势分析 | `trend` | 趋势数据 | 分析日期、话题名称、热度值 |
| 标注反馈 | `feedback` | 标注记录 | 舆情编号、原始预测、人工标注 |
| 模型重训 | `retrain` | 训练记录 | 训练编号、训练样本、训练日期 |
| 敏感词管理 | `sensitive` | 敏感词 | 敏感词、级别、启用日期 |
| 竞品分析 | `compete` | 竞品档案 | 竞品名称、监测关键词、最新动态 |
| 信源核验 | `verify` | 核验记录 | 信息源编号、核验日期、核验方式 |
| 监控面板 | `dashboard` | 统计指标 | 统计日期、指标名称、指标值 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 工作台使用

分类器在本机用带标签的反馈样本构建 TF-IDF 向量，按余弦相似度寻找邻近样本。样本不足或类别分数接近时转人工复核，复核记录会进入后续预测。无需模型密钥。

## 研判台：按旧号定位与历史材料

研判台是 `frontend/public/desk/` 下的独立页面（访问 `/` 会由运营概览跳转到 `/desk/index.html`，也可直接打开 `/desk/index.html`）。日常首屏只拉取最近 50 笔（`GET /api/triage/recent` 固定 `ORDER BY id DESC LIMIT 50`），保证优先看到近期反馈。

当研判台已有 52 笔反馈时，最早一笔 `FK-20261120-0001`（行 id=1，2026-11-20，模型 `Sentiment-Light-v1.0`）落在 50 条窗口外，近期列表无法打开它。交接人员在「按反馈号定位旧件」输入编号（也兼容纯数字 `1`），前端才发起**单行**材料请求，不会顺次翻取历史页。

确定性场景数据由 `backend/app/history_seed.py` 在服务启动/首次导入时幂等灌入（种子版本 `history-20261208-v1`，可用 `POST /api/history/seed?reset=true` 重建）：

- 52 笔反馈：id=1 为最早旧号原件（原文本、真实 TF-IDF 原分数 0.4011、原复核标签「负面」、复核人何静）；id=52 为 2026-12-07 与旧号**完全同文**的新记录 `FK-20261207-0052`，位于近期窗口最前。
- 旧号材料视图按顺序给出：本轮实际用到的证据（EV-001 原件、EV-002 Top1 近邻「客服投诉激增处理缓慢用户强烈不满」0.4011 附离线岗已签摘要 `SUM-20261121-01`、EV-003 Top2 近邻 0.1155 其摘要 `SUM-20261121-02` 已被来源端知乎撤回）、已撤回摘要、只读同文近邻、按原始研判次序排列的可办理记录（原件签回 → 离线摘要交回 → 信源核验岗王芳的待补件 `SUPP-20261125-01`）、下一次模型实际采用旧号意见的留痕与实时复算、资格核验（交叉读取 `source`/`verify` 模块）。
- 签回 `POST /api/history/feedback/{no}/sign` 按反馈号精确写回 id=1 原件行（同文新记录不受影响），在 `history_sign_material` 中对同一旧号保持**唯一可入训材料槽**：同一 `request_id` 重试幂等返回；另一端（离线复查岗）用不同请求再签返回 `409 DUPLICATE_SIGNBACK`。签回结果同步写入工作台 `task` 复核清单（`TASK-20261120-001`，按 `舆情编号=FK-20261120-0001` 幂等更新），在 Vue「复核任务」页可见。
- `POST /api/history/feedback/{no}/receive` 生成可独立点收的历史材料点收单（接收人、项数、清单指纹）；独立视图页为 `/desk/history.html?no=FK-20261120-0001`。
- 旧号查询的错误在前端严格区分：HTTP 404 `FEEDBACK_NOT_FOUND` 显示「查无记录」；网络中断/路由中止/超时显示「服务尚未答复」并提供「重试同一编号」，重试仍只查这一笔。

主要接口：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/triage/recent` | 最近 50 笔（含 `total`、`window_size`） |
| `GET /api/triage/feedback/by-no/{no}` | 按反馈号/数字 id 取单笔原件，404 带 `code=FEEDBACK_NOT_FOUND` |
| `GET /api/history/feedback/{no}/material`（别名 `/api/triage/feedback/{no}/material`） | 历史材料视图聚合 |
| `POST /api/history/feedback/{no}/sign`（别名 `/api/triage/feedback/{no}/sign`） | 旧号签回（唯一材料槽 + 复核清单同步） |
| `POST /api/history/feedback/{no}/receive` | 历史材料点收 |
| `POST /api/history/feedback/{no}/supplement` | 补件状态登记 |
| `GET /api/history/qualification/{key}` | 操作资格回来源核验结果 |
| `GET /api/history/feedback/{no}/next-usage` | 下一次模型实际使用意见（留痕 + 实时复算） |
| `GET /api/history/state` / `POST /api/history/seed?reset=true` | 场景状态 / 重建 52 笔种子 |

后端回归：`cd backend && .venv/bin/python -m pytest tests/ -q`（含 `tests/test_history.py` 的 15 项旧号场景测试）。
