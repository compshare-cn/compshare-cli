---
name: compshare
description: Manage CompShare GPU cloud resources and media generation tasks through the controlled CompShare MCP bridge.
description_zh: 通过受控 CompShare MCP 桥接查询和管理优云智算 GPU 云资源及视频、图片和语音生成任务。
description_en: Manage CompShare GPU cloud resources and media generation tasks through the controlled CompShare MCP bridge.
version: "0.5.12"
author: "CompShare"
---

# CompShare 优云智算

通过本 Connector 提供的 MCP 工具查询和管理 GPU 实例、镜像、云盘、US3、CFS、独享带宽、
团队资源与视频、图片和语音生成任务。凭证由 WorkBuddy Token 表单注入；不要要求用户在对话中
发送公钥、私钥或模型 API Key。

本 Connector 不提供产品知识库问答。用户询问产品文档或政策时，不要猜测，也不要尝试调用
已移除的 `ask` 命令。

## 总规则

1. 每个新会话先调用 `compshare_status`，确认 `ok: true`、CLI 版本和 API 连通性。
2. 参数或命令不确定时先调用 `compshare_help`，不要猜测当前 CLI 的选项、枚举或位置参数。
3. 查询、结构化帮助、`--dry-run` 和 `--print` 只调用 `compshare_read`。
4. 创建、付费、修改、删除、远程执行和文件传输只调用 `compshare_write`。
5. 调用写工具前，向用户展示准确对象、参数、价格或影响，并取得本次明确同意。参数变化后
   旧确认失效，必须重新确认。
6. 删除、重装、缩容相关操作和磁盘数据处置属于高风险操作。说明不可逆影响，并在读取当前
   资源后再确认。
7. 写操作只执行一次。超时或连接中断时结果可能已经生效；先查询资源状态，禁止直接重试。
8. 不使用 `--show-sensitive`，不展示密码、IP、访问 URL、登录命令或任何 Token。需要连接
   实例时，优先让连接器直接执行用户批准的远程命令。
9. 列表默认可能分页。需要全集时使用 `--all`，或根据 `meta.total`、`meta.returned`、
   `meta.offset` 继续读取，不能把第一页当作全部。

## MCP 工具

### `compshare_status`

检查 WorkBuddy 是否注入 GPU API 公钥/私钥、当前 CLI 版本和 API 连通性。`minimaxApiKey`
为 `false` 时需要补充媒体生成密钥。认证失败时，让用户在 Connector 设置中更新
凭证；不要改用 `compshare config`，也不要索取聊天中的明文密钥。

```json
{"timeout_seconds": 30}
```

### `compshare_help`

读取 CLI 的结构化真源帮助。`command` 是零到三个命令名，不包含开头的 `compshare`；
空数组读取根帮助。

```json
{"command": ["instance", "create"]}
```

重点读取 `result.data.command_path`、`result.data.parameters` 和 `result.data.commands`。

### `compshare_read`

执行白名单内的只读命令、安全预演或仅打印操作。`args` 是 CLI 参数数组，不包含开头的
`compshare`，也不要加入 `--json`。默认超时 30 秒，最长 900 秒。

```json
{"args": ["instance", "list", "--all"], "timeout_seconds": 30}
```

对原本会写入的命令，只有受支持的 `--dry-run` 或 `--print` 形式才会被只读工具接受。

### `compshare_write`

执行白名单内的写入、付费、远程命令或文件传输。调用前必须已取得真实用户确认；字段本身
不能替代确认。

```json
{
  "args": ["instance", "stop", "uhost-example", "--yes", "--timeout", "600"],
  "user_confirmed": true,
  "confirmation_summary": "用户确认停止 uhost-example，并了解运行任务会中断",
  "timeout_seconds": 660
}
```

CLI 本身要求确认的操作仍需在 `args` 中加入 `--yes`。若返回 `outcome: "unknown"`，按
`error.action: "check_existing"` 读取资源状态，不要重放写命令。

## 返回值

成功执行的桥接响应包含：

```json
{
  "ok": true,
  "exitCode": 0,
  "result": {
    "ok": true,
    "schema_version": "1",
    "data": {},
    "meta": {}
  }
}
```

同时检查桥接层 `ok`、`exitCode` 和 CLI `result.ok`。CLI 失败时，读取
`result.error.code`、`result.error.message` 和可选的 `result.error.details`。空 `items` 是
有效结果，不等于工具故障。

