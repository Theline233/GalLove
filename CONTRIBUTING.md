# 参与 GalLove 开发

先按 [README](README.md#首次运行) 搭好 Windows 开发环境。日常调试优先使用模拟演示模式和虚构数据，不需要真实微信账号或 API Key。

## 从哪里开始

| 想改什么 | 入口 |
| --- | --- |
| 启动流程、快捷键、窗口定位与粘贴 | [run.py](run.py)、[win32_utils.py](galgame_assistant/win32_utils.py) |
| 悬浮窗、分析任务和回复卡片 | [overlay_window.py](galgame_assistant/ui/overlay_window.py) |
| 截图、框选 | [capture.py](galgame_assistant/capture.py)、[snip_overlay.py](galgame_assistant/ui/snip_overlay.py) |
| 模型接入、提示词和输出格式 | [providers](galgame_assistant/providers/)、[prompts.py](galgame_assistant/prompts.py)、[models.py](galgame_assistant/models.py) |
| 画像、聊天导入与本地记忆 | [storage.py](galgame_assistant/storage.py)、[profile_dialog.py](galgame_assistant/ui/profile_dialog.py) |

## 提交一个改动

1. 在 Issues 里确认分工，写清使用场景和验收条件。一个分支只处理一个问题。
2. 从最新的 `main` 建分支，例如：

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
5. 提交后运行 `git push -u origin HEAD`，向 `main` 发起 Pull Request。描述用户会看到什么变化、如何复现、已跑的测试以及尚未验证的场景。

## 微信相关改动的验收

- 保留手动输入、截图和剪贴板入口，发送始终由用户决定。
- 测试使用临时数据库，模拟剪贴板、窗口和按键。需要实机验证时，用专门的测试对话，注明 Windows 和微信版本。
- 涉及自动读取时，说明用户如何选择会话、暂停读取，以及哪些数据会交给模型。覆盖切换联系人、连续来信、重复消息和过期结果。
