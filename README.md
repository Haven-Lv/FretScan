# TabForge 谱译

把吉他谱图片或 PDF 转成可编辑的 Guitar Pro 文件。TabForge 在本地识谱，支持看图的 Agent 对照原图校对节奏、指法和歌词。

## 一键安装

任选一种方式。需要 Python 3.11+（含 venv 和 pip），首次运行联网安装依赖。私有仓库需要 GitHub 读取权限。

**告诉 Agent**

> 请按 https://github.com/Haven-Lv/TabForge/blob/main/docs/INSTALL.md 全局安装或更新 tabforge-gp，并完成自检。

**使用终端**（需要 Node.js、Git 和仓库访问权限）

```bash
npx skills add Haven-Lv/TabForge --skill tabforge-gp -g -y
```

**手动安装**　从[最新版本](https://github.com/Haven-Lv/TabForge/releases/latest)下载 `tabforge-gp-v*.zip`，解压到 `~/.agents/skills/`。

同一用户的多个 Agent 共享 `~/.tabforge/venv/`。更新 Skill 时可保留环境。[安装与兼容说明](docs/INSTALL.md)

## 使用

发送按页排序的图片或 PDF，告诉 Agent：

> 用 tabforge-gp 对照原图精修这份吉他谱，导出 GP 文件。

默认成品在第一张原图旁的 `TabForge导出/曲名.gp`。同名自动编号。也可要求导出 GP5 或 MusicXML。

[命令行与开发](docs/CLI.md) · [精修与 JSON 格式](skills/tabforge-gp/docs/AI_REFINE.md) · MIT License
