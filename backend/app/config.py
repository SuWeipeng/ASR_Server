"""
Configuration module for ASR Server
"""
from pathlib import Path
import os
import torch


def detect_device() -> str:
    """
    Detect the best available compute device.

    Priority:
      1. USE_CPU=true      -> "cpu" (explicit override, wins over everything)
      2. DEVICE env var    -> used verbatim (e.g. "cuda:0", "xpu", "cpu")
      3. CUDA available    -> "cuda:0"
      4. Intel XPU available -> "xpu" (Intel Arc / Core Ultra iGPU & dGPU)
      5. fallback          -> "cpu"

    NOTE: device detection runs once at import time. Plugging in a different
    GPU requires restarting the service (same caveat as the previous
    CUDA-only behaviour).
    """
    if os.getenv("USE_CPU", "false").lower() == "true":
        return "cpu"

    forced = os.getenv("DEVICE", "").strip()
    if forced:
        return forced

    if torch.cuda.is_available():
        return "cuda:0"

    # Intel GPU (Arc / Core Ultra) via PyTorch XPU backend.
    # torch.xpu exists in torch >= 2.4 but is only usable when the torch
    # build actually ships the XPU backend (the +xpu wheels).
    try:
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            return "xpu"
    except Exception:
        # A torch build without a working XPU runtime can raise here.
        pass

    return "cpu"


def device_type(device: str) -> str:
    """Return the generic device family for a device string ("cuda:0" -> "cuda")."""
    return device.split(":", 1)[0]


