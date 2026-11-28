# JSON 调用说明

LLM 或控制程序通过本机命令调用：

```powershell
'{"op":"ping"}' | python .\debug_tool.py --via-bridge
python .\debug_tool.py --via-bridge request.json
```

每次输入一个 JSON 对象，输出一个 JSON 对象。正常返回包含 `protocol:1`；错误返回 `status:"error"`、`error`，命令退出码为 1。输入上限为 16384 字节，未定义的操作和字段都会被拒绝。

## 先查窗口，再绑定

```json
{"op":"query","process_name":"YuanShen.exe"}
```

`query` 也接受 `pid` 或 `hwnd` 过滤，进程名不区分大小写。无过滤条件时只寻找已知游戏进程。后台允许 `YuanShen.exe` 与 `GenshinImpact.exe`；内部自测可额外指定自己的测试进程。

检查 `status` 和 `candidates`，只在目标唯一时继续。下例数字为占位示例，要替换成这次查询的实际结果：

```json
{"op":"bind","pid":12345,"hwnd":"0x123456"}
```

保存返回的 `binding`：它是32位小写十六进制字符串，不是PID。绑定还记录进程创建时间、路径、窗口线程/类和随机窗口属性。窗口重建或身份变化后必须重新查询和绑定。

```json
{"op":"inspect","binding":"替换为本次返回的binding"}
{"op":"unbind","binding":"替换为本次返回的binding"}
```

## 截图

```json
{"op":"capture","binding":"替换为本次返回的binding","timeout_ms":3000}
```

- `timeout_ms` 为1～10000的整数，默认3000。
- 返回 `path`、`sha256`、`width`、`height`、采集时间戳及窗口身份，图片保存在 `screenshots/`。
- 每次新建WGC会话，只接收会话开始后的帧。区域是客户区物理像素，不增强、不缩放。
- `black_frame`、`suspicious_frame` 不等于可用成功画面，不能据此继续盲按。
- 截图不需要 `enable_input`，也不会激活窗口。

## 单步输入

后台必须以 `-AllowInput` 启动，每条输入请求还需要 `"enable_input":true`。通常要求游戏在前台、可见、未最小化、身份有效；工具不会自动抢焦点。

| 操作 | 参数 | 说明 |
| --- | --- | --- |
| `activate` | `timeout_ms`：1～2000，默认1000 | 唯一显式激活操作，Windows仍可能拒绝切换 |
| `move` | `x`,`y` | 移动到客户区物理像素 |
| `click` | `x`,`y`,`button`,`duration_ms` | button为left/right/middle，默认left；时长30～2000，默认80毫秒 |
| `key` | `key`,`duration_ms` | 单键短按，时长同上，不跨请求保持按下 |
| `wheel` | `x`,`y`,`delta` | 先移动到指定点，严格确认指针后滚动 |
| `wheel_current` | `delta` | 使用当前位置，完全不先移动指针，不接受x/y |

以上操作都需要 `binding`。`x/y` 必须为整数，范围为 `0 <= x < client_width`、`0 <= y < client_height`。

下例各是一条独立请求；先看当前图片，选择需要的一条，不要一起运行：

```json
{"op":"activate","binding":"替换为本次返回的binding","enable_input":true,"timeout_ms":1000}
{"op":"move","binding":"替换为本次返回的binding","enable_input":true,"x":400,"y":300}
{"op":"click","binding":"替换为本次返回的binding","enable_input":true,"x":400,"y":300,"button":"left","duration_ms":80}
{"op":"key","binding":"替换为本次返回的binding","enable_input":true,"key":"F","duration_ms":80}
{"op":"wheel","binding":"替换为本次返回的binding","enable_input":true,"x":400,"y":300,"delta":-120}
{"op":"wheel_current","binding":"替换为本次返回的binding","enable_input":true,"delta":-120}
```

按键支持 A～Z、0～9、F1～F12、ENTER、ESC、SPACE、TAB、BACKSPACE、方向键、SHIFT、CTRL、ALT、HOME、END、PAGEUP、PAGEDOWN、DELETE、INSERT。单条请求不支持组合键或文字输入；字母行为可能受输入法影响。

滚轮 `delta` 为-1200～1200的整数，120通常是一格，负数向下，最终处理方式由游戏决定。

`wheel_current` 两次采样真实指针位置，并复核前台、身份、几何/DPI、屏幕和客户区边界及遮挡。两次位置差一像素也拒绝。成功时只发送一个滚轮输入，`dx=dy=0`，无移动标志；返回 `screen_point`、`client_point` 和 `delta`。

成功后仍应重新 `capture`。输入成功不等于选项已经选中或对话已经打开。

## 取消、释放与关闭

```json
{"op":"stop"}
{"op":"release"}
{"op":"shutdown"}
```

`stop/release` 取消当前操作，并等待本工具的释放守卫完成；`shutdown` 还会关闭本目录的后台。不需要 `binding` 或 `enable_input`，不会任意释放其他程序或用户按住的键。若返回 `release_unconfirmed`，先处理该状态，不继续输入。

同目录一次只执行一个普通动作，取消接口可中断动作。不同目录使用独立的互斥锁、取消事件和认证状态。

## 错误处理

| 错误或状态 | 含义与下一步 |
| --- | --- |
| `ambiguous` / `ambiguous_target` | 目标不唯一，用明确PID/HWND重新查询 |
| `input_disabled` | 会话或本条请求未开启输入，按需要核对模式 |
| `identity_changed` / `window_recreated_or_binding_lost` | 绑定失效，重新query/bind |
| `focus_mismatch` / `window_unavailable` | 不是可输入窗口，先观察当前状态 |
| `point_occluded` / `point_outside_client` / `point_offscreen` | 点被覆盖或越界，重新看图和核对几何 |
| `pointer_changed_before_input` | 实际指针偏移；回执含期望/实际位置，不自动拉回再试 |
| `geometry_changed*` | 窗口位置、尺寸或DPI改变，重新观察 |
| `busy` | 已有动作执行，不并行发送下一条输入 |
| `FileNotFoundError`（缺少bridge配置） | 后台未启动或已到期，用启动器核验并启动 |
| 启动器 `unknown` / `incompatible` | 身份/健康无法确认或模式不符，不应删除不明进程或强行重启 |

## 可选：简中唐娜普通对话回归

只针对已打开的简中唐娜普通对话，不用于通用NPC、任务选择或剧情内部状态检测。先截图确认人物和界面：

```json
{"op":"dialogue_round","binding":"替换为本次返回的binding","round_id":"替换为新的32位小写十六进制UUID","profile":"donna_zhCN","enable_input":true,"activate_once":false,"max_ms":45000,"max_actions":20}
```

模块用固定模板识别说话者与“打扰了。”，两帧确认退出目标，通过同一受保护接口动作。只有观察到对话、随后连续三帧确认世界才成功。

`max_ms` 为3000～90000，默认45000；`max_actions` 为1～40，默认20。每次使用新的 `round_id`。外部超时至少为 `max_ms/1000+15` 秒；超时后先查询原回合，不重复输入：

```json
{"op":"dialogue_status","round_id":"该次回合的round_id"}
```

未知选项、错误人物、风险/模态界面、失焦、过期帧、超时或取消均停止。历史夜景帧的退出文字得分0.938881低于0.94门槛，返回 `unknown_options`；这项假阴性尚未修复。此时应停止，不自动降低阈值或猜选项。

回合日志在本机 `runs/`，认证状态在 `bridge-state/`，不随仓库发布。对话调用方失联时后台会取消该回合，避免继续发送输入。
