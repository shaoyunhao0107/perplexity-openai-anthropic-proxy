# Perplexity OpenAI Proxy

把 `perplexity-ai` 封装成一个本地 OpenAI 兼容 API，并尽量兼容 Cherry Studio / OpenWebUI / OpenAI SDK。

## 这份目录的目标

这是一个**可搬运**版本：

- 自带 `vendor/perplexity-ai`
- 新电脑第一次执行 `install.ps1`
- 之后直接执行 `run.ps1`
- 默认监听 `127.0.0.1:8787`

## 当前能力

- `GET /health`
- `GET /v1/models`
- `POST /v1/chat/completions`
- `POST /v1/responses`
- `POST /v1/messages`（Anthropic / Claude SDK 风格）
- Bearer API Key
- `x-api-key`（Anthropic 风格）
- 非流式响应
- 流式响应（SSE）

## 模型展示名

`/v1/models` 默认展示：

- `pplx-auto`
- `pplx-pro`
- `pplx-reasoning`
- `pplx-deep-research`
- `sonar`
- `gpt-5.4`
- `claude-sonnet-4.6`
- `gemini-3.1-pro`
- `grok-4.1`

注意：其中部分新名字会在内部映射到当前 `perplexity-ai` 支持的旧标识。

## 新电脑安装

### 1. 准备环境

需要：

- Windows PowerShell / pwsh
- Python 3.11+（建议）
- 本地可用代理（如果访问 Perplexity 需要）

### 2. 第一次安装

```powershell
cd perplexity-openai-proxy
.\install.ps1
```

它会自动：

- 创建 `.venv`
- 安装 `requirements.txt`
- 安装 vendored `perplexity-ai`
- 生成 `.env`

### 3. 配置 `.env`

至少确认这些：

```env
PROXY_HOST=127.0.0.1
PROXY_PORT=8787
PROXY_API_KEYS=sk-local-demo
PROXY_DEFAULT_MODEL=claude-sonnet-4.6
PROXY_LANGUAGE=en-US
PROXY_ENABLE_STREAM=true
PROXY_HTTP_PROXY=http://127.0.0.1:7897
PROXY_HTTPS_PROXY=http://127.0.0.1:7897
PROXY_PERPLEXITY_COOKIES=
```

`PROXY_PERPLEXITY_COOKIES` 支持两种写法：

1. JSON 对象
2. 浏览器里直接复制出来的整串 Cookie 字符串

## 启动

```powershell
.\run.ps1
```

默认：

- 不开启 `--reload`
- 自动带上 `HTTP_PROXY` / `HTTPS_PROXY`
- 自动设置 `PYTHONUTF8=1`

如果你真要热重载：

```powershell
$env:PROXY_RELOAD='true'
.\run.ps1
```

但**不建议**在 Cherry Studio 正常使用时开热重载，因为它可能导致请求中途断开。

## 接入配置

### Cherry Studio

- 类型：OpenAI / OpenAI-Compatible
- Base URL：`http://127.0.0.1:8787/v1`
- API Key：`sk-local-demo`
- 模型：`claude-sonnet-4.6`

### OpenWebUI

- Base URL：`http://127.0.0.1:8787/v1`
- API Key：`sk-local-demo`

### OpenAI SDK

```python
from openai import OpenAI

client = OpenAI(
    api_key='sk-local-demo',
    base_url='http://127.0.0.1:8787/v1',
)

resp = client.responses.create(
    model='claude-sonnet-4.6',
    input='k8s部署方案有哪些？',
)

print(resp.output_text)
```

### Anthropic SDK

```python
from anthropic import Anthropic

client = Anthropic(
    api_key='sk-local-demo',
    base_url='http://127.0.0.1:8787',
)

resp = client.messages.create(
    model='claude-sonnet-4.6',
    max_tokens=1024,
    messages=[
        {'role': 'user', 'content': '帮我写一个 FastAPI hello world'}
    ],
)

print(resp.content[0].text)
```

当前 `/v1/messages` 已兼容：

- `x-api-key`
- `messages`
- `system`
- `max_tokens`
- `temperature`
- `top_p`
- `stop_sequences`
- `stream=true`

说明：

- `tools` / `tool_choice` 目前先**接受但不真正执行工具调用**
- 更适合作为 **Anthropic SDK / Claude 风格客户端接入层**
- 如果后面要继续追 Claude Code 的更严格兼容，可以再补更细的事件/错误格式

## 迁移到另一台电脑的推荐方式

### 方式 A：直接复制整个目录

把整个 `perplexity-openai-proxy` 文件夹打包带走，包括：

- `app/`
- `vendor/perplexity-ai/`
- `requirements.txt`
- `install.ps1`
- `run.ps1`
- `.env.example`

**不要复制这些：**

- `.venv/`
- `.env`

因为 Windows 下 `.venv` 里的 `pip.exe` / `uvicorn.exe` 启动器会写死原机器路径，跨电脑直接搬过去会炸。

新电脑只需要：

```powershell
.\install.ps1
.\run.ps1
```

### 方式 B：git 拉代码

如果你要放到 git 仓库，建议：

- **提交代码、脚本、vendor 依赖**
- **不要提交 `.env`**
- 每台电脑自己填 `.env`

## 打包分发

如果你想直接生成一个可分发 zip：

```powershell
.\package.ps1
```

打包结果会在：

- `dist\perplexity-openai-proxy-时间戳.zip`

默认会自动排除：

- `.venv`
- `.env`
- `dist`
- `.git`
- `__pycache__`
- `*.pyc`
- `*.pyo`
- `*.pyd`
- `*.log`

生成出来的 zip 可以直接发到另一台电脑，然后执行：

```powershell
.\install.ps1
.\run.ps1
```

## 常见坑

### 1. `Failed to fetch`
通常不是接口协议错，而是：

- 本地代理没启动
- 端口没监听
- 服务被热重载打断
- 代理端口冲突

先测：

```powershell
curl http://127.0.0.1:8787/health
```

### 2. `No remaining pro queries`
说明：

- 代理通了
- 登录态也可能有
- 但当前账号没有可用的 Pro 配额

### 3. 输出变成一大串内部 JSON
那是上游 Perplexity 的流式元数据被当正文了。当前版本已经修过，只提取主回答文本块。

### 4. 回复重复
那是因为 Perplexity 同时返回多个文本块（如 `ask_text` 和 `ask_text_0_markdown`）。当前版本已只取主块。

### 5. 中文乱码
Windows 终端本身可能乱码，但 HTTP JSON 通常仍然是 UTF-8。当前启动脚本会设置 `PYTHONUTF8=1`。

### 6. Cherry Studio 能识别模型，但聊天时报错
Cherry Studio 实际可能走的是 `/v1/responses` 而不是 `/v1/chat/completions`。当前版本已兼容两者。

## 安全提醒

- `.env` 里的 Cookie 等于登录态，**不要进 git**
- 不要把 Cookie 发群里或公开贴
- 如果你怀疑泄露，去 Perplexity 重新登录 / 失效旧会话

## 建议的最终交付方式

如果你的目标是“别的电脑直接能用”，我推荐你保留这个目录结构，然后：

1. 提交到私有 git 仓库，或直接打 zip
2. 每台电脑只做两步：
   - `install.ps1`
   - `run.ps1`
3. 每台电脑自己填 `.env`

这样最省事，也最稳。
��电脑只做两步：
   - `install.ps1`
   - `run.ps1`
3. 每台电脑自己填 `.env`

这样最省事，也最稳。