## 查询与创建实例

先查询可用区、镜像与真实库存：

```jsonl
{"args":["instance","zones"]}
{"args":["image","list","--source","platform","--region","cn-sh2","--zone","cn-sh2-02","--all"]}
{"args":["instance","search","--region","cn-sh2","--zone","cn-sh2-02","--gpu","4090","--image","IMAGE_ID","--available"]}
```

`instance search` 只有带 `--image` 时才检查真实库存。创建前必须通过只读工具调用
`instance create --dry-run`，展示选中的规格、库存、价格和请求参数。用户确认后，使用完全
相同的参数移除 `--dry-run`，加入 `--yes`，再调用写工具。不要在没有用户给定价格保护时
自行猜测 `--max-price`。

用户要求跳过库存预查时，在预演和创建命令中都加入 `--skip-capacity-check`，并指定
`--count`、`--cpu` 和 `--memory`。询价和 `--max-price` 保护仍然生效。

JSON 创建至少提供 GPU、每实例 GPU 数、CPU、内存、镜像、Region 和 Zone；不要触发交互
向导。创建超时后先 `instance list/show`，按幂等标识或创建时间核对，不能立即再次购买。

## 实例生命周期和远程任务

列表、详情、价格、账单、退款预估和等待状态使用只读工具。启动、停止、重启、删除、改名、
密码重置、重装、改配、计费变更、端口和定时关机变更使用写工具。

远程同步命令必须放在 `--` 后，并按写操作确认：

```json
{
  "args": ["instance", "ssh", "INSTANCE_ID", "--", "nvidia-smi"],
  "user_confirmed": true,
  "confirmation_summary": "用户确认在 INSTANCE_ID 上执行只读的 nvidia-smi",
  "timeout_seconds": 60
}
```

交互式 SSH 不受 MCP 支持。需要长时间运行的安装、训练或编译任务时，用
`instance job submit`，不要用同步 SSH。提交后通过 `job show` 或短轮询读取状态；日志使用
`job logs --tail` 或字节偏移读取，禁止 `--follow`。等待超时不会取消远程任务。

对于已通过终端命令 `compshare instance exec` 提交的 CPod 异步任务，可以用只读工具查询
`{"args":["instance","exec-result","TASK_ID"]}`。任务为 `Running` 时按需继续查询，执行失败时从
`error.details.output` 读取部分输出。提交 CPod 命令使用终端 CLI。

文件传输使用 `instance cp`，实例路径以 `:` 开头。它会读写 WorkBuddy 可访问的本地路径，
调用前必须确认源、目标和覆盖影响。

## 镜像、存储、带宽和团队

- 镜像 `list/show/progress/shares/tags` 为只读，使用 `image list --source community --favorite` 查询收藏。
  `create/update/delete/share/unshare/publish` 和收藏变更为写操作。发布社区镜像前确认其中不含密钥、密码或用户数据。
- 云盘 `list/price` 为只读；创建、挂载、卸载、扩容和删除为写操作。卸载前提醒用户先在
  实例内卸载文件系统；云盘只能扩容，不能缩容。
- CFS 使用 `storage cfs`：`list/show/price/resize-price/refund` 为只读；创建、扩容、删除、
  挂载和卸载为写操作，对应的 `--dry-run` 走只读工具。购买容量为 50-2048 GiB，先预演询价。
  给 `cpod-` 实例挂载时，如可用区内尚无 CFS，会自动购买 50 GiB、按月计费 1 个周期的存储；
  运行中的实例挂载或卸载可能重启。现有 `storage us3 attach` 对容器也有相同行为，必须先告知
  费用与中断影响、获得用户同意，再使用 `--yes`。创建实例的 `--cfs` 只挂载已有 CFS，不自动购买。
  挂载或卸载非默认项目的实例时使用 `--project ID`。
- CFS 删除前先备份并卸载实例；`delete --recycle` 只允许自动卸载已停止实例，仍拒绝运行中的挂载。
- 独享带宽 `list/instances` 为只读。购买、改配和删除先通过 `--dry-run` 询价或查看退款，
  再确认执行。购买后已有实例不会自动切换带宽。
- 团队列表、详情、成员、账单和审计为只读；团队、邀请、成员备注和额度变更为写操作。
  账单 CSV 导出不通过 MCP 提供；改为读取分页后的结构化账单数据。