class Settings:
    """Application configuration class"""

    # Project root directory
    BASE_DIR = Path(__file__).resolve().parent.parent.parent

    # Device configuration
    USE_CPU = os.getenv("USE_CPU", "false").lower() == "true"
    DEVICE = detect_device()

    # Model configuration - select via environment variable
    # 核显（XPU）走共享内存，1.7B 实测慢于实时（30s 音频约 45s），默认用 0.6B；
    # 其余设备保持 1.7B。ASR_MODEL_SIZE 可随时覆盖。
    ASR_MODEL_SIZE = os.getenv(
        "ASR_MODEL_SIZE", "0.6B" if device_type(DEVICE) == "xpu" else "1.7B"
    )  # Options: "0.6B" or "1.7B"

    # Dynamic model path selection based on configuration
    if ASR_MODEL_SIZE == "0.6B":
        ASR_MODEL_PATH = str(BASE_DIR / "models" / "Qwen3-ASR-0.6B")
    else:
        ASR_MODEL_PATH = str(BASE_DIR / "models" / "Qwen3-ASR-1.7B")

    FORCED_ALIGNER_PATH = str(BASE_DIR / "models" / "Qwen3-ForcedAligner-0.6B")

    # Model inference parameters
    # DTYPE: "bfloat16", "float16", "float32"
    #
    # Intel XPU caveat: bfloat16 support on the XPU backend is incomplete on
    # many client GPUs (notably Meteor Lake / Arc Xe-LPG), where it either
    # errors out or silently loses precision. float16 is the safe default
    # there. CUDA keeps the historical bfloat16 default.
    DTYPE = os.getenv("DTYPE") or ("float16" if device_type(DEVICE) == "xpu" else "bfloat16")

    # Attention implementation.
    # XPU defaults to "eager": measured on a 185H iGPU (Xe-LPG) with the 0.6B
    # model, eager beat sdpa (30s audio: 17.3s vs 21.3s) with identical output.
    # sdpa does work on XPU, so ATTN_IMPLEMENTATION can override this.
    # CUDA keeps sdpa.
    ATTN_IMPLEMENTATION = os.getenv(
        "ATTN_IMPLEMENTATION"
    ) or ("eager" if device_type(DEVICE) == "xpu" else "sdpa")

    # XPU 显存释放开关。
    # torch 2.14/2.15 在 Windows 上调用 torch.xpu.empty_cache() 会在
    # ze_intel_gpu64.dll 里以 0xC0000005 直接崩掉整个进程（pytorch#198522，
    # 2.16 已修复），没有 Python traceback，try/except 接不住，所以默认不调用。
    # 确认 torch 版本安全（2.13 或 2.16+）后可设 XPU_EMPTY_CACHE=true 打开。
    XPU_EMPTY_CACHE = os.getenv("XPU_EMPTY_CACHE", "false").lower() == "true"

    # 推理批大小。XPU（尤其核显）走共享内存，激活峰值受系统内存带宽限制，
    # 默认从 32 降到 8；需要时用 MAX_INFERENCE_BATCH_SIZE 覆盖。
    MAX_INFERENCE_BATCH_SIZE = int(
        os.getenv("MAX_INFERENCE_BATCH_SIZE", "8" if device_type(DEVICE) == "xpu" else "32")
    )
    MAX_NEW_TOKENS = int(os.getenv("MAX_NEW_TOKENS", "256"))

    # Server configuration
    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(os.getenv("PORT", "8000"))

    # File upload configuration
    MAX_UPLOAD_SIZE = int(os.getenv("MAX_UPLOAD_SIZE", str(500 * 1024 * 1024)))  # 500MB
    ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".webm", ".flv"}
    ALLOWED_AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma"}
    ALLOWED_EXTENSIONS = ALLOWED_VIDEO_EXTENSIONS | ALLOWED_AUDIO_EXTENSIONS

    # Directory configuration
    UPLOAD_DIR = str(BASE_DIR / "uploads")
    TEMP_DIR = str(BASE_DIR / "temp")

    # Audio processing configuration
    AUDIO_SAMPLE_RATE = 16000
    AUDIO_CHANNELS = 1

    # Logging configuration
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

    # Frontend URL for CORS
    FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")

    # VAD Configuration
    VAD_ENABLED = os.getenv("VAD_ENABLED", "true").lower() == "true"
    VAD_THRESHOLD_DURATION = float(os.getenv("VAD_THRESHOLD_DURATION", "60"))  # seconds
    VAD_MIN_SILENCE_DURATION_MS = int(os.getenv("VAD_MIN_SILENCE_DURATION_MS", "500"))
    VAD_MAX_SPEECH_DURATION_S = float(os.getenv("VAD_MAX_SPEECH_DURATION_S", "30"))
    VAD_SAMPLE_RATE = int(os.getenv("VAD_SAMPLE_RATE", "16000"))
    VAD_MAX_SEGMENTS = int(os.getenv("VAD_MAX_SEGMENTS", "100"))
    VAD_SPEECH_PAD_MS = int(os.getenv("VAD_SPEECH_PAD_MS", "200"))  # 语音段边界向外填充
    VAD_MAX_MERGE_GAP_S = float(os.getenv("VAD_MAX_MERGE_GAP_S", "0.5"))  # 相邻语音段合并的最大间隔

    # Subtitle segmentation
    SUBTITLE_MAX_SEGMENT_DURATION = float(os.getenv("SUBTITLE_MAX_SEGMENT_DURATION", "10"))  # 秒，超长句二次切分阈值

    # Subtitle sync repair（退化段时间戳修复，补偿 aligner 在长窗口上的漂移）
    # 注意：以下 SYNC_REPAIR_* 值现仅作 sync_repair_config.json 的首次种子
    # （运行时配置走设置页 /api/sync-repair/config，改 env 需删 JSON 并重启才生效）
    SUBTITLE_SYNC_REPAIR = os.getenv("SUBTITLE_SYNC_REPAIR", "true").lower() == "true"
    SYNC_REPAIR_MAX_WORD_DUR = float(os.getenv("SYNC_REPAIR_MAX_WORD_DUR", "1.5"))  # 单词时长超过此值视为退化（秒）
    SYNC_REPAIR_SPEECH_RATIO = float(os.getenv("SYNC_REPAIR_SPEECH_RATIO", "0.35"))  # 段区间语音帧占比低于此值视为退化
    SYNC_REPAIR_SNAP_WINDOW = float(os.getenv("SYNC_REPAIR_SNAP_WINDOW", "0.7"))  # 起点静音吸附的最大前移距离（秒）
    # 2026-11-06 重构：健康锚定 + 局部重探测（替换全局 DP 预算重排）。
    # 语速上下限同时用于健康判定与候选窗可行性——判健康即冻结，保证重跑幂等。
    SYNC_REPAIR_RATE_LO = float(os.getenv("SYNC_REPAIR_RATE_LO", "4"))   # chars/s 低于视为拖沓/铺静音
    SYNC_REPAIR_RATE_HI = float(os.getenv("SYNC_REPAIR_RATE_HI", "34"))  # chars/s 高于视为挤扁/错位
    SYNC_REPAIR_SEARCH_S = float(os.getenv("SYNC_REPAIR_SEARCH_S", "12"))   # 候选窗搜索半径（秒）
    SYNC_REPAIR_MERGE_GAP = float(os.getenv("SYNC_REPAIR_MERGE_GAP", "1.2"))  # 候选窗内相邻单元最大桥接间隔（秒）
    SYNC_REPAIR_MIN_ISLAND_W = float(os.getenv("SYNC_REPAIR_MIN_ISLAND_W", "0.12"))  # 参与候选/回收的最小单元宽（秒，短感叹词岛 ~0.15s 也要能成为候选）
    # demucs 后带通（P2）：对人声做温和语音频段带通再喂 ASR/修复。探针 A/B
    # （probe_sync_truth.py，01_part1 18 窗）显示电话频段(450-3100)会丢词、
    # 语音频段(80-5500)与 raw 持平——默认关闭，仅特殊素材需要时打开。
    SYNC_REPAIR_BANDPASS = os.getenv("SYNC_REPAIR_BANDPASS", "false").lower() == "true"
    SYNC_REPAIR_BANDPASS_LO = float(os.getenv("SYNC_REPAIR_BANDPASS_LO", "80"))   # Hz
    SYNC_REPAIR_BANDPASS_HI = float(os.getenv("SYNC_REPAIR_BANDPASS_HI", "5500"))  # Hz

    @classmethod
    def get_torch_dtype(cls):
        """
        Get PyTorch dtype from string

        Raises ValueError on an unknown DTYPE rather than falling back to
        bfloat16: on XPU (e.g. Meteor Lake iGPU) bfloat16 is exactly what must
        not be silently selected, and a silent fallback would only surface
        later as a driver error or degraded transcripts.
        """
        dtype_map = {
            "bfloat16": torch.bfloat16,
            "float16": torch.float16,
            "float32": torch.float32,
        }
        try:
            return dtype_map[cls.DTYPE]
        except KeyError:
            raise ValueError(
                f"未知的 DTYPE={cls.DTYPE!r}，可选值: {', '.join(dtype_map)}"
            ) from None

    @staticmethod
    def empty_cache():
        """
        Release cached device memory for the active device.

        Handles cuda / xpu / cpu uniformly so callers don't need to branch
        on the accelerator type. Safe to call when no accelerator is present.

        XPU is opt-in via XPU_EMPTY_CACHE: torch 2.14/2.15 on Windows can kill
        the process inside the Intel driver on empty_cache(), which no
        Python-level guard can catch.
        """
        dev = device_type(settings.DEVICE)
        try:
            if dev == "cuda":
                torch.cuda.empty_cache()
            elif dev == "xpu" and hasattr(torch, "xpu") and settings.XPU_EMPTY_CACHE:
                torch.xpu.empty_cache()
        except Exception:
            # Never let cache cleanup break an unload path.
            pass

    @classmethod
    def print_config(cls):
        """Print current configuration"""
        print("=" * 60)
        print("ASR Server Configuration")
        print("=" * 60)
        print(f"Model Size: {cls.ASR_MODEL_SIZE}")
        print(f"ASR Model Path: {cls.ASR_MODEL_PATH}")
        print(f"Forced Aligner Path: {cls.FORCED_ALIGNER_PATH}")
        print(f"Device: {cls.DEVICE}")
        print(f"Dtype: {cls.DTYPE}")
        print(f"Attention Implementation: {cls.ATTN_IMPLEMENTATION}")
        print(f"Max Batch Size: {cls.MAX_INFERENCE_BATCH_SIZE}")
        print(f"Max New Tokens: {cls.MAX_NEW_TOKENS}")
        print(f"Host: {cls.HOST}")
        print(f"Port: {cls.PORT}")
        print(f"Upload Dir: {cls.UPLOAD_DIR}")
        print(f"Temp Dir: {cls.TEMP_DIR}")
        print(f"Torch Home: {os.getenv('TORCH_HOME')}")
        print(f"VAD Enabled: {cls.VAD_ENABLED}")
        print(f"VAD Threshold Duration: {cls.VAD_THRESHOLD_DURATION}s")
        print("=" * 60)


# Global settings instance
settings = Settings()

# torch.hub 缓存（silero VAD 等）固定在工程目录内，迁移时随工程一起复制。
# 用环境变量而非 torch.hub.set_dir：demucs 等子进程只能通过环境变量继承；torch 在调用时才读取，无导入顺序要求
os.environ.setdefault("TORCH_HOME", str(Settings.BASE_DIR / "models" / "torch_home"))

if __name__ == "__main__":
    settings.print_config()
