#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
原神任务配音助手 - 稳定整合版 (v2.1)
特性: 配置持久化 | 安全队列 | 完整日志 | 智能去重 | 线程安全 | 单文件架构
作者: AI Assistant
运行: python genshin_voiceover.py
"""
import os
import sys
import json
import time
import asyncio
import threading
import tempfile
import difflib
import re
import queue
import ctypes
import logging
from tkinter import Tk, Toplevel, Canvas, Label, Frame, Button, Text, messagebox

# ================= 依赖检查 =================
# Windows: 注册 pip 安装的 NVIDIA CUDA/cuDNN 库到 DLL 搜索路径（必须在 import paddle 前）
if sys.platform == 'win32':
    try:
        import site
        for site_dir in site.getsitepackages():
            nvidia_root = os.path.join(site_dir, 'nvidia')
            if os.path.isdir(nvidia_root):
                for sub in os.listdir(nvidia_root):
                    bin_dir = os.path.join(nvidia_root, sub, 'bin')
                    if os.path.isdir(bin_dir):
                        os.add_dll_directory(bin_dir)
    except Exception:
        pass

try:
    import mss
    import numpy as np
    import cv2
    import pygame
    import edge_tts
    from paddleocr import PaddleOCR
    DEPS_OK = True
except ImportError as e:
    DEPS_OK = False
    MISSING_DEP = str(e)

# Windows DPI 感知 (必须在 Tkinter 初始化前调用)
if sys.platform == 'win32':
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

# ================= 日志与配置 =================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger("GenshinVO")

CONFIG_FILE = "voiceover_config.json"
DEFAULT_CONFIG = {
    "tts_voice": "zh-CN-XiaoxiaoNeural",
    "tts_rate": 0,
    "tts_volume": 0,
    "capture_fps": 8,
    "min_text_len": 3,
    "max_text_len": 150,
    "similarity_threshold": 0.85,
    "stability_frames": 3,  # ✅ 新增：连续稳定帧数阈值（默认3帧约0.37秒）
    "filter_keywords": [
        "任务完成", "任务更新", "获得道具", "获得物品", "经验值", "原石", "摩拉",
        "冒险阅历", "好感经验", "精炼", "突破", "升级", "已解锁", "传送锚点",
        "七天神像", "地图", "派蒙", "菜单", "背包", "角色", "祈愿", "商店",
        "纪行", "活动", "设置", "退出", "返回", "确认", "取消"
    ],
    "window_pos": [100, 100],
    "region": None
}

class ConfigManager:
    """配置管理器：自动加载/保存 JSON 配置"""
    def __init__(self, filepath=CONFIG_FILE):
        self.filepath = filepath
        self.data = DEFAULT_CONFIG.copy()
        self._load()

    def _load(self):
        if os.path.exists(self.filepath):
            try:
                with open(self.filepath, 'r', encoding='utf-8') as f:
                    saved = json.load(f)
                self.data.update(saved)
            except Exception as e:
                logger.warning(f"配置文件加载失败，使用默认值: {e}")

    def save(self):
        try:
            with open(self.filepath, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"保存配置失败: {e}")

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

# ================= 核心处理模块 =================
class TextProcessor:
    """文本清洗、过滤与去重"""
    _ws_re = re.compile(r'\s+')
    # ✅ 修复正则警告：字符类末尾的 - 无需转义
    _inv_re = re.compile(r'[^\u4e00-\u9fffA-Za-z0-9\s，。！？、：""''（）【】《》-]')
    _rep_punct_re = re.compile(r'([，。！？、：])\1+')

    def __init__(self, config):
        self.min_len = config.get("min_text_len", 3)
        self.max_len = config.get("max_text_len", 150)
        self.threshold = config.get("similarity_threshold", 0.85)
        self.keywords = set(config.get("filter_keywords", []))
        self.last_text = ""

    def clean(self, text: str) -> str:
        if not text: return ""
        t = self._ws_re.sub(' ', text.strip())
        t = self._inv_re.sub('', t)
        t = self._rep_punct_re.sub(r'\1', t)
        return t.strip()

    def process(self, text: str) -> str | None:
        t = self.clean(text)
        if not t or len(t) < self.min_len or len(t) > self.max_len:
            return None
        if any(kw in t for kw in self.keywords):
            return None
        if self.last_text and t == self.last_text:
            return None
        if len(t) > 3 and len(self.last_text) > 3:
            if difflib.SequenceMatcher(None, t, self.last_text).ratio() >= self.threshold:
                return None
        self.last_text = t
        return t

    def reset(self):
        self.last_text = ""

class ScreenshotCapture:
    """高效屏幕区域截图 (基于 mss) - 修复多线程线程局部变量问题"""
    def __init__(self):
        self._sct_local = threading.local()
        self._region = None
        self._cached_monitors = None

    def _get_sct(self):
        if not hasattr(self._sct_local, 'sct'):
            self._sct_local.sct = mss.MSS()
            self._cached_monitors = self._sct_local.sct.monitors
        return self._sct_local.sct

    def set_region(self, left: int, top: int, width: int, height: int):
        self._region = {"left": int(left), "top": int(top), "width": int(width), "height": int(height)}

    def capture(self) -> np.ndarray | None:
        try:
            sct = self._get_sct()
            monitors = self._cached_monitors if self._cached_monitors else sct.monitors
            if not monitors:
                return None
            target = self._region if self._region else (monitors[1] if len(monitors) > 1 else monitors[0])
            img = sct.grab(target)
            return np.array(img)[:, :, :3]
        except Exception as e:
            logger.error(f"截图失败: {e}")
            return None

class OCREngine:
    """PaddleOCR 封装：延迟初始化 + 线程安全"""
    def __init__(self, config):
        self.lang = config.get("ocr_lang", "ch")
        self._ocr = None
        self._ready = False
        self._lock = threading.Lock()

    def initialize(self) -> bool:
        with self._lock:
            if self._ready: return True
            try:
                logger.info("📦 正在初始化 PaddleOCR 模型...")
                self._ocr = PaddleOCR(use_textline_orientation=True, lang=self.lang)
                self._ready = True
                logger.info("✅ OCR 初始化完成")
                return True
            except Exception as e:
                logger.error(f"❌ OCR 初始化失败: {e}")
                return False

    def recognize(self, image: np.ndarray) -> str:
        if not self._ready:
            if not self.initialize(): return ""
        try:
            res = self._ocr.predict(image)
            if not res: return ""
            texts = []
            for page in res:
                rec_texts = page.get("rec_texts", [])
                rec_scores = page.get("rec_scores", [])
                for t, s in zip(rec_texts, rec_scores):
                    if s > 0.75:
                        texts.append(t)
            return " ".join(texts)
        except Exception as e:
            logger.error(f"OCR 识别异常: {e}")
            return ""

class TTSEngine:
    """Edge TTS 封装：异步合成 + 内存返回（无临时文件泄漏）"""
    def __init__(self, config):
        self.voice = config.get("tts_voice", "zh-CN-XiaoxiaoNeural")
        self.rate = config.get("tts_rate", 0)
        self.volume = config.get("tts_volume", 0)

    def synthesize(self, text: str) -> bytes | None:
        """合成语音，返回音频数据（bytes），不产生临时文件残留"""
        if not text: return None
        tmp_path = None
        try:
            rate_str = f"{self.rate:+d}%"
            vol_str = f"{self.volume:+d}%"
            comm = edge_tts.Communicate(text, self.voice, rate=rate_str, volume=vol_str)
            tmp_fd, tmp_path = tempfile.mkstemp(suffix='.mp3', prefix='gvo_tts_')
            os.close(tmp_fd)

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(comm.save(tmp_path))
                with open(tmp_path, 'rb') as f:
                    data = f.read()
                return data
            finally:
                loop.close()
        except Exception as e:
            logger.error(f"TTS 合成失败: {e}")
            return None
        finally:
            # 确保临时文件被删除
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

class AudioPlayer:
    """Pygame 音频播放器：独立临时目录 + 自动清理"""
    def __init__(self):
        try:
            pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=1024)
            self._ready = True
        except Exception as e:
            logger.error(f"音频初始化失败: {e}")
            self._ready = False
        self._temp_dir = tempfile.mkdtemp(prefix="gvo_audio_")
        self._current_file = None  # 当前播放的临时文件路径
        threading.Thread(target=self._cleanup_loop, daemon=True).start()

    def play(self, audio_data: bytes):
        """播放音频数据（自动创建临时文件并在播放结束后清理）"""
        if not self._ready or not audio_data: return
        try:
            # 停止当前播放并清理上一个临时文件
            pygame.mixer.music.stop()
            pygame.mixer.music.unload()
            self._cleanup_current()

            # 在专用临时目录创建新文件
            tmp_fd, tmp_path = tempfile.mkstemp(suffix='.mp3', dir=self._temp_dir)
            with os.fdopen(tmp_fd, 'wb') as f:
                f.write(audio_data)

            self._current_file = tmp_path
            pygame.mixer.music.load(tmp_path)
            pygame.mixer.music.play()
        except Exception as e:
            logger.error(f"播放失败: {e}")

    def stop(self):
        if self._ready:
            pygame.mixer.music.stop()
            pygame.mixer.music.unload()
            self._cleanup_current()

    def _cleanup_current(self):
        """清理当前播放的临时文件"""
        if self._current_file and os.path.exists(self._current_file):
            try:
                os.unlink(self._current_file)
            except Exception:
                pass
            self._current_file = None

    def _cleanup_loop(self):
        """定期清理临时目录中的过期文件"""
        while True:
            time.sleep(30)
            try:
                if os.path.exists(self._temp_dir):
                    for f in os.listdir(self._temp_dir):
                        path = os.path.join(self._temp_dir, f)
                        # 跳过当前正在播放的文件
                        if path == self._current_file:
                            continue
                        if time.time() - os.path.getmtime(path) > 30:
                            os.unlink(path)
            except Exception:
                pass

class VoiceOverController:
    """核心调度器：多线程流水线 + 文本稳定性防抖"""
    def __init__(self, config):
        self.config = config
        self.ocr = OCREngine(config)
        self.tts = TTSEngine(config)
        self.audio = AudioPlayer()
        self.screenshot = ScreenshotCapture()
        self.text_proc = TextProcessor(config)
        self.running = False
        self._stop_event = threading.Event()
        self._worker_thread = None
        self._tts_thread = None
        self._tts_queue = queue.Queue(maxsize=15)
        self.stats = {"frames": 0, "recognized": 0, "spoken": 0}
        self.on_text_recognized = None
        self.on_text_processed = None
        
        # ✅ 稳定性防抖状态变量
        self._pending_text = None
        self._pending_count = 0
        self.stability_frames = config.get("stability_frames", 3)

    def set_region(self, left, top, width, height):
        self.screenshot.set_region(left, top, width, height)

    def get_region(self) -> tuple | None:
        r = self.screenshot._region
        return (r["left"], r["top"], r["width"], r["height"]) if r else None

    def initialize(self) -> bool:
        return self.ocr.initialize()

    def start(self) -> bool:
        if self.running: return False
        if not self.ocr._ready:
            if not self.initialize(): return False
        self.running = True
        self._stop_event.clear()
        self.text_proc.reset()
        self.stats = {"frames": 0, "recognized": 0, "spoken": 0}
        while not self._tts_queue.empty():
            try: self._tts_queue.get_nowait()
            except queue.Empty: break
        self._worker_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._tts_thread = threading.Thread(target=self._tts_loop, daemon=True)
        self._worker_thread.start()
        self._tts_thread.start()
        return True

    def stop(self):
        self.running = False
        self._stop_event.set()
        self._tts_queue.queue.clear()
        self.audio.stop()
        if self._worker_thread: self._worker_thread.join(timeout=2)
        if self._tts_thread: self._tts_thread.join(timeout=2)

    def _capture_loop(self):
        interval = 1.0 / self.config.get("capture_fps", 8)
        last_time = time.time()
        while not self._stop_event.is_set():
            now = time.time()
            wait = interval - (now - last_time)
            if wait > 0:
                time.sleep(wait)
            last_time = time.time()
            try:
                img = self.screenshot.capture()
                if img is None: continue
                self.stats["frames"] += 1
                raw = self.ocr.recognize(img)
                if raw:
                    self.stats["recognized"] += 1
                    if self.on_text_recognized: self.on_text_recognized(raw)
                    
                    # ✅ 核心优化：文本稳定性防抖逻辑
                    cleaned = self.text_proc.clean(raw)
                    if cleaned and len(cleaned) >= self.text_proc.min_len:
                        if cleaned == self._pending_text:
                            self._pending_count += 1
                        else:
                            self._pending_text = cleaned
                            self._pending_count = 1

                        # 连续稳定 N 帧后才送入 TTS 队列，彻底解决半句播报问题
                        if self._pending_count >= self.stability_frames:
                            proc = self.text_proc.process(cleaned)
                            if proc:
                                self.stats["spoken"] += 1
                                if self.on_text_processed: self.on_text_processed(proc)
                                try:
                                    self._tts_queue.put_nowait(proc)
                                except queue.Full:
                                    pass
                            # 无论是否通过关键词过滤，稳定输出后均重置，避免阻塞下一句
                            self._pending_text = None
                            self._pending_count = 0
            except Exception as e:
                logger.error(f"捕获循环异常: {e}")

    def _tts_loop(self):
        while not self._stop_event.is_set():
            try:
                text = self._tts_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                audio_data = self.tts.synthesize(text)
                if audio_data:
                    self.audio.play(audio_data)
            except Exception as e:
                logger.error(f"TTS 处理失败: {e}")
            finally:
                self._tts_queue.task_done()

    def test_voice(self) -> bool:
        self.audio.stop()
        audio_data = self.tts.synthesize("旅行者，前面的区域，以后再来探索吧！")
        if audio_data:
            self.audio.play(audio_data)
            return True
        return False

# ================= GUI 模块 =================
class RegionSelector:
    """区域选择器 - 优化半透明与交互体验"""
    def __init__(self, parent, callback):
        self.callback = callback
        self.start_x = self.start_y = self.end_x = self.end_y = 0
        self.has_selection = False

        self.win = Toplevel(parent)
        self.win.attributes("-fullscreen", True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.25)
        self.win.configure(bg="#000000")
        self.win.focus_force()

        self.canvas = Canvas(self.win, cursor="cross", bg="#000000", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.win.bind("<Escape>", lambda e: self._cancel())

        hint_bg = Frame(self.win, bg="#222222", bd=0)
        hint_bg.place(relx=0.5, rely=0.06, anchor="center")
        Label(hint_bg, text="🖱️ 拖动框选字幕区域 | ESC 取消",
              font=("Microsoft YaHei", 13, "bold"), fg="white", bg="#222222").pack(padx=12, pady=6)
        self.rect = None

    def _on_press(self, event):
        self.start_x = self.end_x = event.x
        self.start_y = self.end_y = event.y
        self.has_selection = True
        if self.rect:
            self.canvas.delete(self.rect)
        self.rect = self.canvas.create_rectangle(
            self.start_x, self.start_y, self.end_x, self.end_y,
            outline="#00FF00", width=4
        )

    def _on_drag(self, event):
        if self.has_selection:
            self.end_x, self.end_y = event.x, event.y
            self.canvas.coords(self.rect, self.start_x, self.start_y, self.end_x, self.end_y)

    def _on_release(self, event):
        self.end_x, self.end_y = event.x, event.y
        if abs(self.start_x - self.end_x) > 10 and abs(self.start_y - self.end_y) > 10:
            x1, y1 = min(self.start_x, self.end_x), min(self.start_y, self.end_y)
            x2, y2 = max(self.start_x, self.end_x), max(self.start_y, self.end_y)
            self.win.destroy()
            self.callback((x1, y1, x2 - x1, y2 - y1))
        else:
            self._cancel()

class MainWindow:
    """主界面"""
    def __init__(self, config):
        self.config = config
        self.root = Tk()
        pos = config.get("window_pos", [100, 100])
        self.root.title("原神任务配音助手 v2.1")
        self.root.geometry(f"800x640+{pos[0]}+{pos[1]}")
        self.root.minsize(450, 500)
        self.root.configure(bg="#f5f7fa")
        self.C = {"bg": "#f5f7fa", "primary": "#4A90D9", "success": "#4CAF50", "danger": "#E53935", "info": "#2196F3"}
        self.F = ("Microsoft YaHei", 10)
        self.controller = VoiceOverController(config)
        self.controller.on_text_recognized = self._on_raw
        self.controller.on_text_processed = self._on_proc
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        region = config.get("region")
        if region:
            self.controller.set_region(*region)
            self.region_lbl.config(text=f"✅ 已加载: {region}")

    def _build_ui(self):
        hdr = Frame(self.root, bg=self.C["primary"], height=80)
        hdr.pack(fill="x"); hdr.pack_propagate(False)
        Label(hdr, text="🎮 原神任务配音助手", font=("Microsoft YaHei", 12, "bold"), fg="white", bg=self.C["primary"]).pack(side="left", padx=15, pady=10)
        main = Frame(self.root, bg=self.C["bg"])
        main.pack(fill="both", expand=True, padx=15, pady=10)
        reg_f = Frame(main, bg=self.C["bg"])
        reg_f.pack(fill="x", pady=5)
        self.region_lbl = Label(reg_f, text="⚠️ 未设置区域", font=self.F, bg=self.C["bg"], fg="#666")
        self.region_lbl.pack(side="left")
        Frame(reg_f).pack(side="left", fill="x", expand=True)
        Button(reg_f, text="📏 选择区域", font=self.F, bg=self.C["primary"], fg="white", relief="flat", padx=10, command=self._select_region).pack(side="right", padx=2)
        Button(reg_f, text="🖥️ 全屏", font=self.F, bg="#666", fg="white", relief="flat", padx=10, command=self._fullscreen).pack(side="right", padx=2)
        ctrl_f = Frame(main, bg=self.C["bg"])
        ctrl_f.pack(fill="x", pady=10)
        self.btn_start = Button(ctrl_f, text="▶ 开始配音", font=self.F, bg=self.C["success"], fg="white", relief="flat", padx=15, command=self._start)
        self.btn_start.pack(side="left", padx=5)
        self.btn_stop = Button(ctrl_f, text="⏹ 停止", font=self.F, bg=self.C["danger"], fg="white", relief="flat", padx=15, state="disabled", command=self._stop)
        self.btn_stop.pack(side="left", padx=5)
        Frame(ctrl_f).pack(side="left", fill="x", expand=True)
        Button(ctrl_f, text="🔊 测试语音", font=self.F, bg=self.C["info"], fg="white", relief="flat", padx=10, command=self._test).pack(side="right")
        disp_f = Frame(main, bg=self.C["bg"])
        disp_f.pack(fill="both", expand=True, pady=5)
        Label(disp_f, text="📖 原始识别:", font=self.F, bg=self.C["bg"]).pack(anchor="w")
        self.txt_raw = Text(disp_f, height=3, font=("Consolas", 9), relief="solid", bd=1, wrap="word", state="disabled")
        self.txt_raw.pack(fill="x", pady=2)
        Label(disp_f, text="🎤 最终朗读:", font=self.F, bg=self.C["bg"]).pack(anchor="w")
        self.txt_proc = Text(disp_f, height=3, font=("Consolas", 9), relief="solid", bd=1, wrap="word", state="disabled", bg="#e8f5e9")
        self.txt_proc.pack(fill="both", expand=True, pady=2)
        stat_f = Frame(main, bg=self.C["bg"])
        stat_f.pack(fill="x", pady=5)
        self.stats_lbl = Label(stat_f, text="📊 帧: 0 | 识别: 0 | 朗读: 0", font=self.F, bg=self.C["bg"], fg="#555")
        self.stats_lbl.pack(side="left")
        self.status_lbl = Label(self.root, text="⚙️ 就绪", relief="sunken", anchor="w", padx=10, pady=4, font=self.F, bg="#e0e0e0")
        self.status_lbl.pack(side="bottom", fill="x")

    def _select_region(self):
        def on_sel(reg):
            self.controller.set_region(*reg)
            self.config.set("region", list(reg))
            self.region_lbl.config(text=f"✅ 已设置: {reg}")
            self.config.save()
        RegionSelector(self.root, on_sel)

    def _fullscreen(self):
        mon = mss.MSS().monitors[1] if len(mss.MSS().monitors) > 1 else mss.MSS().monitors[0]
        reg = (0, 0, mon["width"], mon["height"])
        self.controller.set_region(*reg)
        self.config.set("region", list(reg))
        self.region_lbl.config(text=f"✅ 全屏模式: {reg}")
        self.config.save()

    def _start(self):
        if not self.controller.get_region():
            messagebox.showwarning("提示", "请先选择识别区域")
            return
        self.status_lbl.config(text="🔄 初始化模型中...")
        self.btn_start.config(state="disabled")
        threading.Thread(target=self._async_start, daemon=True).start()

    def _async_start(self):
        ok = self.controller.start()
        self.root.after(0, self._finish_start, ok)

    def _finish_start(self, ok):
        if ok:
            self.btn_start.config(state="disabled", bg="#81C784")
            self.btn_stop.config(state="normal")
            self.status_lbl.config(text="🟢 运行中...")
        else:
            self.btn_start.config(state="normal")
            self.status_lbl.config(text="❌ 启动失败")
            messagebox.showerror("错误", "OCR 初始化失败，请检查网络与依赖")

    def _stop(self):
        self.controller.stop()
        self.btn_start.config(state="normal", bg=self.C["success"])
        self.btn_stop.config(state="disabled")
        self.status_lbl.config(text="🔴 已停止")

    def _test(self):
        self.status_lbl.config(text="🔊 测试中...")
        def run():
            ok = self.controller.test_voice()
            self.root.after(0, lambda: self.status_lbl.config(text="🟢 就绪" if ok else "❌ 测试失败"))
        threading.Thread(target=run, daemon=True).start()

    def _on_raw(self, text):
        self.root.after(0, lambda: self._update_text(self.txt_raw, text))

    def _on_proc(self, text):
        self.root.after(0, lambda: (self._update_text(self.txt_proc, text), self._update_stats()))

    def _update_text(self, widget, text):
        widget.config(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.config(state="disabled")

    def _update_stats(self):
        s = self.controller.stats
        self.stats_lbl.config(text=f"📊 帧: {s['frames']} | 识别: {s['recognized']} | 朗读: {s['spoken']}")

    def _on_close(self):
        if self.controller.running:
            if not messagebox.askokcancel("退出", "配音仍在运行，确定退出吗？"): return
            self.controller.stop()
        self.config.set("window_pos", [self.root.winfo_x(), self.root.winfo_y()])
        self.config.save()
        self.root.destroy()

    def run(self):
        self.root.mainloop()

# ================= 入口 =================
def check_deps():
    logger.info("🔍 检查依赖环境...")
    missing = []
    for mod, pkg in [("mss","mss"), ("numpy","numpy"), ("cv2","opencv-python"), ("PIL","Pillow"), ("pygame","pygame"), ("edge_tts","edge-tts"), ("paddleocr","paddleocr")]:
        try: __import__(mod)
        except ImportError: missing.append(pkg)
    if missing:
        logger.error(f"❌ 缺少依赖: {', '.join(missing)}")
        logger.info("💡 请执行: uv sync")
        return False
    return True

def main():
    if not check_deps():
        input("按回车键退出...")
        sys.exit(1)
    cfg = ConfigManager()
    app = MainWindow(cfg)
    app.run()

if __name__ == "__main__":
    main()