# 智慧果园管家 · 从田间到餐桌

面向「智慧果园管家」赛题的可运行原型：**微信小程序（果农端）+ Web 管理看板 + 品质溯源 + 病虫害识别后端**。

技术栈与运行形态：

- 后端：Python 3.11+ / FastAPI / SQLite（WAL），默认单进程运行，无需 MySQL、Redis；
- 果农端：微信小程序原生 WXML（`miniprogram/`）；
- 管理端：原生 HTML/CSS/JS + ECharts（`frontend/`）；
- 视觉识别：调用任意 OpenAI 兼容的 `chat/completions` 视觉模型（默认智谱 `glm-4.1v-thinking-flash`，也可换千问 / 豆包 / 硅基流动 / 本地 Ollama）；未配置 Key 或调用失败时降级为本地模拟，并在结果中标注来源；
- 防治建议：由 `backend/rules.py` 的本地药剂与安全间隔期规则库生成，视觉模型不直接输出用药建议。

> 定位说明：本项目是单机、单进程的演示原型，重点是业务闭环和工程约束，不是生产集群方案。多实例部署、真实 Postgres 压测、对象存储等不在当前实现范围内，具体边界见「验证与已知限制」。

## 赛题要求与实现对应

| 赛道要求 | 实现 |
|---|---|
| 果园电子档案 | 地块分区 / 农事记录 / 用药台账 / 产量趋势（小程序「我的果园」+ 地块详情） |
| 病虫害拍照识别 | 拍照压缩上传 → **画质门控（拍糊/过暗先提示重拍，不硬猜）** → 视觉大模型识别 → 规则库生成防治建议 + 安全间隔期校验；结论不确定时可**补拍叶背/果实并与首张证据融合**；识别后可「按建议用药 / 人工清除 / 误判 / 忽略」→ 自动写台账并销项（处置闭环）；判为误判时可回填真实类别，形成可导出的纠错样本；识别记录页可回看并补处置 |
| 品质溯源 | 一物一码（批次码 + 二维码），扫码展示「种植—管护—销售」三段式 + 哈希存证链；可打印批次质量合格证 |
| 农事数据看板 | 产量趋势 / 用药堆叠 / 虫害周趋势 / 虫害热力图 + 安全间隔期拦截警示 + 用药合规明细表（可导出 CSV） |

## 快速启动（后端）

环境要求：Python 3.11 及以上（CI 在 3.11 上验证，开发机为 3.13）。建议在虚拟环境中安装依赖：

```bash
cd lychee-orchard
python -V                       # 确认 >= 3.11，且与后面的 pip 是同一个解释器
python -m venv .venv
# Windows Git Bash: . .venv/Scripts/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

| 地址 | 说明 |
|---|---|
| http://127.0.0.1:8000 | 果农端 H5（与小程序同版式：今日待办 / 我的果园 / 地块档案 / 拍照识别 / 快速填报 / 批次二维码 / 知识库 / 品质溯源，首页入口可进移动版农事看板） |
| http://127.0.0.1:8000/dashboard | 农事数据看板（桌面版：产量 / 用药 / 虫害 + 合规明细 + 热力图） |
| http://127.0.0.1:8000/trace | 品质溯源（扫码或输码，含批次二维码） |
| http://127.0.0.1:8000/admin | 租户与用户管理（开启鉴权后需管理员登录） |
| http://127.0.0.1:8000/docs | FastAPI 接口文档 |

首次启动会在 `data/orchard.db` 建库，并写入演示种子数据（3 个地块、5 年产量、农事/用药/识别记录、4 个批次）。种子数据只在库为空时写入，重复启动不会追加；删除数据库文件后重启会重新生成。

> 下文命令示例默认使用 POSIX shell（Windows 可用 Git Bash，或 Linux/macOS 终端）。
> PowerShell 中 `curl` 是 `Invoke-WebRequest` 的别名，请改用 `curl.exe`；续行符用反引号而不是 `\`。
> 示例中的 `<trace_id>`、`<job_id>` 等是占位符，需要替换成真实值。

## 启动微信小程序

1. 打开**微信开发者工具** → 导入项目 → 目录选择 `lychee-orchard/miniprogram`；
2. AppID 可先用「测试号 / 游客模式」；
3. 在「详情 → 本地设置」勾选 **不校验合法域名、web-view、TLS 及 HTTPS 证书**（本地 HTTP 调试必需）；
4. 保持后端已启动，编译即可。

真机预览时：

```bash
# Windows Git Bash
HOST=0.0.0.0 python run.py
```

把 `miniprogram/utils/config.js` 里的 `BASE_URL` 改成电脑的局域网 IP（如 `http://192.168.1.10:8000`），手机与电脑连同一 Wi-Fi。

## 接入真实 AI 识别

后端调用的是 **OpenAI 兼容的 `chat/completions` 接口**。切换服务商通常只需改 `VISION_BASE_URL` / `VISION_MODEL` / Key；实际兼容性取决于对方对 OpenAI 请求与响应格式的支持程度。

**默认配置：智谱 `glm-4.1v-thinking-flash`**（开发期间该模型提供免费额度，是否收费以平台当期政策为准）

