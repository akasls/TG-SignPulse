<h1 align="center">TG-SignPulse</h1>

<p align="center">
  轻量、安全优先、低内存占用的 Telegram 自动化签到与可视化工作流控制台（Vue 3 + FastAPI）
</p>

<p align="center">
  <a href="#核心功能">核心功能</a> ·
  <a href="#快速部署docker-compose">快速部署</a> ·
  <a href="#环境变量说明">环境变量</a> ·
  <a href="#安全与低配-vps-优化">安全与性能</a>
</p>

---

## 核心功能

- **可视化工作流画布与亮/暗双主题**：桌面端全功能点阵画布 + 移动端固定底栏与自适应纵向流编排，支持亮/暗双主题一键切换；支持定时签到、随机时段、间隔循环（5–1440 分钟 + 免打扰）、每日多时段（`08:00, 12:30, 21:00`）、关键词实时监控与签名入站 Webhook 触发，内置撤销/重做、未保存防丢拦截与实时执行日志抽屉。
- **丰富的自动化动作节点**：支持智能签到（自动 `/start`、过验证、加群、提取积分）、发送消息、点击内联/回复按钮、打开小程序验证、入群自动验证（按钮/私聊/算术/AI 识图）、频道投票（`vote_poll`）、讨论组跟评（`comment_post`）、真/假双分支条件判断、多目标串行切换（`switch_target`）、Webhook 外部请求、正则提取与变量传递、AI 总结与自定义推送通知。
- **批量 Telegram 运维与工作流治理**：内置批量加群/订阅（`join_chat`）、批量启动 Bot（`start_bot`，支持 `?start=` 邀请链接）、批量退群/取关（`leave_chat`）、批量删对话/拉黑（`manage_chat`）及规则扫描清理（`cleanup_dialogs`，默认预览不真删），支持 `.txt` 批量导入、随机乱序与单次上限；工作流支持 `#标签` 分组筛选、版本快照一键回滚与 24 小时排程时间轴。
- **中文优先变量与零请求实时预览**：工作流内置变量、模板与 AI 生成器统一使用易懂中文占位符（`{账号}`、`{提取值}`、`{最新回复}`、`{关键词}`、`{正则提取}`、`{账号变量.名称}`、`{全局变量.键名}`，100% 兼容原有英文变量），提供分组变量选择器、`|url` / `|json` 安全转义实时预览及未识别/拼写错误变量红字告警。
- **小程序人机验证打码兼容**：原生兼容 **CapMonster Cloud**、**Captcha.run**、**YesCaptcha** 与 **2Captcha** 打码平台（支持 Turnstile / reCAPTCHA / hCaptcha / CF 托管挑战，设置页支持一键连通性测试与余额查询）；内置可选 Playwright/Chromium 浏览器镜像变体（`ghcr.io/akasls/tg-signpulse:browser`）。
- **可视化会话选择器（头像 + Telegram 分组）**：在工作流编辑页点击「选会话」即可按需读取账号对话列表，自动展示会话头像、支持切换账号的 Telegram 原生分组与已归档会话，并支持按 `@用户名` 实时解析目标。
- **AI 白话一键生成任务流**：在工作流页或画布顶部点击「AI 生成」，输入自然语言即可自动构建节点与连线（未配置 AI API 时自动降级本地智能解析）；支持单任务一键调试运行、模拟演练与实时观测输出。
- **多账号、代理池与薅羊毛闭环**：支持扫码 / 验证码 / Session String 导入登录（**永久禁止导出 Session 凭据**），账号页支持多选批量打 `#分组标签` 与均衡分配代理；内置代理池定时测活与故障转移、战利品/卡密库、Alpha 线报雷达、临时群自动退群清理、连续失败自动熔断暂停与授权吊销早停保护。
- **多渠道通知与远程控制**：原生支持 Telegram Bot / Bark / Webhook 多渠道并行推送，内置 7 种 Webhook 模板（自定义 JSON、Server酱、PushPlus、ntfy、企业微信、飞书、钉钉）、失败告警冷却去重、每日汇总日报，以及可选的轻量 Telegram 控制 Bot（支持 `/tasks #标签`、`/run #标签`、`/kickall` 等指令，关闭时零命令暴露）。
- **AI 智能体开放 API 与原生 MCP 服务**：在「设置 → 开发者 (MCP)」签发带权限作用域（`read` / `control` / `write`）与有效期的 `tgsp_...` 密钥并自带操作审计记录；原生支持 Streamable HTTP MCP（`/mcp`，31 个作用域工具 + 4 个只读资源）、本地 Stdio 桥接（`python -m backend.mcp_stdio`）及 OpenAPI 3.1 REST 接口（`/api/agent/*`、`/api/agent/openapi.json`）。
- **四重安全登录、活跃设备与数据备份**：支持 **账号密码 + TOTP 2FA（一次性恢复码）+ Passkey（WebAuthn 免密）+ Telegram 2 位数字匹配审批登录**；登录告警 Telegram 消息附带 **「一键踢下线全部设备」** 按钮（仅回调模式无需开启远程命令）；个人中心支持管理已绑定 Passkey、查看并按单台设备强制踢下线活跃会话；「设置 → 数据备份」内置本地加密快照一键回滚、每日 SQLite 滚动热备（保留 7 天）及脱敏 JSON 导入导出。

