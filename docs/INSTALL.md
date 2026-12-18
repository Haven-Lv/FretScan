# 全局安装或更新 fretscan-gp

## 给 Agent 的安装说明

1. 确认 Python 3.11+、venv 和 pip 可用。以当前用户安装到 `~/.agents/skills/fretscan-gp/`，不要写入工作项目或单个 Agent 的私有目录。
2. 优先下载 [Haven-Lv/FretScan 最新正式版](https://github.com/Haven-Lv/FretScan/releases/latest) 附件 `fretscan-gp-v*.zip` 到新建的临时目录。私有仓库使用已授权的 GitHub CLI 或用户提供的 ZIP。没有权限时请用户登录或提供安装包，无需索取令牌。
3. 验证 Release 提供的 SHA-256（若有），检查解压路径仅位于临时目录的 fretscan-gp 下。确认 SKILL.md、scripts/score.py、requirements.txt 和 fretscan/__main__.py 齐全。更新时保留原有自定义文件，发现源码本地修改先提示用户。
4. 将包内 fretscan-gp 目录安装或合并到目标位置，避免重复嵌套。在目标目录运行 `python scripts/score.py setup`。确认 OCR 和导出器自检通过，报告版本、安装路径和共享环境路径。
5. 旧版迁移时，自检成功后可清理仅由旧版生成的 `fretscan-gp/.venv`。保留开发项目、用户配置、原图和导出结果。必要时让 Agent 重新加载技能或开启新会话。

```bash
gh release download --repo Haven-Lv/FretScan --pattern "fretscan-gp-v*.zip" --dir <临时目录>
```

## 其他安装方式

- npx 从仓库默认分支读取完整 Skill，要求 Git 能克隆该私有仓库。发布前后短时间内，默认分支和最新正式版可能不同。需要固定版本时请使用对应 Release 的 ZIP。
- 手动解压后，首次转换也会自动初始化。无需安装项目源码或手动激活虚拟环境。
- 支持通用目录的 Agent 直接使用全局安装。其他 Agent 可通过其技能设置或目录链接接入。即使单独复制 Skill，只要使用同一用户主目录和兼容的操作系统环境，仍可共用依赖。容器、WSL 和不同系统用户可能各有独立环境。

## 共享环境

脚本在 `~/.fretscan/venv/` 安装依赖，记录 Python 版本和依赖摘要到 `~/.fretscan/runtime.json`。同一时间只允许一个进程初始化。切换 Agent 或更新代码无需重装依赖。依赖清单变更时自动安装，核心模块损坏时尝试重建托管环境。安装中断可重新运行 setup。不要将其他项目放在该目录。

本地引擎处理识谱和导出。Agent 如何处理原图取决于所用平台及其隐私设置。
