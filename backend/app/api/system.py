"""
System status and health check API routes
"""
import time
import torch
from fastapi import APIRouter
from app.services.asr_service import asr_service
from app.services.alignment_service import alignment_service
from app.utils import check_ffmpeg_available, ensure_directories, logger, check_demucs_available
from app.models.schemas import SystemStatus, HealthCheckResponse
from app.config import settings, device_type

router = APIRouter(prefix="/api/system", tags=["system"])

# Track server start time
_start_time = time.time()


def _collect_accelerator_info():
    """
    Collect GPU/accelerator information for the active device.

    Returns a dict with:
      - available: bool
      - name: str | None
      - memory_used: float | None (GB)
      - memory_total: float | None (GB)

    Supports CUDA (NVIDIA) and XPU (Intel Arc / Core Ultra). For XPU the
    memory numbers come from the same unified-memory pool the device uses,
    so they reflect the device-visible portion of system memory.
    """
    info = {
        "available": False,
        "name": None,
        "memory_used": None,
        "memory_total": None,
    }

    dev = device_type(settings.DEVICE)

    try:
        if dev == "cuda" and torch.cuda.is_available():
            info["available"] = True
            info["name"] = torch.cuda.get_device_name(0)
            info["memory_used"] = torch.cuda.memory_allocated(0) / (1024**3)
            info["memory_total"] = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        elif dev == "xpu" and hasattr(torch, "xpu") and torch.xpu.is_available():
            info["available"] = True
            info["name"] = torch.xpu.get_device_name(0)
            info["memory_used"] = torch.xpu.memory_allocated(0) / (1024**3)
            # 核显没有独立显存：device properties 里的 total_memory 可能缺失、为 0，
            # 或只报出一个很小的固定值，优先用驱动视角的 mem_get_info()。
            total = None
            if hasattr(torch.xpu, "mem_get_info"):
                try:
                    _, total = torch.xpu.mem_get_info(0)
                except Exception:
                    total = None
            if not total:
                props = torch.xpu.get_device_properties(0)
                total = getattr(props, "total_memory", None)
            if total:
                info["memory_total"] = total / (1024**3)
    except Exception as e:
        logger.warning(f"Failed to collect accelerator info: {e}")

    return info


@router.get("/status", response_model=SystemStatus)
async def get_system_status():
    """
    Get system status including GPU, model, and service availability
    """
    try:
        # Check GPU (CUDA / XPU)
        accel = _collect_accelerator_info()

        # Check model status
        model_loaded = asr_service.check_model_ready()
        model_info = asr_service.get_model_info()

        # Check FFmpeg
        ffmpeg_available = check_ffmpeg_available()

        # Calculate uptime
        uptime = time.time() - _start_time

        return SystemStatus(
            status="ready" if model_loaded else "initializing",
            gpu_available=accel["available"],
            gpu_device_name=accel["name"],
            gpu_memory_used=accel["memory_used"],
            gpu_memory_total=accel["memory_total"],
            model_loaded=model_loaded,
            model_size=model_info.get("model_size"),
            model_device=model_info.get("device"),
            ffmpeg_available=ffmpeg_available,
            demucs_available=check_demucs_available(),
            uptime=uptime,
            version="1.0.0"
        )

    except Exception as e:
        logger.error(f"Failed to get system status: {e}")
        return SystemStatus(
            status="error",
            gpu_available=False,
            model_loaded=False,
            ffmpeg_available=False,
            uptime=time.time() - _start_time,
            version="1.0.0"
        )


@router.get("/health", response_model=HealthCheckResponse)
async def health_check():
    """
    Basic health check endpoint
    """
    components = {
        "api": True,
        "model": asr_service.check_model_ready(),
        "aligner": alignment_service.check_aligner_ready(),
        "ffmpeg": check_ffmpeg_available(),
    }

    all_healthy = all(components.values())

    return HealthCheckResponse(
        status="healthy" if all_healthy else "degraded",
        timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
        components=components
    )


@router.post("/initialize")
async def initialize_system():
    """
    Initialize system (load models, create directories, etc.)
    """
    try:
        logger.info("Initializing system...")

        # Create directories
        ensure_directories()

        # Check FFmpeg
        check_ffmpeg_on_startup()

        # Preload ASR model (lazy loading will happen on first request otherwise)
        logger.info("Models will be loaded on first use (lazy loading)")

        return {
            "success": True,
            "message": "System initialized successfully",
            "model_path": settings.ASR_MODEL_PATH,
            "device": settings.DEVICE
        }

    except Exception as e:
        logger.error(f"Initialization failed: {e}")
        return {
            "success": False,
            "message": f"Initialization failed: {str(e)}"
        }


@router.get("/config")
async def get_system_config():
    """
    Get current system configuration
    """
    return {
        "model_size": settings.ASR_MODEL_SIZE,
        "device": settings.DEVICE,
        "device_type": device_type(settings.DEVICE),
        "dtype": settings.DTYPE,
        "attn_implementation": settings.ATTN_IMPLEMENTATION,
        "max_batch_size": settings.MAX_INFERENCE_BATCH_SIZE,
        "max_new_tokens": settings.MAX_NEW_TOKENS,
        "host": settings.HOST,
        "port": settings.PORT,
        "max_upload_size": settings.MAX_UPLOAD_SIZE
    }
