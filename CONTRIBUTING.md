# 参与映序

欢迎提交错误复现、提示词对比和代码改动。请先阅读 [运行条件](README.md#快速开始) 和 [安全说明](SECURITY.md)。

后端在 `app/`，前端在 `web/`，数据库迁移在 `migrations/`，测试在 `tests/`。运行 `python scripts/package.py` 从 Git 暂存区生成两个平台的下载包。

## 修改代码

1. 从 main 创建分支。一次提交集中解决一个问题。
2. 在独立目录运行测试，使用测试数据和模拟服务。请勿让测试调用真实付费接口。
3. 后端修改请补充回归测试。数据库结构变动要追加迁移，同时验证空库安装和旧库升级。
4. 工作台改动请检查桌面和手机宽度，附上已脱敏的截图。

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pip install playwright
.venv/bin/python -m playwright install chromium
.venv/bin/python tests/browser_check.py
```

## 代码入口

| 目标 | 文件 |
| --- | --- |
| 工作台与 HTTP 接口 | portal.py、workbench.py、studio.js、studio.css |
| 队列和模型路由 | automation.py、generation.py、toolchain.py |
| 提示词与审查 | prompt_rules.py、model_context.py、quality.py、screening.py |
| 合成与媒体 | composition.py、assembly.py、workspace.py |

改进提示词时，请说明目标模型、原始问题、改前改后效果和可能的副作用。尽可能固定种子、模型、采样器与尺寸。对比素材请使用你有权公开的内容。
