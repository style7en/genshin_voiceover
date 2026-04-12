# 原神任务配音助手

为《原神》世界任务提供实时配音功能的工具。

## 功能特点

- **实时OCR识别**：基于 PaddleOCR 自动识别游戏字幕文字
- **TTS语音合成**：使用 Edge TTS（微软 Azure 语音服务），免费且效果自然
- **稳定性防抖**：文本连续稳定 N 帧后才播报，彻底解决半句播报问题
- **智能去重过滤**：自动过滤 UI 元素、系统提示和重复文本
- **区域选择**：可自由框选游戏字幕区域
- **多语音选择**：支持多种中文语音（晓晓、云扬等）
- **配置持久化**：自动保存区域设置和窗口位置

## 系统要求

- Windows 10/11
- Python 3.10+
- 网络连接（用于 Edge TTS 语音合成）

## 安装

1. 克隆或下载本项目

2. 安装依赖：
```bash
pip install mss numpy opencv-python Pillow pygame edge-tts paddlepaddle paddleocr
```

或使用 requirements.txt：
```bash
pip install -r requirements.txt
```

## 使用方法

1. 运行程序：
```bash
python genshin_voiceover.py
```

2. 设置字幕区域：
   - 点击「选择区域」按钮，拖动框选游戏字幕位置
   - 或点击「全屏」按钮使用全屏模式

3. 开始配音：
   - 点击「开始配音」，软件会自动识别并朗读字幕
   - 点击「测试语音」可预览 TTS 效果

4. 停止配音：
   - 点击「停止」按钮暂停

## 项目结构

```
genshin-voiceover/
├── genshin_voiceover.py    # 主程序（单文件架构）
├── voiceover_config.json   # 配置文件（自动生成）
├── requirements.txt        # 依赖列表
└── README.md               # 说明文档
```

## 配置说明

配置保存在 `voiceover_config.json`，可调整以下设置：

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `tts_voice` | TTS 语音 | `zh-CN-XiaoxiaoNeural` |
| `tts_rate` | 语速调整 | `0` |
| `tts_volume` | 音量调整 | `0` |
| `capture_fps` | 截图识别频率 | `8` |
| `min_text_len` | 最小文本长度 | `3` |
| `max_text_len` | 最大文本长度 | `150` |
| `similarity_threshold` | 文本去重阈值 | `0.85` |
| `stability_frames` | 稳定性帧数阈值 | `3` |
| `filter_keywords` | 过滤关键词列表 | 见代码 |
| `region` | 识别区域坐标 | `null` |

### 可用语音

- `zh-CN-XiaoxiaoNeural` - 晓晓（女声，推荐）
- `zh-CN-YunxiNeural` - 云希（男声）
- `zh-CN-YunyangNeural` - 云扬（男声）
- `zh-CN-XiaoyiNeural` - 晓伊（女声）

## 技术栈

- **OCR**: PaddleOCR（百度开源，离线识别）
- **TTS**: Edge TTS（微软 Azure 语音服务）
- **GUI**: Tkinter（Python 内置）
- **音频播放**: pygame
- **截图**: mss

## 注意事项

1. 首次启动需要下载 OCR 模型，请保持网络连接
2. 确保游戏字幕区域清晰可见，避免遮挡
3. 建议在窗口模式下运行游戏，方便选择区域
4. TTS 需要网络连接（Edge TTS 在线服务）

## 许可证

MIT License

## 免责声明

本工具仅供学习交流使用，请勿用于商业用途。
《原神》是 miHoYo 的注册商标，本工具与 miHoYo 无关。