---

## 快速部署（Docker Compose）

```bash
git clone https://github.com/akasls/TG-SignPulse.git
cd TG-SignPulse
cp .env.example .env
# 按需修改 .env 中的端口、域名与安全项
docker compose up -d
# 启动后如需使用内置 Playwright/Chromium 自动过小程序显式人机验证，可改用 browser 镜像：
docker compose --profile browser up -d tg-signpulse-browser
```

启动后访问 `http://<你的服务器IP>:8080`：
- 首次启动会自动创建管理员账号并在数据目录写入 `0600` 权限初始密码文件 `.admin_bootstrap_password`（也可提前通过 `ADMIN_PASSWORD` 指定）。
- 建议登录后第一时间点击右上角 **个人中心** 修改密码（改密后自动销毁初始密码文件），开启 **TOTP 两步验证（2FA）** 并按需绑定 **Passkey** 或在「系统设置 → 通知推送」启用 **Telegram 数字匹配审批登录**。

### 本地源码开发

```bash
# 1. 安装后端依赖并启动
pip install -e ".[speedup]"
uvicorn backend.main:app --host 127.0.0.1 --port 8080 --reload

# 2. 测试并构建前端
cd frontend
npm ci
npm test        # Vitest 前端单元测试
npm run build   # 类型检查与生产构建（产物由 FastAPI 自动托管）

# 3. 运行后端全量测试
pytest tests -q
```

---

## 环境变量说明

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `PORT` | `8080` | Web 服务监听端口 |
| `TZ` | `Asia/Shanghai` | 定时调度与日志时区 |
| `APP_DATA_DIR` | `/data` | SQLite 数据库、Session 与工作流存储目录 |
| `APP_SECRET_KEY` | 自动生成 | JWT 与落盘加密主密钥（留空自动生成 48 字节高熵密钥并落盘 `0600`） |
| `APP_CORS_ALLOW_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | 允许跨域来源（逗号分隔） |
| `APP_TRUST_PROXY_HEADERS` | `false` | 部署在 Nginx/Caddy 反代后时设为 `true` |
| `APP_BLOCK_PRIVATE_WEBHOOKS` | `true` | 默认严格禁止外发请求访问内网与回环地址（内网自用可改为 `false`） |
| `APP_EMERGENCY_RESET_KEY` | 空 | 2FA 应急重置 API 密钥（留空仅允许服务器终端 CLI 重置） |

---

## 安全与低配 VPS 优化

- **纵深安全防护**：
  - **账号零泄露**：永久禁止 API/前端导出 Session String，配置导出与 Agent API/MCP 返回均自动脱敏；`.session_string`、AI Key、Telegram API Hash、打码与通知凭据、本地快照均基于 `APP_SECRET_KEY` 进行 Fernet 透明加密落盘并收紧 `0600` 权限。
  - **最小暴露面**：下线全部 WebChat 消息收发与媒体写入路由（返回 `410 Gone`），仅保留画布选 Bot/群组所需的只读会话、分组与头像检索。
  - **全面 Web 与运行时加固**：严格 `Content-Security-Policy`（含 `form-action 'self'`）/ `nosniff` / `DENY` / `COOP` / API `no-store` 响应头、`X-Request-ID` 全链路追踪与脱敏全局 500 异常处理、日志与堆栈凭据自动脱敏（JWT / `tgsp_` 密钥 / Bot Token / OpenAI Key / 代理密码）、全链路爆破限流、TOTP 一次性恢复码、全设备会话注销与改密即时吊销旧 JWT、SSRF/ReDoS/路径穿越与导入体量护栏、`/readyz` 就绪探针，以及非特权用户（`appuser`）Docker 运行。
- **低内存友好**：SQLite WAL 模式 + 单连接 8MB 缓存上限（`cache_size=-8000`）+ 索引化执行历史、单槽按需会话连接（90 秒闲置自动断开回收内存）、SSE 事件驱动唤醒、文件 `mtime` 缓存、GZip 压缩、前端路由按需拆包，`mem_limit: 512m` 即可平稳运行。

---

## 致谢与许可

- Telegram 协议交互基础参考自 [tg-signer](https://github.com/amchii/tg-signer)。
- 本项目采用 [BSD-3-Clause](LICENSE) 开源许可，仅供学习与个人合法合规的自动化效率管理使用，请遵守 Telegram 服务条款。
