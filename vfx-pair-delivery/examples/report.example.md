# 交付包检查报告（内部，勿发客户）

## P2-fire-sample / P2-fire-000003 — reject

- 源：2050×1080 30.0fps 226帧 7.533s h264 11.99Mbps 音轨1
- 目标：2052×1080 30.0fps 202帧 6.733s h264 11.8Mbps 音轨1
- 检查：format=warn fps_and_timing=warn bitrate=fail content=pass aligned=False preserved=True（MAD 1.18，SSIM 0.9941，ROI [0.339, 0.0, 0.676, 1.0]）
- ❌ source 码率 11.99Mbps 低于 20.0Mbps
- ❌ target 码率 11.8Mbps 低于 20.0Mbps
- ⚠️ source 含音轨（建议去除）
- ⚠️ target 含音轨（建议去除）
- ⚠️ 源/目标分辨率不一致（2050×1080 vs 2052×1080），建议导出时对齐
- ⚠️ 帧率/帧数/时长不一致（30.0fps/226帧/7.533s vs 30.0fps/202帧/6.733s）
- ⚠️ tools 缺少具体模型名或版本号
- qa notes（英文，写入交付文件）：Source bitrate 11.99 Mbps below 20 Mbps. Target bitrate 11.8 Mbps below 20 Mbps. Source has an audio track. Target has an audio track. Source 2050x1080 vs target 2052x1080. Source 30fps/226 frames/7.533 s vs target 30fps/202 frames/6.733 s. Tool model/version incomplete.

## P1-snow-sample / P1-snow-000001 — reject

- 源：1920×1080 30.0fps 150帧 5.0s h264 11.99Mbps 音轨1
- 目标：1920×1080 30.0fps 150帧 5.0s h264 11.93Mbps 音轨1
- 检查：format=warn fps_and_timing=pass bitrate=fail content=pass aligned=True preserved=True（MAD None，SSIM None，ROI [0.0, 0.0, 1.0, 1.0]）
- ❌ source 码率 11.99Mbps 低于 20.0Mbps
- ❌ target 码率 11.93Mbps 低于 20.0Mbps
- ⚠️ source 含音轨（建议去除）
- ⚠️ target 含音轨（建议去除）
- ⚠️ 全画面特效，非特效区一致性不适用，preserved_ok 按客户规则填 TRUE（以人工目检为准）
- qa notes（英文，写入交付文件）：Source bitrate 11.99 Mbps below 20 Mbps. Target bitrate 11.93 Mbps below 20 Mbps. Source has an audio track. Target has an audio track. Full-frame effect.
