"""
设备自检脚本 —— 用于在目标机器上验证 CUDA / XPU / CPU 环境是否就绪

用法:
    python check_device.py

输出示例（Intel 185H 核显）:
    torch version      : 2.x.x+xpu
    CUDA available     : False
    XPU available      : True
    XPU device name    : Intel(R) Arc(TM) Graphics
    -> 检测到的设备     : xpu
    -> dtype            : float16
    -> attention        : eager
    [OK] 配置看起来可用，建议继续运行后端验证转写功能
"""
import os
import sys
from pathlib import Path

# 允许从 backend/ 目录直接运行
sys.path.insert(0, str(Path(__file__).resolve().parent))

import torch  # noqa: E402


def _section(title: str):
    print()
    print("=" * 60)
    print(title)
    print("=" * 60)


def main() -> int:
    _section("PyTorch / 加速器检测")

    print(f"torch version      : {torch.__version__}")
    print(f"torch file         : {torch.__file__}")
    print(f"CUDA build version : {torch.version.cuda}")

    # --- CUDA ---
    cuda_ok = False
    try:
        cuda_ok = torch.cuda.is_available()
    except Exception as e:
        print(f"CUDA probe error   : {e}")
    print(f"CUDA available     : {cuda_ok}")
    if cuda_ok:
        print(f"CUDA device name   : {torch.cuda.get_device_name(0)}")
        try:
            total = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
            print(f"CUDA memory total  : {total:.2f} GB")
        except Exception:
            pass

    # --- XPU (Intel) ---
    xpu_ok = False
    if hasattr(torch, "xpu"):
        try:
            xpu_ok = torch.xpu.is_available()
        except Exception as e:
            print(f"XPU probe error    : {e}")
        print(f"XPU available      : {xpu_ok}")
        if xpu_ok:
            try:
                print(f"XPU device name    : {torch.xpu.get_device_name(0)}")
            except Exception as e:
                print(f"XPU name error     : {e}")
            # 核显没有独立显存：device properties 的 total_memory 可能缺失、为 0
            # 或只报出一个很小的固定值，优先用驱动视角的 mem_get_info()。
            try:
                free, total = torch.xpu.mem_get_info(0)
                print(f"XPU memory total   : {total / (1024 ** 3):.2f} GB (共享内存)")
                print(f"XPU memory free    : {free / (1024 ** 3):.2f} GB")
            except Exception:
                try:
                    props = torch.xpu.get_device_properties(0)
                    total = getattr(props, "total_memory", None)
                    if total:
                        print(f"XPU memory total   : {total / (1024 ** 3):.2f} GB (共享内存)")
                except Exception:
                    pass
    else:
        print("XPU available      : False (当前 torch 构建不含 XPU 后端)")
        print("                    -> 需要安装 XPU 版 torch:")
        print("                    pip install torch --index-url https://download.pytorch.org/whl/xpu")

    # --- 项目实际配置 ---
    _section("项目配置（app.config）")
    try:
        from app.config import settings, device_type
    except Exception as e:
        print(f"导入 app.config 失败: {e}")
        print("（请在 backend/ 目录下运行本脚本）")
        return 2

    print(f"-> 检测到的设备     : {settings.DEVICE}")
    print(f"-> 设备类型         : {device_type(settings.DEVICE)}")
    print(f"-> dtype            : {settings.DTYPE}")
    print(f"-> attention        : {settings.ATTN_IMPLEMENTATION}")
    print(f"-> batch size       : {settings.MAX_INFERENCE_BATCH_SIZE}")
    print(f"-> xpu empty_cache  : {settings.XPU_EMPTY_CACHE}")
    print(f"-> 模型             : {settings.ASR_MODEL_SIZE}")
    print(f"-> 模型路径         : {settings.ASR_MODEL_PATH}")
    print(f"-> aligner 路径     : {settings.FORCED_ALIGNER_PATH}")

    # 环境变量覆盖检查
    for var in ("DEVICE", "USE_CPU", "DTYPE", "ATTN_IMPLEMENTATION", "ASR_MODEL_SIZE"):
        val = os.getenv(var)
        if val is not None:
            print(f"   环境变量 {var} = {val}")

    # --- 模型文件检查 ---
    _section("模型文件检查")
    ok = True
    for label, path in (
        ("ASR 模型", settings.ASR_MODEL_PATH),
        ("Forced Aligner", settings.FORCED_ALIGNER_PATH),
    ):
        exists = Path(path).exists()
        print(f"{label:20s}: {'[OK]' if exists else '[缺失]'} {path}")
        if not exists:
            ok = False

    # --- 实际加载测试 ---
    _section("实际加载测试（会占用显存/内存，稍等）")
    if not ok:
        print("[跳过] 模型文件不完整，无法测试加载")
        return 1

    try:
        from qwen_asr import Qwen3ASRModel
        model = Qwen3ASRModel.from_pretrained(
            settings.ASR_MODEL_PATH,
            dtype=settings.get_torch_dtype(),
            device_map=settings.DEVICE,
            attn_implementation=settings.ATTN_IMPLEMENTATION,
            max_inference_batch_size=4,
            max_new_tokens=16,
        )
        print(f"[OK] 模型加载成功 -> device: {model.device}, dtype: {model.dtype}")
        print(f"     attention: {model.model.config._attn_implementation}")
    except Exception as e:
        print(f"[失败] 模型加载失败: {type(e).__name__}: {e}")
        return 1

    _section("结论")
    if device_type(settings.DEVICE) == "xpu":
        print("[OK] XPU 配置可用，建议继续运行后端验证实际转写。")
        print("     提醒: XPU 下已默认 ASR_MODEL_SIZE=0.6B（1.7B 在核显上慢于实时）；")
        print("           需要更高精度可设 ASR_MODEL_SIZE=1.7B。")
        print("           XPU 下已默认 DTYPE=float16、MAX_INFERENCE_BATCH_SIZE=8；")
        print("           仍 OOM 时把 MAX_INFERENCE_BATCH_SIZE 继续调小（4 / 2）。")
        print("           torch 2.14/2.15 在 Windows 上不要开 XPU_EMPTY_CACHE（会崩进程）。")
    elif device_type(settings.DEVICE) == "cuda":
        print("[OK] CUDA 配置可用。")
    else:
        print("[OK] CPU 模式可用（速度较慢但稳定）。")
        print("     若想用核显加速，确认已安装 XPU 版 torch 且 Intel 驱动为最新。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
