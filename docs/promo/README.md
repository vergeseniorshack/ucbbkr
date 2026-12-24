# 宣传素材

| 文件 | 用途 |
| --- | --- |
| `poster.png` | 竖版海报，2400 × 3600 |
| `social.png` | GitHub 仓库社交预览图，1280 × 640（仓库 Settings → Social preview 上传） |
| `vernier-promo.mp4` | 宣传视频，1920 × 1080，30 fps，57.6 秒，配乐《Calibrated Focus》（Suno 生成），约 9.7 MB（GitHub 网页上传视频上限 10 MB） |

界面截图来自真实运行的 Vernier（数据库副本，2026-12-04），数字没有修改：

- 海报和视频里的「34 次尝试 · 0 次通过」，是因子实验室美股长历史样本当时的记录。
- 「未通过初筛」和「交易成本比盈利还多」，都是平台对那次回测给出的真实结论。

## 重新生成

需要 Node 22 和 Google Chrome；视频编码用 macOS 自带的 AVFoundation，不需要 ffmpeg。

1. 截图：先启动 Vernier，再截图。截图会写到 `shots/`，重点区域的坐标写到 `shots/marks.js`。

   ```bash
   node docs/promo/capture.mjs http://127.0.0.1:8766
   ```

2. 海报和社交预览图：

   ```bash
   node docs/promo/render.mjs poster
   node docs/promo/render.mjs social
   ```

3. 视频：先渲染逐帧，再编码。逐帧约 1,730 张 JPEG，放在临时目录。配乐文件不在仓库里，编码时把路径传进去；最后的 9.6 是从曲子第几秒切入。

   ```bash
   node docs/promo/render.mjs frames /tmp/vernier-frames
   swift docs/promo/encode.swift /tmp/vernier-frames docs/promo/vernier-promo.mp4 30 1250000 "Calibrated Focus.wav" 9.6
   ```

   视频码率 1250000 加上 128 kbps 的音轨，是为了压到 10 MB 以内；不带配乐时省略最后两个参数。要发到其他平台，可以改成 4000000 得到更清晰的版本。

改文案改 `poster.html`、`social.html`、`video.html`。视频的分镜都在 `video.html` 的 `SCENES` 里：每段写明截图、镜头移动和高亮框的位置。

## 配乐（Suno）

现在的配乐《Calibrated Focus》由 Suno 生成，100 BPM，每小节 2.4 秒。视频从曲子第 9.6 秒切入：曲子 14.4 秒的重音落在提问出现时，19.2 秒鼓点进来时产品画面登场，每章正好 3 小节，结尾接曲子 62.8 秒开始的安静段落。换曲子时改 `video.html` 里的 `CUTS` 和编码时的切入秒数。

重新生成时打开 Instrumental（纯音乐），各栏填下面的内容。

Style of Music：

```text
instrumental, minimal cinematic electronic, 100 BPM, D minor, precise mechanical ticking percussion like a clock and a caliper click, muted analog synth arpeggio pulse, warm deep sub bass, sparse felt piano motif, subtle tape texture, dark and calm, focused, restrained confidence, gradual build without a big drop, clean modern mix, tech product trailer
```

Exclude Styles：

```text
vocals, choir, rap, spoken word, EDM drop, dubstep, trap hi-hats, rock guitar, happy pop, ukulele, whistling, epic brass
```

Lyrics（只在界面显示歌词框时填，只写结构标记）：

```text
[Intro: lone ticking, one low synth note]
[Build: arpeggio pulse fades in, piano motif]
[Main Theme: steady groove, sub bass, tight percussion]
[Main Theme: fuller, warm pad underneath, no drop]
[Outro: groove falls away, piano motif resolves, final tick]
[End]
```

配乐的版权归属按 Suno 的条款，不在本仓库的 Apache-2.0 许可范围内。
