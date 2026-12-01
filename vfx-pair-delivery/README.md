# vfx-pair-delivery

审核「源视频 → 特效视频」训练数据对，并生成交付包的 Agent Skill（Claude / Codex 通用）。

按客户确认的格式输出（v2，2026-12-01）：每个特效类型一个文件夹，内含 `manifest.jsonl`、`qa.csv`（26 列）、`sha256.txt` 和 `pairs/<pair_id>/`（`instruction.txt` + 源视频 + 目标视频）；批次根目录另有内部用的 `report.md` 检查报告（不发客户）。

## 开始使用

```text
请用 $vfx-pair-delivery 审核这 4 条视频并生成交付包。
视频和信息在：<多维表格链接或本地文件夹>
```

或直接运行脚本：

```bash
python3 scripts/package_pairs.py pairs.json --out ./交付包 --config config.json
```

`pairs.json` 字段见 [SKILL.md](SKILL.md)，示例见 `examples/`。依赖：Python 3.9+、ffmpeg/ffprobe、numpy、opencv-python。

## 自动检查要点

- task/subtask 必须在客户五大类清单内（physics / effect / person / outfit / background）
- 分辨率低于 1280×720 或源/目标尺寸差异大 → 拒绝；尺寸差 ≤1% 只提示
- 帧率、帧数、时长有小差异（≤1 秒）→ 提示；正式交付要求完全一致
- 码率低于 20 Mbps（1080p）→ 拒绝
- 含音轨、可变帧率 → 提示
- 非特效区一致性：MAD ≤2/255、SSIM ≥0.98；全画面特效跳过，preserved_ok 填 TRUE
- 指令：英文 ≤60 词，要有「保什么」，不能用含糊词；中文 ≤60 字
- tools 必须写具体模型名和版本号

## 安装

将整个 `vfx-pair-delivery/` 目录放到 `~/.codex/skills/vfx-pair-delivery/`（Codex）或 `~/.claude/skills/vfx-pair-delivery/`（Claude Code）。保留 `scripts/`、`examples/`、`agents/`。