1. 在[智谱开放平台](https://open.bigmodel.cn/)手机号注册 → 「API Keys」创建密钥；
2. 复制 `.env.example` 为 `.env`，填写：

```bash
VISION_API_KEY=你的智谱Key
VISION_BASE_URL=https://open.bigmodel.cn/api/paas/v4/chat/completions
VISION_MODEL=glm-4.1v-thinking-flash
VISION_FALLBACK_MODEL=glm-4.6v-flash
VISION_PROVIDER=auto
```

> - `glm-4v-flash`（旧版）不支持 base64 传图，不能用于本项目；
> - 开发期间多次观察到 `glm-4.6v-flash` 返回 `1305 该模型当前访问量过大`，因此默认使用 `glm-4.1v-thinking-flash`，并把前者配为备选；平台限流和可用性会变化，实际以调用结果为准；
> - 遇到 429 / 1305 会退避重试（1.5s、3s），仍失败才切换备选模型，最后降级为本地模拟。

3. 重启后端。识别结果会标注来源「云端 AI · zhipu:glm-4.1v-thinking-flash」；
   调用失败或未配置 Key 时自动降级为本地模拟，并在结果中标注「本地模拟」。

**换其它服务商**只改 `VISION_BASE_URL` / `VISION_MODEL`：

| 服务商 | `VISION_BASE_URL` | `VISION_MODEL` |
|---|---|---|
| 智谱 | `https://open.bigmodel.cn/api/paas/v4/chat/completions` | `glm-4.1v-thinking-flash` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions` | `qwen-vl-plus` |
| 火山豆包 | `https://ark.cn-beijing.volces.com/api/v3/chat/completions` | 你创建的推理接入点 ID |
| 硅基流动 | `https://api.siliconflow.cn/v1/chat/completions` | `Qwen/Qwen2.5-VL-7B-Instruct` |
| 本地 Ollama | `http://127.0.0.1:11434/v1/chat/completions` | `qwen2.5vl:7b` |

个别网关要求纯 base64（不带 `data:image/jpeg;base64,` 前缀）时，设 `VISION_IMAGE_FORMAT=raw`。

> 旧变量名 `DASHSCOPE_API_KEY` / `DASHSCOPE_BASE_URL` 仍然兼容，但推荐统一用 `VISION_*`。

> 识别输出被提示词约束在知识库的 21 个类别内（18 种常见病虫害：荔枝蒂蛀虫、荔枝蝽、荔枝霜疫霉病、荔枝炭疽病、荔枝瘿螨、荔枝尺蠖、荔枝煤烟病、荔枝藻斑病、荔枝叶瘿蚊、荔枝木虱、荔枝介壳虫、荔枝小灰蝶、荔枝酸腐病、荔枝龟背天牛、荔枝吸果夜蛾、荔枝蚜虫、荔枝蓟马、荔枝金龟子，另有健康叶片、健康果实、无法判断），
> 无法判断时返回「无法判断」并禁止给出用药建议。**用药建议始终由 `backend/rules.py` 规则库生成**。
>
> **四道防误报闸门**：
> ① 模型必须先写 `evidence`（看到的病斑形态）再给类别，没写出可辨识病征的病虫害结论会被后端降级为「无法判断」；逐项观察为空（限流/截断时模型只回一个类别名）会自动重问一次，避免把「没说完」当成「无法判断」；
> ② 水珠、反光、果皮天然龟裂、未转色斑块明确不算病斑；
> ③ 置信度低于 65% 时只展示结果、不给自动处置建议，提示人工复核；
> ④ **二次确认**：病虫害结论会带着知识库的症状 / 危害部位 / 易混淆类别 / 鉴别要点再问一次模型，
> 看到**任意一项**典型症状即通过（病程早期不会长齐全部症状），只有画面确实无异常、或异常明显属于其他类别时才降级为「无法判断」（≤30%）；复核调用失败则保留首轮结论并标注「复核不可用」。
>
> 调用成本：健康 / 无法判断仍是 1 次调用；病虫害多 1 次（约 +2s），只复用首轮成功的模型、不重试、12s 超时。
> `VISION_CONFIRM=0` 可关闭二次确认，`VISION_CONFIRM_TIMEOUT` 调整复核超时。
>
> 图片在送云端前会统一纠正 EXIF 方向、转 JPEG，并把长边收到 896（`VISION_MAX_SIDE`，设 0 关闭；
> `VISION_JPEG_QUALITY` 默认 72）。在 104 张自建评测集上（单机、GLM-4.1V-Thinking-Flash、含二次确认）
> 实测：平均约 1.63 次调用/张、中位延迟约 9.1s、中位约 69 万像素。该结果随网络和模型负载波动，仅作量级参考；
> 每次 HTTP 调用会写一行 JSONL 到 `logs/vision_calls.jsonl`（`VISION_METRICS=0` 关闭）。
> 另有并发上限 `VISION_MAX_CONCURRENCY=3`、每日额度 `VISION_DAILY_CALL_LIMIT`、连续失败熔断
> `VISION_BREAKER_FAILS` / `VISION_BREAKER_COOLDOWN` 三组成本开关，默认值即安全值。
>
> **拍摄质量门控 + 引导补拍**：上传后先检查清晰度（高频能量）、亮度、对比度与分辨率
> （`backend/photo_quality.py`），明显失焦 / 过暗 / 过小的照片直接提示重拍，**不发起云端识别、不计入识别记录**；
> 用户仍可点「仍然识别」以 `force=true` 跳过。结果为「无法判断」或置信度低于 65% 时，页面提示补拍叶背 / 果实特写，
> 补拍请求带 `supplement_of`，后端 `combine_views()` 融合两张证据：结论一致时置信度 +8%，
> 冲突时保留较高置信度并提示人工复核，两张都不明确才维持拒答。`PHOTO_QUALITY_ENABLED=0` 可关闭门控。
>
> 知识库（`backend/rules.py` 的 `PESTS`）每个类别除症状 / 时机 / 备注外，还带
> `aliases`（别名，统一启发式归一）、`host_parts`（危害部位）、`differential`（易混淆类别 + 鉴别要点）、
> `non_chemical`（物理 / 农业防治措施）、`peak_months`（高发月份）、`monitoring`（监测要点）、
> `biological`（生物防治 / 天敌）。启动时 `validate_knowledge()` 自检字段完整性与交叉引用，只告警不阻断启动。
>
> 小程序端提供「病虫害知识库」浏览页（`pages/kb`）与详情页（`pages/kb-detail`），
> 支持关键词搜索（名称 / 别名 / 症状 / 防治时机 / 监测要点 / 鉴别）、虫害 / 病害筛选与「本月高发」筛选；
> 顶部按 `peak_months` 自动提示当季高发对象，详情页展示症状、高发期、监测要点、鉴别、非化学与生物防治及推荐药剂；
> `/api/pests` 与药剂清单会缓存到本地存储（`utils/kb.js`），断网时知识库仍可查询，并标注「离线缓存」。
> 首页快捷区、拍照识别页均可进入，识别结果也可一键跳转到对应条目。

## 评测与纠错回流

- **自建评测集**：图片放 `data/eval/images/`（也可用 `tools/fetch_eval_images.py` 从 iNaturalist /
  Bing 图搜自动抓一批候选图，生成核对页后再人工剔除）；`tools/prelabel.py` 先用当前识别链路批量打标，
  人工只需改正错的那几条；`tools/eval_vision.py` 输出 Top-1 准确率、分类别召回、混淆矩阵、
  低置信度占比与非目标图误报数，报告写入 `docs/eval-report.md`。
  评测直接调用 `ai_service.recognize()`，与线上识别完全同一条链路（含证据闸门与二次确认）。
  图片与 `labels.csv` 默认被 gitignore：自拍图无版权问题，网络图只做本地评测、不进提交材料。
- **纠错回流**：误判时界面会展开类别选择器，可把人工判定的真实类别一并提交
  （`POST /api/recognitions/{id}/handle` 的 `actual_class`，必须来自知识库）；
  `GET /api/recognitions/corrections` 可直接导出「模型判为 X → 实际为 Y」的样本，用于补评测集或微调。
  看板汇总 `recognition_corrected` / `recognition_correction_rate`。

## 台账留痕

- 农事记录与用药记录**不允许修改或删除**；录错只能作废（`POST /api/operations/{id}/void`、
  `POST /api/pesticide-records/{id}/void`），作废需填原因并记录操作人，原记录永久保留可查。
- 作废记录不再参与安全间隔期放行、合规明细 / CSV、看板统计与溯源展示，但地块档案里仍以「已作废」标记保留，
  形成可审计的更正轨迹。

## 一物一码

批次编码规则（参考 GS1 结构，自建规则）：

```
LZ / P03 / 20260702 / 0001
品种  地块   采收日期    包装序号
```

- 每个批次的二维码：`GET /api/batches/{batch_no}/qrcode`（PNG）；
- 小程序「批次二维码」页可直接展示、长按保存；溯源页也会展示批次二维码；
- 默认二维码内容为溯源码本身（小程序内「扫一扫」解析）；
  配置 `.env` 的 `QR_BASE_URL=https://your-domain` 后，二维码内容变为
  `{QR_BASE_URL}/trace?code=xxx`，消费者用微信扫码可直接打开 H5 溯源页。

### 哈希链校验（防篡改）

每次写入存证时，原文一并存入 `trace_hash_log.payload_json`：

- `record_hash = SHA-256(原文 + 上一条哈希)`，逐条首尾相连；
- 校验时按原文重算，任何一条被改动都会断链，并定位到具体记录 ID。

| 接口 | 说明 |
|---|---|
| `GET /api/trace/{code}` | 返回 `chain_verify`：`valid`、`total`、`tampered`、`broken`、`legacy` |
| `GET /api/trace-verify` | 全链校验结果 |

溯源页与小程序会在「哈希存证链」旁显示徽章：`✅ 链校验通过 · N 条` 或 `❌ 链校验失败 · 第 N 条`。

**篡改演示**（脚本会直接修改本地数据库，修改前自动备份原值）：

```bash
python tools/hash_chain_demo.py tamper LZ-P03-20260702-0001
# 刷新 /trace?code=LZ-P03-20260702-0001 → 徽章变红并指出第几条
python tools/hash_chain_demo.py restore
# 刷新 → 恢复「链校验通过」
```

注意：单机哈希链只能证明「存证写入后未被修改」，不能证明录入时数据本身为真；更强证明需把链头对外锚定（印在合格证或第三方存证）。另外，当前链覆盖的是写入时的存证快照，直接改农事/用药业务表不会让链断——若要覆盖到业务明细，需要把明细一并写入存证并按批次对账。

### 批次质量合格证

溯源页（`/trace?code=...`）查询成功后，底部有「打印合格证 / 保存为 PDF」：

- 合格证独立于页面展示，打印时只输出这一页（A4 纵向），带批次二维码、产地、采收日期、农残检测、用药记录与安全间隔期状态、哈希链校验结果、签字栏；
- 被拦截的批次会印上红色「已拦截 · 不得销售」并附拦截原因，可直接打印给收购商看复核结果。

## 扩展能力

### 天气联动预警（无需额外 Key）

`backend/weather.py` 调用 [Open-Meteo](https://open-meteo.com/) 未来 3 天预报（降雨量 / 降雨概率 / 逐小时湿度），
判断是否利于「荔枝霜疫霉病」发生；有风险时在 `/api/todos` 里追加一条预警待办，并附「雨前预防」建议。

- **界面设置地区**：H5「今日待办」和小程序「今日待办」顶部都有「天气地区」卡片，
  输入城市名（如「广州」）保存即可。后端用 Open-Meteo 地理编码换成经纬度，存入 SQLite `settings` 表，
  H5、小程序共用同一地区，保存后立即生效、重启不丢；未设置时仍用 `.env` 默认值。
- 区县名可能查不到（如「从化」），请输入上一级城市名（如「广州」）。
- 结果缓存 30 分钟、超时 3 秒、任何异常静默跳过——断网时只是少一条待办，不会拖慢接口；
  缓存按地区坐标分槽，切换地区后不会复用旧地区的结论。
- `.env` 中 `WEATHER_ENABLED=0` 可整体关闭（测试默认关闭）；`WEATHER_LAT` / `WEATHER_LON` / `WEATHER_LOCATION` 只是默认值；
- 接口：`GET /api/weather/region` 查看当前地区，`PUT /api/weather/region`（`{"name":"广州"}`）保存地区，
  `GET /api/weather/pest-risk` 查看风险。

### 采前：采收窗口 + 裂果预警（规则为主）

- **采收窗口**：按品种日历规则（妃子笑 6/5–6/25、桂味 6/20–7/10、糯米糍 6/28–7/18，未知品种回退 6/15–7/15）
  计算 `未到 / 临近 / 最佳 / 已过`，并给出当前物候期（花穗期 / 幼果期 / 果实膨大期 / 转色成熟期 / 采后）。
  `/api/plots` 与 `/api/plots/{id}` 每条地块新增 `maturity` 字段；地块页展示采收窗口卡。
- **拍照佐证**：`POST /api/plots/{id}/maturity-check` 把人工观察（成熟度评分 + 备注 + 照片）写入
  `farm_operations`（`operation_type="成熟度观察"`）。照片只作为证据回看，**不参与窗口判定**，避免识别误差带偏采收建议。
- **裂果预警**：久旱（过去 7 天累计 ≤5mm 且连续 ≥3 天无雨）→ 未来 3 天单日降雨达到品种阈值
  （糯米糍 8mm / 桂味 12mm / 妃子笑 20mm）→ 且处于果实膨大期或转色成熟期，才写入待办。
  天气取数复用 Open-Meteo（`past_days=7&forecast_days=3`），冷缓存直接跳过，**不会阻塞 `/api/todos`**。

### 采后：冷链倒计时 + 农残快检

- **冷链**：批次新增离树 / 预冷 / 发运 / 到货四个时间戳。`POST /api/batches/{batch_no}/cold-chain`
  按 `precool → ship → arrive` 顺序登记（顺序错误 400、重复 409、拦截批次 400），每次写入追加哈希存证。
  离树 >24 小时未预冷 → `/api/todos` 出现 `critical` 待办；`GET /api/batches`、`/api/trace/{code}` 均返回计算后的 `cold_chain`。
- **农残快检**：`POST /api/batches/{batch_no}/residue-tests` 录入机构、日期、结论（合格 / 不合格 / 待复检）、
  检测项与报告照片；`检测` 节点写入哈希链。**结论为「不合格」会把已放行批次改为 `blocked`**；
  「合格」不会自动放行被拦截批次（安全间隔期不可绕过）。
- **通用上传**：`POST /api/uploads`（JPG/PNG/WEBP）供检测报告、成熟度佐证复用。
- 溯源页（H5 与小程序）销售段包含「采后冷链」与「农残快检」区块；合格证包含冷链行与农残检测表格。
- 建批次时 `detection_report` 默认值为「待检测」。

### 巡园报告 + 语音填报

- **连续巡园**：小程序识别页一次可选最多 9 张照片，逐张压缩上传（单张失败不中断），共享同一个 `patrol_id`；
  `GET /api/patrols/{patrol_id}` 聚合出「异常总数 / 按地块 / 按病虫害 / 重点地块 / 监测建议」。
  接口不可用时前端本地聚合兜底。健康叶片与健康果实不计入异常。
- **语音填报**：小程序填报页接入微信同声传译插件（`WechatSI`），备注可语音转文字后追加；
  开发者工具 / 游客 AppID 无插件时按钮隐藏并提示手动输入，不影响提交流程。

> **启用语音的前置条件**（重要）：插件必须先在 [mp.weixin.qq.com](https://mp.weixin.qq.com) 对应 AppID 的
> 「设置 → 第三方设置 → 插件管理」中添加「微信同声传译」。未授权时声明插件会让**微信开发者工具的模拟器直接启动失败**
> （日志报 `插件未授权使用, user uin can not visit app`），所以本项目默认不在 `app.json` 里声明插件。
>
> 注意：**小程序测试号（测试号管理页）没有「插件管理」入口，无法使用任何插件**。要在测试号上开发，
> 请保持 `app.json` 不声明插件（当前默认状态）；需要演示语音，改用注册的正式小程序 AppID。
>
> 授权完成后，在 `app.json` 顶层加回下面这段即可，表单页会自动点亮麦克风按钮：
>
> ```json
> "plugins": {
>   "WechatSI": { "version": "0.3.5", "provider": "wx069ba97219f66d99" }
> }
> ```

### 用药合规明细 + CSV

`/dashboard` 新增「用药合规明细（安全间隔期）」表：每行给出最早可采日、剩余天数与状态；
右上角「导出 CSV」下载全量明细（UTF-8 BOM，Excel 打开不乱码），可直接交给收购商或监管抽查。

- 接口：`GET /api/dashboard/compliance`、`GET /api/dashboard/compliance.csv`。

### 识别记录页

小程序「拍照识别」页与 H5 拍照页底部都有「识别记录」，按未处置优先排列：

- 待办里的「去处置」会直接跳到识别记录区，点开未处置记录即可按建议处置；
- 处置成功后列表状态同步刷新，不再出现「点了去处置却找不到记录」的断点。

### 适老化大字模式

- H5 与小程序「今日待办」顶部都有「大字模式」开关，切换后写入本地存储，所有页面整体放大字号（H5 用 `content.font-lg`，小程序用 `fontClass`），刷新 / 重进保持；
- H5 页面同时允许双指缩放，浏览器缩放与大字模式可叠加。

## 演示流程

以下步骤按推荐顺序排列，使用首次启动写入的种子数据；除特别注明外，只需后端已启动。

1. **电子档案** — 小程序「我的果园」：果树分区示意图 + 地块档案；进入地块查看农事记录、用药台账、产量趋势。
2. **病虫害识别 + 处置闭环** — 「拍照识别」拍一张叶片（或演示模式选类别）→ 返回类别、置信度、防治建议；
   输入「距采收 5 天」会看到安全间隔期过滤药剂的告警；系统会高亮建议处置并说明理由
   （如「距采收 5 天，药剂来不及过间隔期 → 建议人工清除」）；点「按建议用药」写用药台账并回链本次识别，
   待办里的「未处置识别」随之销项；也可选「人工清除 / 误判 / 忽略」。
3. **品质溯源** — 「批次二维码」生成/展示二维码 → 点「扫一扫」对准二维码，或输入 `LZ-P03-20260702-0001`（已放行）
   与 `LZ-P01-20260708-0002`（已拦截），对比三段式溯源与哈希存证链；存证链旁显示「链校验通过 · N 条」。
   H5 扫码使用本地 `jsQR` 解码：相机可用时实时扫；`http://局域网IP` 或相机被拒时自动退化为「拍照 / 相册选图」，仍可手动输码。
   可选演示：运行 `python tools/hash_chain_demo.py tamper LZ-P03-20260702-0001` 改写一条存证原文 → 刷新页面 →
   徽章变红并指出第几条被篡改；再运行 `python tools/hash_chain_demo.py restore` 恢复。
   点「打印合格证」→ 打印预览中只输出一页合格证；拦截批次带红色「已拦截 · 不得销售」。
4. **数据看板** — 打开 `/dashboard`：产量趋势、用药堆叠、虫害趋势、虫害热力图与拦截警示卡片；
   下方「用药合规明细」表逐条列出最早可采日，点「导出 CSV」可下载给收购商。
5. **识别与待办联动** — 待办里的「去处置」直达未处置识别记录（识别→处置→销项闭环完整）；
   联网时待办会出现「天气预警：未来利于霜疫霉病发生」；点顶栏「大字」切换适老化字号。
6. **采前采后** — 地块页看「采收窗口」（最佳期 / 窗口剩余 / 物候期）；批次页登记「预冷完成 → 装车发运 → 确认到货」，
   离树超 24 小时未预冷会在待办里变成 critical；录入一条「不合格」农残检测，批次立即变「已拦截」，
   溯源页与合格证同步显示检测项与冷链节点。
7. **巡园与语音** — 识别页一次选多张照片，生成「巡园报告」（异常计数 / 重点地块 / 监测建议）；
   填报页点麦克风说一句农事备注，自动转成文字（需正式 AppID 并完成插件授权，测试号不显示麦克风）。

## 目录结构

```
lychee-orchard/
├── run.py                  # 一键启动（HOST/PORT 可配）
├── requirements.txt
├── .env.example            # AI Key / 二维码地址配置模板
├── backend/
│   ├── main.py             # 应用装配 + 识别/上传/二维码/指标/页面
│   ├── config.py           # .env + 环境变量
│   ├── db.py               # SQLite 建表与连接；DATABASE_URL 时切 Postgres
│   ├── pg.py               # Postgres 适配层：占位符 / RETURNING / schema-per-tenant
│   ├── services/audit.py   # 登录/提案/租户/地块操作审计
│   ├── schemas.py          # HTTP 请求 / 响应模型
│   ├── rules.py            # 农药库 + 病虫害知识库 + 防治建议规则引擎
│   ├── ai_service.py       # 视觉识别（OpenAI 兼容接口）/ 本地模拟降级
│   ├── photo_quality.py    # 拍摄质量门控（清晰度/亮度/对比度/分辨率）
│   ├── traceability.py     # 批次编码 + 哈希链存证
│   ├── weather.py          # Open-Meteo 天气 → 霜疫霉病风险 / 裂果取数（缓存 + 静默降级）
│   ├── maturity.py         # 采收窗口 + 物候期（纯日历规则）
│   ├── crack.py            # 裂果风险（久旱转雨 + 品种敏感度 + 物候期）
│   ├── patrol.py           # 巡园报告聚合（纯函数）
│   ├── observability.py    # 进程内指标：HTTP / 视觉调用 / Agent 轨迹
│   ├── auth.py             # JWT / X-API-Key 鉴权（默认关闭）
│   ├── access.py           # 用户级地块归属/授权过滤
│   ├── tenancy.py          # 租户上下文（database-per-tenant）
│   ├── maintenance.py      # 过期数据清理
│   ├── migrations.py       # 运行时 Alembic 入口
│   ├── rate_limit.py       # 进程内滑动窗口限流
│   ├── idempotency.py      # Idempotency-Key 去重
│   ├── tracing.py          # 可选 OpenTelemetry span
│   ├── errors.py           # 统一错误信封：code / message / detail / request_id
│   ├── routers/            # HTTP 路由：地块/用药/批次/待办/看板/巡园 + Agent
│   ├── services/           # 业务服务：安全/识别/批次/待办/看板/提案/巡园任务
│   ├── repositories/       # SQL 数据访问：plots/recognitions/batches/agent...
│   ├── agent/              # 受控 Agent：工具注册、JSON/原生规划、安全门、提案
│   └── seed.py             # 演示种子数据
├── miniprogram/            # 微信小程序（果农端）
│   ├── pages/todo|plots|plot|scan|form|trace|batches|kb|kb-detail|login/
│   └── utils/
│       ├── config.js       # 后端地址（真机预览改这里）
│       └── font.js         # 大字模式偏好（本地存储）
├── frontend/
│   ├── mobile.html         # H5 果农端外壳（多视图 + 底部 tabBar）
│   ├── css/mobile.css      # 果农端设计系统（与 app.wxss 同一套绿色规范）
│   ├── js/mobile.js        # H5 路由与页面逻辑（与小程序逐页对应）
│   ├── js/vendor/jsQR.js   # 本地二维码解码（Apache-2.0，仅扫一扫时按需加载）
│   ├── dashboard.html      # 数据看板（ECharts）
│   ├── admin.html          # 租户管理（登录 / 开通 / 列表）
│   ├── trace.html          # 品质溯源页（含二维码）
│   └── css/app.css         # 看板 / 溯源页样式
├── tools/
│   ├── hash_chain_demo.py  # 哈希链篡改 / 还原演示
│   ├── fetch_eval_images.py # 评测集图片自动抓取（iNaturalist + 图搜，生成核对页）
│   ├── prelabel.py         # 评测集批量预标注（模型先打标，人工改错）
│   ├── eval_vision.py      # 识别评测：准确率 / 分类召回 / 混淆 / 拒答
│   ├── calibrate_vision.py # 置信度校准：ECE / risk-coverage / 分类召回
│   ├── make_token.py       # 生成演示 JWT
│   ├── create_user.py      # 创建租户用户（交互输入密码）
│   └── eval_agent.py       # 诊断 Agent 轨迹评测：工具 / 参数 / 安全 / 回退
├── tests/                  # unittest 测试：核心业务 / Agent / 鉴权 / 迁移 / 契约
├── docs/                   # 设计、评测与项目材料
├── .github/workflows/ci.yml
├── migrations/             # Alembic baseline（SQLite/Postgres 共用定义）
├── alembic.ini
├── static/                 # echarts.min.js + 上传图片
├── logs/                   # 视觉调用 / Agent 轨迹 JSONL（运行时生成）
└── data/
    ├── orchard.db          # SQLite 数据库文件（自动生成）
    └── eval/               # 评测集（图片与 labels.csv 仅本地，不进仓库）
```

> `.env`、`data/orchard.db`、`logs/`、评测图片和 `labels.csv` 均已加入 `.gitignore`；仓库只保留 `.env.example`。

## 鉴权与多租户

默认 `AUTH_ENABLED=0`，仅适合本地演示。对外部署应开启鉴权，并同时配置 `JWT_SECRET`（未配置时鉴权接口返回 503）和 `CORS_ORIGINS` 白名单。开启后：

- 业务接口需要 `Authorization: Bearer <JWT>`；
- JWT 的 `tenant_id` 决定使用哪个数据库：`data/orchard.db`（default）或 `data/tenants/<tenant>.db`；
- 采用 database-per-tenant，物理隔离，避免漏加 `tenant_id` 造成越权；
- 溯源、知识库、健康检查保持公开；非默认租户的二维码会带 `&tenant=`；
- 管理接口也兼容 `X-API-Key`；
- 管理员可 `GET/POST /api/admin/tenants` 查看/开通租户；
- 租户内还有用户级归属：`plots.owner_id` + `plot_assignments`；`admin` 看全租户，`farmer` 看自己/被授权地块，`technician` 看被授权地块；看板、待办、批次、识别、Agent 查询都会按地块权限过滤；
- 管理员可在 `GET /api/admin/plots` 查看地块、分配/解除授权、转移 owner，并通过 `GET /api/admin/audit` 查看审计日志。

```bash
# 创建用户（密码交互输入，不进 shell history）
python tools/create_user.py --tenant default --username farmer --role farmer

# 登录拿 access + refresh
curl -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"tenant_id":"default","username":"farmer","password":"..."}'

# 管理员开通租户（可 seed_demo=true 写入演示数据）
curl -X POST http://127.0.0.1:8000/api/admin/tenants \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  -d '{"tenant_id":"farm-a","seed_demo":false}'
```

浏览器打开 `http://127.0.0.1:8000/admin` 可登录并管理租户；H5 果农端会自动弹出登录框并自动刷新 token，小程序有独立登录页，看板也会在 401 时提示登录。

设计、限制和 Postgres 迁移路径见 [docs/tenancy.md](docs/tenancy.md)、[docs/postgres-migration.md](docs/postgres-migration.md)。

## 工程化措施

- **上传校验**：不信任文件名和 `Content-Type`，检查 magic bytes、Pillow 解码、边长与总像素；默认单张 10MB、最长边 12000px、总像素 40MP，超出直接 400。
- **游标分页**：识别记录、农事记录、用药记录支持 `before_id`，响应头返回 `X-Next-Cursor`，响应体仍是数组，旧前端不用改。
- **提示词版本**：视觉与 Agent 各有一个版本号（`backend/prompt_versions.py`），写入调用日志、Agent trace 和响应；改提示词时能对应到评测结果。
- **置信度校准**：`tools/calibrate_vision.py` 读取评测 JSON，输出 ECE、risk–coverage 和分类别召回，帮助选择拒答阈值，而不是只盯 Top-1。
- **错误与健康检查**：统一错误信封 `{code,message,detail,request_id}`；`/healthz`、`/readyz` 可直接接探针。
- **限流**：上传、识别、巡园 job、Agent 诊断按「租户 + IP + 路径」滑动窗口限流，默认 60 次/分钟，超限返回 429 + `Retry-After`。
- **幂等**：识别创建、通用上传、巡园 job 三个写接口支持 `Idempotency-Key`，重复提交返回第一次结果，内容不一致返回 409。
- **链路追踪**：`OTEL_ENABLED=1` 时输出 HTTP / 视觉调用 / Agent 工具 span，默认关闭。
- **接口契约**：业务 JSON 接口均有 `response_model`；核心业务用强类型模型，动态看板/统计用 `extra="allow"`；OpenAPI 契约测试逐条检查关键路径与 200 响应 schema。
- **CI**：ruff + 核心模块 mypy + 228 项 unittest + Alembic upgrade/downgrade + Postgres 16 冒烟 + JS 语法 + Agent mock 评测。
- **Postgres**：设置 `DATABASE_URL=postgresql://...` 时走 `backend/pg.py` 适配层（psycopg + schema-per-tenant）；当前仅通过适配层单测与 CI 冒烟验证，见「验证与已知限制」。
- **安全**：登录失败锁定、JWT `kid`、refresh token 清理、CORS 白名单、安全响应头、敏感操作审计。
- **迁移**：`migrations/` 是 Alembic baseline；SQLite 新库登记 baseline，已有库走 `alembic upgrade head`；启动清理过期 refresh token / 幂等键 / Agent run，和 `backend/db.py` 共用 schema 定义；`DATABASE_URL=sqlite:///... alembic upgrade head` 可从空库建表，Postgres 方言会把 `AUTOINCREMENT/PRAGMA` 换成标准写法。

```bash
python tools/calibrate_vision.py \
  --input data/eval/ab-896.json \
  --out data/eval/calibration-896.md \
  --json data/eval/calibration-896.json

# 空库建表 / 回滚
DATABASE_URL=sqlite:///data/orchard.db python -m alembic upgrade head
DATABASE_URL=sqlite:///data/orchard.db python -m alembic downgrade base
```

## 验证与已知限制

**已验证**（截至当前提交）：

- `python -m unittest discover -s tests -v`：228 项测试通过（开发机 Python 3.13.2）；
- CI 在 Python 3.11 上运行同一测试套件，并执行 ruff、核心模块 mypy、Alembic `upgrade head` / `downgrade base`、Postgres 16 冒烟和 JS 语法检查；
- `python tools/eval_agent.py --planner mock --fail-on-safety-violation`：确定性 Agent 轨迹评测，要求 0 安全违规；
- `python tools/eval_vision.py` 可在自建评测集上复现识别指标（需本地图片与 `labels.csv`，两者不入库）。

**未覆盖或明确不支持**：

- Postgres：只有适配层单测和 CI 冒烟，未做真实业务数据迁移、并发压测和长时间运行验证；
- 多 worker：限流、指标、巡园 job 状态都在进程内，多实例部署会失真；
- 异步任务：巡园 job 使用线程池，进程重启后不会续跑，只能查询已落库的快照；
- 哈希链的证明范围：只能证明存证写入后未被修改，不能证明录入时数据本身为真，也不覆盖直接修改业务表的情况（详见「一物一码」）；
- 小程序语音：测试号无法使用插件，需要正式 AppID 并完成插件授权。

## 关键设计决策

1. **识别只给类别，用药走规则库**：AI 结果不直接变成用药建议，避免超范围用药；临近采收自动过滤长间隔期药剂。
   识别后必须落处置（用药 / 人工清除 / 误判 / 忽略），用药处置复用台账校验并回链识别，待办销项——形成「识别→处置→销项」闭环。
   系统还会按「风险等级 + 距采收天数 + 合规药剂」给出**建议处置及理由**并高亮对应按钮，果农确认或改选，避免让用户自己判断。
2. **安全间隔期自动驱动放行**：批次创建时校验该地块全部用药记录，未过间隔期的批次状态为 `blocked`，不生成销售溯源码。
3. **哈希链存证**：批次关键节点（种植/管护/销售）写入追加式哈希日志，每条携带上一条哈希；原文一并入库，校验时逐条重算，改任一条即断链并可定位到记录 ID。
4. **能砍则砍**：不引入时序库、消息队列、区块链；默认单库 + 单进程，保证本地可完整运行。代价是横向扩展、跨进程状态共享不在当前范围内。

## 诊断 Agent（工具层）

在识别流水线之外增加了一层可审计的受控 Agent：

- 7 个强类型工具：识别记录、知识检索、药剂、安全间隔期、天气、历史识别、用药提案；
- JSON-action 规划 + 最多 5 步 + 参数校验 + 超时 + 连续失败回退；
- 可选原生 tool calling：`AGENT_PLANNER_PROTOCOL=native`，适配器把 `tool_calls` 归一成内部 action，JSON 模式仍可回退；
- 代码安全门决定 `recommended_action`，模型只负责选工具和解释；
- 写操作只生成待确认提案，不直接落库；
- 提案可查看、确认、拒绝；确认时重新校验安全间隔期，重复确认幂等；
- 每次运行写 `logs/agent_traces.jsonl`，并把摘要/步骤落到 `agent_runs` / `agent_steps`；
- 响应里的 `planner.prompt_version` 与 trace 的 `run_start.extra.prompt_version` 可定位提示词版本；
- 无 Key、限流或规划输出无法解析时，自动回退到规则引擎，接口仍返回结构化答案。

```bash
curl -s -X POST http://127.0.0.1:8000/api/agent/diagnose \
  -H "Content-Type: application/json" \
  -d '{"recognition_id":1,"days_to_harvest":5,"include_trace":true}'

# 查看运行轨迹
curl -s http://127.0.0.1:8000/api/agent/runs/<trace_id>

# 确认用药提案（AUTH_ENABLED=1 时需要用户 JWT）
curl -s -X POST http://127.0.0.1:8000/api/agent/proposals/<proposal_id>/confirm \
  -H "Content-Type: application/json" -d '{"actor":"果农"}'

# 轨迹评测（不访问外网）
python tools/eval_agent.py --planner mock --fail-on-safety-violation
```

巡园长任务也支持异步：

```bash
# 提交多张照片，立即返回 job_id
curl -s -X POST http://127.0.0.1:8000/api/patrol/jobs \
  -F "files=@a.jpg" -F "files=@b.jpg" -F "plot_id=1" -F "force=true"

# 轮询或订阅 SSE
curl -s http://127.0.0.1:8000/api/patrol/jobs/<job_id>
curl -N http://127.0.0.1:8000/api/patrol/jobs/<job_id>/events
```

设计与评测口径见 [docs/agent-design.md](docs/agent-design.md)。

## 可观测性

- 每个 HTTP 响应带 `X-Request-ID`；Agent 轨迹沿用同一个 ID，便于把请求、工具调用、模型调用串起来；
- `GET /metrics` 输出 Prometheus 文本：HTTP 请求量/延迟、视觉调用、token、Agent 工具调用与回退；
- `GET /api/admin/usage?days=7` 汇总视觉调用与 Agent 轨迹：调用数、token、延迟 p95、工具分布、回退次数；
- 视觉与 Agent 的 JSONL 仍在 `logs/vision_calls.jsonl`、`logs/agent_traces.jsonl`；
- `/healthz` 存活探针，`/readyz` 检查 SQLite 可用性；
- 统一错误信封：`{code, message, detail, request_id}`，保留旧 `detail` 字段兼容前端；
- 可选鉴权：`AUTH_ENABLED=1` 时，`/metrics`、`/api/admin/usage` 需要管理员 JWT 或 `ADMIN_API_KEY`，提案确认需要用户 JWT。

```bash
curl -s http://127.0.0.1:8000/metrics | head
curl -s http://127.0.0.1:8000/api/admin/usage?days=7
```

说明：指标保存在单进程内，适合当前单 worker 演示；多 worker 部署应换成 Prometheus client / OTLP。指标按事件出现，未发生视觉调用或 Agent 运行时对应 series 不会出现。

CI 配置在 `.github/workflows/ci.yml`：单元测试、静态检查、迁移往返、Postgres 冒烟、JS 语法检查与 Agent mock 评测，不使用 Docker Compose。

## 常见问题

- **小程序请求失败**：确认后端已启动、`utils/config.js` 地址正确，并在开发者工具关闭域名校验。
- **识别显示「本地模拟」**：未配置 `VISION_API_KEY` 或云端调用失败，检查 `.env` 后重启；后端日志里会有降级原因（如 `mock_fallback(HTTPStatusError)`）。
- **天气地区保存失败**：地理编码查不到区县名时，输入上一级城市名（如「从化」→「广州」）；提示 502 说明 Open-Meteo 暂时不可用，稍后再试，已保存的地区不受影响。
- **云端返回 400 / 1210**：优先检查模型是否支持 base64 传图（`glm-4v-flash` 不支持，用 `glm-4.1v-thinking-flash`），以及 `VISION_BASE_URL` 是否为 OpenAI 兼容端点。
- **病虫害结论变成「无法判断」**：可能触发了二次确认——模型在复核时认为图中没有该症状。请重新拍摄清晰、对焦病斑的照片，或人工复核；界面会标注「二次确认：未通过，已降级」。若复核调用本身失败，会保留首轮结论并标注「复核不可用」。
- **给 `.env` 设置 `VISION_CONFIRM=0`** 可关闭二次确认，回到单次调用。
- **二维码在手机上打不开 H5**：默认二维码内容是溯源码本身；需要 H5 链接时配置 `QR_BASE_URL`，且该域名需公网可访问。
