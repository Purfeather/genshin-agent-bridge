# Genshin Agent Bridge

让 LLM Agent 读取《原神》画面并执行键鼠操作的 Windows CLI。首个计划接入的工具是 BetterGI（更好的原神）。

Genshin Agent Bridge 是一个 Windows 本地工具。你的程序发来 `capture`，它就返回游戏窗口的 PNG。把图片交给视觉模型后，可以用同一张图上的像素坐标点击，也可以发送按键或滚轮。操作完成后再截一帧，模型就能看到结果。模型由调用方选择和接入。

例如，模型在一张截图中看到了两个交互选项。调用方可以发送一次 `wheel_current`，让鼠标在原地滚动一格，然后把新截图交给模型，检查选中标记是否移到了另一项。滚轮成功发出和选项成功切换是两个独立的观察结果。

## 构建

需要 Windows 10 2004（19041）或更新版本、64 位 Python 3.11，以及带 Windows SDK 和 C++/WinRT 头文件的 MSVC x64 工具链。Python 只使用标准库。最低系统版本取决于截图时使用的 [Windows 光标捕获接口](https://learn.microsoft.com/en-us/uwp/api/windows.graphics.capture.graphicscapturesession.iscursorcaptureenabled)。

在 **x64 Native Tools Command Prompt** 中进入仓库目录，依次运行以下命令。前两步生成截图和模板识别程序，最后一步记录本机文件的路径与哈希。

```bat
build.cmd
build-vision.cmd
python update_artifacts.py
```

如果编译器找不到 `winrt/Windows.Foundation.h`，请检查 Windows SDK 中的 `Include/<SDK版本>/cppwinrt` 是否已加入当前终端的 `INCLUDE`。重新编译或移动仓库后，对你信任的构建重新运行 `update_artifacts.py`。

## 先取一张图

以下命令在仓库目录的 PowerShell 中执行。第一条启动只读后台，并通过 Windows 的 UAC 提示申请管理员权限。游戏应已打开且窗口可见。

```powershell
.\start-bridge.ps1 -Ttl 1800 -Idle 300

function Invoke-GenshinBridge([hashtable]$request) {
    $reply = $request | ConvertTo-Json -Compress | python -X utf8 .\debug_tool.py --via-bridge
    if ($LASTEXITCODE -ne 0) { throw ($reply -join [Environment]::NewLine) }
    $reply | ConvertFrom-Json
}

$found = Invoke-GenshinBridge @{ op = 'query' }
if ($found.status -ne 'success' -or $found.candidates.Count -ne 1) {
    throw '请先确认唯一的游戏窗口。'
}
$window = $found.candidates[0]
$binding = (Invoke-GenshinBridge @{ op = 'bind'; pid = $window.pid; hwnd = $window.hwnd }).binding
$frame = Invoke-GenshinBridge @{ op = 'capture'; binding = $binding }
if ($frame.status -ne 'success') { throw $frame.status }
$frame.path
```

最后一行给出 PNG 的本机路径。让调用方读取这个文件，并把图像内容传给模型。图像左上角是游戏客户区的 `(0, 0)`，返回的宽高和输入坐标都使用物理像素。黑帧或可疑单色帧会收到单独的状态标记。

## 让模型执行一步

先用 `Invoke-GenshinBridge @{ op = 'shutdown' }` 关闭之前的只读后台，再用下列命令开启输入。重新执行上面从 `query` 到 `capture` 的步骤，取得本次绑定和画面。

```powershell
.\start-bridge.ps1 -AllowInput -Ttl 1800 -Idle 300
```

当模型从当前图片中确认需要滚动时，执行这一条，再截图检查画面。这个操作只发送滚轮事件，保持鼠标位置。

```powershell
Invoke-GenshinBridge @{ op = 'wheel_current'; binding = $binding; enable_input = $true; delta = -120 }
$after = Invoke-GenshinBridge @{ op = 'capture'; binding = $binding }
if ($after.status -eq 'success') { $after.path }
```

输入要求游戏在前台，每次请求需带 `enable_input:true`。工具会核对窗口身份，并在点击前检查位置和遮挡。如果窗口被重建、失焦或指针被移开，请重新观察。使用结束后运行 `Invoke-GenshinBridge @{ op = 'shutdown' }`。上例后台最长运行 30 分钟，空闲 5 分钟自动退出。

## 进一步使用

- 点击、短按键、两种滚轮、超时、取消和错误处理都有可复制的 JSON 示例。[调用手册](CALLING.md)
- 附带一个可选的简中唐娜对话回归模块。它只识别固定的人物和选项，遇到未知画面会停止。[对话模块的使用范围](CALLING.md#可选简中唐娜普通对话回归)
- 开发者可以运行清单、滚轮和启动器的无桌面测试。涉及测试窗口和实际输入的回归另有说明。[开发与验证](DEVELOPMENT.md)
- 截图和输入实现参考 BetterGI。仓库保留了上游出处、模板来源和许可文本。[来源与许可](THIRD_PARTY_NOTICES.md)
