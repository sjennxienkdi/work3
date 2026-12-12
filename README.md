# ContractLens · 合同初审工具

基于 **YAML 配置驱动规则引擎 + FastAPI + React + SQLite** 实现的轻量级合同合规初审工作台。支持合同文件上传（`.txt` / `.md` / `.docx`）、逐条规则自动审查、**原文精确字符偏移高亮与点击定位**、人工标注与全链路审计日志落库、Markdown/JSON 报告导出，以及可平滑降级的 **LLM 语义兜底算子**。

---

## 一、核心能力对照

- **配置驱动规则引擎（`backend/config/rules.yaml`）**：内置 4 条典型合同规则，支持 `keyword`（关键词匹配）与 `regex`（正则匹配 + 可选数值阈值比较）两种算子，支持配置文件热加载，**新增规则无需改代码、无需重启服务**。
- **后端 API（FastAPI）**：提供 `POST /review`（兼容文件上传与 JSON 文本）、`POST /report`（导出含审计段的 Markdown / JSON 报告）、`PATCH /reviews/{review_id}/items/{rule_id}`（人工标注并写审计日志），并同步挂载 `/api/*` 前缀。
- **单页双栏工作台（React + Vite + TypeScript）**：左栏合同原文精准高亮、右栏规则结果列表与审计流，支持一键载入 2 份内置演示样例、逐条改判（通过 / 风险 / 不适用）及报告预览下载。
- **SQLite 审计日志**：每次人工修改自动记录操作人、时间戳、规则、原值、新值与备注至 `backend/data/review.db`，并自动附带在导出报告的“人工复核审计记录”章节中。
- **三大加分项全覆盖**：
  1. 命中证据精确到原文字符偏移量 `[start, end)`，点击证据平滑滚动定位并闪烁高亮；
  2. 提供 `docker-compose.yml` 一键启动；
  3. 内置可开关的 LLM 语义兜底算子（兼容 OpenAI / DeepSeek 等接口），仅在传统规则未命中时触发并标注 **`AI判断，需人工复核`**，未配置 Key 时安全降级。

---

## 二、快速启动

### 方式 A：Docker 一键启动（推荐）

```bash
# 如需启用 LLM 兜底，可先复制 .env.example 为 .env 并填入 LLM_API_KEY（或设 LLM_MOCK_MODE=true 离线演示）
docker compose up --build
```

启动后访问：
- 前端工作台：`http://localhost:5173`
- 后端 Swagger 文档：`http://localhost:8000/docs`

### 方式 B：本地开发启动（Windows PowerShell）

**1. 启动后端（端口 8000）：**
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

**2. 启动前端（端口 5173）：**
```powershell
cd frontend
npm install
npm run dev
```

打开浏览器访问 `http://localhost:5173`。

**3. 运行后端自动化测试：**
```powershell
cd backend
$env:PYTHONPATH="."
.\.venv\Scripts\pytest.exe -v
```

---

## 三、演示样例与快速验证

`samples/` 目录自带 2 份真实风格合同样例（也可在前端顶部一键载入）：
- `samples/sample_pass.txt`：《软件技术开发服务合同（合规样例）》→ **4 条全部通过**。
- `samples/sample_risk.txt`：《外包服务采购协议（风险样例）》→ **精确命中 2 处风险**（违约金 45% 超 30% 上限、甲方随时单方终止免责）+ 1 处通过（付款期限）+ 1 处需人工确认（知识产权表述模糊，可用来演示 LLM 兜底）。

### 不改代码新增一条规则

直接编辑 `backend/config/rules.yaml`，在 `rules:` 末尾追加配置并保存，下一次点击审查即刻热加载生效：

```yaml
  - id: rule_confidentiality
    name: 是否包含保密条款
    description: 检查合同是否约定双方商业秘密与保密义务
    operator: keyword
    keywords: ["保密义务", "商业秘密", "保密期限"]
    match_mode: any
    on_match: pass
    on_not_match: risk
    llm_fallback: false
```

### 命令行直接调用核心接口示例

```bash
# 1. 提交合同审查（multipart 上传或 JSON 均可）
curl -X POST http://localhost:8000/review \
  -F "file=@samples/sample_risk.txt"

# 2. 导出含审计段的 Markdown 报告（将 <review_id> 替换为上一步返回的 review_id）
curl -X POST http://localhost:8000/report \
  -H "Content-Type: application/json" \
  -d '{"review_id": "<review_id>", "format": "markdown"}'
```

---

## 四、可选：启用 LLM 语义兜底算子

### 方式 1：直接在前端页面配置（推荐，无需重启）

点击页面右上角 **`LLM 兜底` 旁的 `配置` 按钮**即可打开配置弹窗：
- 支持一键填入 **DeepSeek / OpenAI / 通义千问 / 硅基流动 / 本地 Ollama** 预设；
- 支持填写自定义 `Base URL`、`API Key`、`Model` 与单条/总超时，并点击 **`测试连通性`** 实时验证；
- 支持直接勾选 **`离线 Mock 演示模式`**，无需 API Key 即可体验“AI判断，需人工复核”全链路交互；
- `API Key` 仅保存在当前浏览器本地 `localStorage`，绝不写入后端 SQLite 数据库或导出报告。

### 方式 2：通过服务端环境变量配置（默认兜底）

在启动后端前设置环境变量（或在项目根目录创建 `.env`）：

```env
LLM_API_KEY=sk-your-key
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
LLM_TIMEOUT=20
LLM_TOTAL_TIMEOUT=35
```

若无外网或暂不配置 API Key，可设置 `LLM_MOCK_MODE=true` 启动离线演示模式。
