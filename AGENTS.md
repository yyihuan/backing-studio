# 伴奏工坊

先读 [README](README.md) 的使用边界，按 [修改入口表](docs/architecture.md) 找改动位置。设计取舍和下次复盘问题放在 [维护记录](docs/maintenance.md)。

- 从根目录运行 `uv run --locked --inexact python scripts/check.py`。改到音频或界面时，按 [验证记录](docs/verification.md) 运行真实引擎或浏览器检查。合成样本足够复测时不要动用户文件。
- 组装入口是 `studio/catalog.py`，核心契约在 `studio/core/protocol.py`。`contracts/` 为生成文件。改契约前先考虑已有请求与响应，再运行 `python -m scripts.contracts` 并检查差异。
- 新增问题优先留下能复现它的测试。不要依赖上次会话里的目录、浏览器配置或机器特有路径。不要用旧的临时产物替代本次验证。
- 真实平台和登录会话须在授权范围内使用。测试禁止打印 Cookie、记录原始下载日志或把个人音频放进源码包。
- 图的源文件在 `docs/diagrams/*.mmd`，由 `document-diagrams` 渲染并检查同名 SVG。源码包由 `python scripts/bundle.py` 生成。