## 视频、图片与语音生成

媒体命令使用 Token 表单中的独立 `COMPSHARE_MINIMAX_API_KEY`。缺失时让用户在 Connector
凭证中填写视频工作台的 `sk-ml-` 密钥。积分余额和套餐分别用 `aigc points`、`aigc packages` 查询。

### 通用视频生成

用 `compshare_read` 调用 `aigc video models`，再用 `aigc video models --model MODEL` 查看规格。
迁移视频脚本时，从目录中选择匹配目标分辨率和画幅的 `--width`、`--height`。
`aigc video skills` 查询可用 Skill。使用 Skill 时同时传 `--optimize-prompt` 和 `--skill-id`。
先用只读工具运行 `aigc video quote` 获取积分报价，`aigc video create --dry-run` 仅展示本地请求。
将报价 `result.data.quote.PointCost` 和请求展示给用户确认后，用 `compshare_write` 调用 `aigc video create --yes`。
使用 `--idempotency-key` 指定提交标识，重试同一次提交时沿用原键。
MiniMax H3 使用 `--model minimax-h3-std` 并直接传目录中的目标宽高，例如横屏 2K 用 `2520 × 1440`。
旧脚本的 `minimax-h3` 加 768p 宽高和 `--super-resolution` 仍可提交。
模型支持预约时，在 `quote` 和 `create` 中传 `--scheduled-at`，值为未来 7 天内的 Unix 秒时间戳。
需要逐任务回调时，在 `create` 中传公网 HTTP(S) `--callback-url`，并提醒用户在凭证外的环境变量
`COMPSHARE_VIDEO_CALLBACK_TOKEN` 中设置可选令牌。批量任务逐条推送进度和成片链接。

`aigc video list/show/output` 走只读工具。用 `result.data.task_ids` 中的 ID 查询状态，成功后用
`output` 查询成片。连接器会继续脱敏签名 URL。`aigc video cancel TASK_ID --yes` 和
`aigc video upload FILE --yes` 走写工具。上传图片和视频时提供宽高，上传音频和视频时提供时长。
上传结果的 `result.data.object_key` 用于 `--first-frame`、`--last-frame` 或可重复的
`--reference-image`、`--reference-video` 和 `--reference-audio`。[通用视频生成 API](https://compshare.cn/docs/minimax-h3/api/video-generation-api)

### 图片与语音

图片先读取 `aigc image config`，语音先读取 `aigc audio pricing` 和 `aigc audio voices`。
通过 `create --dry-run` 预演，展示参数及费用影响后确认写入。取消、删除任务和上传素材也属于写操作。

图片默认使用 Qwen-Image-2.1 和 1K。可在 `aigc image config` 和 `aigc image create`
同时指定 `--model MiniMax-H3-Image`，使用该模型的 1K、2K、4K 档位。所选档位价格为
`null` 时暂不可用。

图片和语音参考素材通过 `aigc image upload`、`aigc audio upload` 登记后使用资产 ID。

语音默认使用 IndexTTS 2.5。`aigc audio create --model indextts2` 选择 IndexTTS2，支持
`ZH`、`EN` 及 `pinyin`、`alias` 读音规则。切换模型时使用新的幂等键。

`aigc audio upload --duration-ms` 用于语音参考素材，时长为 500～30000 毫秒，文件最多 15 MiB，
与视频生成中的参考音频限制不同。语音生成结果由组织媒体库管理，自动清理默认关闭，
开启后按组织的保留时长或容量设置清理。未使用的语音参考素材默认保留 7 天；
保存的自定义音色单独保留。删除已完成任务会同时删除结果文件。

## 故障恢复

- `authentication` 或 `configuration_error`：检查 WorkBuddy Connector 中对应的凭证。GPU 命令使用公钥和私钥，
  媒体命令使用单独的模型密钥。
- `invalid_usage`：调用 `compshare_help` 核对参数、位置和枚举后再试。
- 无库存：带准确镜像重新搜索，并有意识地放宽 GPU、Region、Zone、CPU、内存、计费或
  磁盘条件。
- 读取超时：可以在等待后有限重试；写入超时：先读回，绝不直接重试。
- 返回部分失败：逐项报告成功与失败对象，只对明确未执行且用户重新确认的对象继续操作。
