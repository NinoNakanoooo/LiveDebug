# AI 协作与提交署名

以下规则适用于整个 `LiveDebug` 仓库及所有子项目（开发与实机规范见 [HANDOVER.md](HANDOVER.md) 第 2 节）。

## 1. Git 作者与 AI 署名

- 保留人类开发者的 Git 主作者身份和已有署名。不要为了补署名改写已发布的历史。
- 创建提交时，若 AI 实际参与了本次提交的代码、测试或文档编写，在提交说明末尾空一行，按参与者分别添加一行署名。同一参与者只署名一次。仅咨询或审阅无需署名。
- Codex 参与时使用 `Co-authored-by: Codex <noreply@openai.com>`。
- Claude 参与时使用 `Co-authored-by: Claude <noreply@anthropic.com>`。
- Qwen Code 参与时使用 `Co-authored-by: Qwen-Coder <qwen-coder@alibabacloud.com>`，见 [Qwen Code 默认配置](https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/config/config.ts)。仅通过其他工具调用通义千问模型时，不沿用 Qwen Code 的工具署名。
- Gemini、DeepSeek、Kimi、豆包、GLM、Grok、GitHub Copilot 及其他 AI 参与时，若已核实官方共同作者邮箱，使用 `Co-authored-by: 名称 <邮箱>`。不要猜测邮箱或借用同名账号。
- 无法核实邮箱时，使用项目自定义的 `AI-assisted-by` 记录参与情况，例如 `AI-assisted-by: Gemini` 或 `AI-assisted-by: DeepSeek`。此标记仅用于项目记录，不关联 GitHub 共同作者账号。
- 提交作者由 Git 提交记录，PR 创建者由发起请求的 GitHub 账号决定。

## 2. 验证、联动与及时推送闭环

- **先验后提、简体中文提交**：所有提交说明统一使用简体中文写明改动内容。
- **不攒未推送更改**：每次开发或修复在本地测试（`QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests` 及必要真机实测）通过后，核对 `git status` 与 `.gitignore`（严格保护 `project/` 与 `*.livedebug` 等本地调试工程），及时提交并推送至 `origin/main`。
- **推送前自检**：执行 `git log -1 --format=full` 核对主作者与署名；安装/用法/系统适配/贡献者变化同步 [README.md](README.md) 与 [README_zh.md](README_zh.md)，模块/架构/坑位/测试基线变化更新 [HANDOVER.md](HANDOVER.md)。首次有新的 AI 工具参与开发时，同步更新两份根目录 README 的贡献者名单。
