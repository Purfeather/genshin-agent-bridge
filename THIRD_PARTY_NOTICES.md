# 来源与许可

## BetterGI

- 上游：[babalae/better-genshin-impact](https://github.com/babalae/better-genshin-impact)。
- 最初参考的本地源码快照版本为 `0.66.2-alpha.2`。快照没有Git元数据，所以不声明上游提交号；实际参考源码和模板以 `PROVENANCE.json` 的相对路径及SHA-256记录为准。
- 截图部分移植了 `Fischless.GameCapture` 的新建WGC会话、D3D11读取和客户区裁剪思路。输入采用 `Fischless.WindowsInput` 的SendInput语义；固定选项识别参考BetterGI的模板/ROI和状态判断。
- 这是独立的精简衍生工具，不代表BetterGI官方发布。代码保留GPL-3.0-or-later标识，完整GPL文本见 [LICENSE](LICENSE)。

## WindowsInput

输入参考组件保留Michael Noonan的MIT版权说明，见 [LICENSE.WindowsInput.txt](LICENSE.WindowsInput.txt)。保留此说明不改变衍生工具整体代码的GPL许可。

## 识别模板与系统组件

`assets/` 包含BetterGI识别小模板及从本地确认画面裁出的唐娜字形，`test-assets/` 是相应的测试字形。完整游戏截图和账号信息不包含在仓库中。游戏名称及界面素材的权利归原权利人；本仓库不对其额外授予权利。

Windows SDK、MSVC和Python由各自提供方发布，仓库不重新分发这些工具。截图与输入通过Windows标准API实现。
