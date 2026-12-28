# 参与 GalLove 开发

只想使用 GalLove，请先看 [安装与使用说明](README.md#首次运行)。开发时用 Windows、Python 3.12 和虚构数据即可，不需要真实微信账号或 API Key。

## 在本机运行源码

有仓库权限后，用自己的 GitHub 账号克隆仓库。若实时版尚未合入 `main`，用下面的命令取到带选窗功能的版本：

```powershell
git clone --branch feature/live-chat https://github.com/Theline233/GalLove.git
cd GalLove
```

在项目根目录创建开发环境。前两行只需在首次运行或依赖变更时执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

在 **设置** 里切换到 **模拟演示模式**，关闭自动粘贴，用 [虚构对话](README.md#不连微信先试四张卡片) 验证改动。开发入口 `run.py` 直接加载工作树；`start.bat` 优先加载上次安装的版本。两者在同一个目录下会共用 `data\`，需要隔离时请用单独的工作目录。

测试本机登录前请退出旧版，运行 `install-runtime.bat` 后再从 `start.bat` 启动。Windows 低完整性目录中的解释器只用于离线开发。

## 从哪里开始

| 想改什么 | 入口 |
| --- | --- |
| 安装、启动、快捷键、窗口定位与粘贴 | [install-runtime.bat](install-runtime.bat)、[入口](galgame_assistant/__main__.py)、[win32_utils.py](galgame_assistant/win32_utils.py) |
| 悬浮窗、回复卡片和多屏定位 | [overlay_window.py](galgame_assistant/ui/overlay_window.py)、[placement.py](galgame_assistant/ui/placement.py) |
| 实时绑定、窗口授权和采集 | [live_panel.py](galgame_assistant/ui/live_panel.py)、[windows.py](galgame_assistant/live/windows.py)、[reader.py](galgame_assistant/live/reader.py) |
| 新消息合并、请求取消与实时引擎 | [stream.py](galgame_assistant/live/stream.py)、[session.py](galgame_assistant/live/session.py)、[providers/live.py](galgame_assistant/providers/live.py) |
| 截图、框选 | [capture.py](galgame_assistant/capture.py)、[snip_overlay.py](galgame_assistant/ui/snip_overlay.py) |
| 模型接入、提示词和输出格式 | [providers](galgame_assistant/providers/)、[prompts.py](galgame_assistant/prompts.py)、[models.py](galgame_assistant/models.py) |
| 画像、聊天导入与本地记忆 | [storage.py](galgame_assistant/storage.py)、[profile_dialog.py](galgame_assistant/ui/profile_dialog.py) |

## 提交一个改动

1. 在 Issues 里确认分工，写清使用场景和验收条件。一个分支只处理一个问题。
2. 通常从最新的 `main` 建分支。若要基于尚未合并的实时版继续开发，把下面的 `main` 换成 `feature/live-chat`，从它新建自己的分支。

   ```powershell
   git switch main
   git pull --ff-only
   git switch -c fix/paste-target
   ```

3. 给改动补上针对性测试，在项目根目录运行离线测试：

   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

4. 用 `git add` 指定要提交的文件，检查 `git diff --cached`。不要提交私人数据，也不要把真实聊天内容粘到 Issue 或 PR 里。
5. 提交后运行 `git push -u origin HEAD`。向第 2 步选择的基础分支发起 Pull Request，避免把整套实时功能又提交一次。描述用户会看到什么变化、如何复现、已跑的测试以及尚未验证的场景。

## 微信相关改动的验收

- 保留手动输入、截图和剪贴板入口，发送始终由用户决定。
- 测试使用临时数据库，模拟剪贴板、窗口和按键。需要实机验证时，用专门的测试对话，注明 Windows 和微信版本。
- 涉及自动读取时，说明用户如何选择会话、暂停读取，以及哪些数据会交给模型。覆盖切换联系人、连续来信、重复消息和过期结果。
- [端到端离线测试](tests/test_live_pipeline.py) 使用自建窗口验证读屏、遮挡与最小化，用合成图片验证本地 OCR 到四条建议。需要 Windows 及相应组件；不访问实际微信。
- [Codex 回环测试](tests/test_live_provider_codex_loopback.py)：`.\.venv\Scripts\python.exe -B -m tests.test_live_provider_codex_loopback -v`。用已安装的 `codex.exe`、独立临时配置、虚构认证和本机模拟服务，比较 V1 与实时版在正常和只读运行文件下的行为，也覆盖设置自检入口。此命令不调用在线模型。产品内的「测试实时引擎」则使用实际选择的引擎。
- Windows 原生采集测试默认跳过。仅在允许显示测试窗口的 Windows 桌面运行：`$env:GALLOVE_TEST_CAPTURE='1'` 后执行 `.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_live_capture_windows.py -v`。系统拒绝直接采集时应停止，改由用户在产品内主动选窗授权。
