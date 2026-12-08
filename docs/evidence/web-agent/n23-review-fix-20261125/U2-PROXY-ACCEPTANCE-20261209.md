# U-2 验收报告 · `/api` 代理真实链路

- 立项：`P3-FIX-PLAN-v8.md` §14.1 U-2（证据缺口·环境类）
- 裁定：老师第 34 轮 Q5「U-2 必须走真实代理和真实后端」、第 36 轮 Q10「U-2 可在 `d9a91e2a` 上取证」
- 取证时间：2026-12-09 00:02 ~ 00:10（Asia/Shanghai）
- 基线：`d9a91e2a8dd4a32f7499b8ddcd182944a055a946`（R-5 提交前）

---

## 1 判据（§14.2 U-2 原文）

> 经代理路径（非直连）完成上述调用，且**响应与直连一致**。
> §14.1 约束：U-1～U-3 属证据缺口，**不得以隔离页面验收（假 API）结果替代或掩盖**。

⇒ 本报告全部为**真实后端 + 真实 Vite dev server**，无 mock。

---

## 2 环境（实测）

| 项 | 值 |
|---|---|
| 后端 | `python -m quantstudio.web --mode fixture --port 8300`，PID 58492 |
| 隔离根 | `%TEMP%\qs-u2`（`QS_WEB_EXPECT_ROOT` = `QUANTSTUDIO_DATA_ROOT`） |
| token | `<隔离根>/web_session.token`，43 字符 |
| 前端 | `npx vite --port 5173`，PID 61932 |
| 代理配置 | `webapp/vite.config.ts:17-19` `proxy: {'/api': 'http://127.0.0.1:8300'}` |
| 端口状态 | 启动前 8300 / 5173 **均空闲**（无需改端口） |

---

## 3 三项对照（直连 vs 代理）

### 3.1 `GET /api/deploys/ptrade/products`

| 通道 | 状态 |
|---|---|
| 直连 `127.0.0.1:8300` | **200** |
| 代理 `127.0.0.1:5173` | **200** |

左右两侧 `products` 载荷**逐字段一致**（`name` / `strategy_id` / `path` / `sha256` /
`mtime` / `gen_sidecar` / `eligible` / `reason_code`）：

```
sha256 = c06695b386716b533afd5f4d2894a77f0776a78e74b47fd13f6a8f4fb199bbf0
mtime  = 1796714864.4021692
eligible = True
```

### 3.2 `GET /api/deploys/ptrade/zzzznotexist`（404 语义穿透）

| 通道 | 状态 | `error.code` |
|---|---|---|
| 直连 | **404** | `NOT_FOUND` |
| 代理 | **404** | `NOT_FOUND` |

⇒ 代理不是「一律 200」的黑洞，错误码原样透传。

### 3.3 `POST /api/deploys/ptrade`（R-5 新契约）

用根内**错误后缀**文件（`.txt`）触发 `PATH_SUFFIX`：

| 通道 | 状态 | `error.code` |
|---|---|---|
| 直连 | **422** | `PATH_SUFFIX` |
| 代理 | **422** | `PATH_SUFFIX` |

⇒ **同时验证了代理链路与 R-5 修复在真实服务中生效**（修前此处为 403）。

### 3.4 完整建单 → 查询链路（经代理）

| 步骤 | 结果 |
|---|---|
| `POST /api/deploys/ptrade` | **200**，`job_id = 3a25a46b434a4a1f` |
| `GET /api/deploys/ptrade/3a25a46b434a4a1f` | **200**，`state = running` |
| `snapshot_sha256` | 存在（可作后续解除的前像） |

⇒ 真实子进程写入的清单可经代理查询到，非假 API。

---

## 4 结论

| 判据 | 结果 |
|---|---|
| 经代理（非直连）完成调用 | **✔** 全部经 `127.0.0.1:5173` |
| 响应与直连一致 | **✔** 3 项对照逐位一致 |
| 非假 API | **✔** 真实后端 8300 + 真实 vite 5173 |
| 建单链路打通 | **✔** POST 200 → GET 200 |

**U-2 关闭。**

---

## 5 复现命令

```bash
# 1) 后端（隔离根）
set QS_WEB_EXPECT_ROOT=%TEMP%\qs-u2
set QUANTSTUDIO_DATA_ROOT=%TEMP%\qs-u2
python -m quantstudio.web --mode fixture --port 8300

# 2) 前端（另一窗口）
cd webapp && npx vite --port 5173

# 3) 对照（脚本见本会话 $env:TEMP\_u2.py / _u2b.py，逻辑已落本报告）
#    直连 http://127.0.0.1:8300   代理 http://127.0.0.1:5173
#    两者响应必须逐位一致
```

## 6 收尾

- 8300（PID 58492, python）、5173（PID 61932, node）**已停**，端口均已释放；
- 临时 bat/log 4 件已删；
- 探针目录 `_u2probe` / `_u2ok` 已清，无残留。

## 7 知识反哺检索留痕（铁律 21/22 · R1）

知识反哺：[无命中] `knowledge/**` 未检索到 Vite 代理链路验收／`/api` 透传相关条目，2026-12-09
