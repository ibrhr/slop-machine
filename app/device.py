"""Device validation for inference providers.

Does not import torch at module level — ``verify_device`` only imports
when checking GPU availability, and only when building real (non-mock)
providers.
"""

from __future__ import annotations

from typing import Literal

from app.errors import ProviderError

INSTALL_HINT = (
    "Inference packages not installed. "
    "Install with: uv sync --extra gpu  (or --extra cpu for CPU-only)"
)


def verify_device(device: Literal["cpu", "gpu"]) -> None:
    """Raise ``ProviderError`` if GPU is requested but CUDA is unavailable.

    ``"cpu"`` always passes. Called only by ``build_providers`` when
    constructing real (non-mock) providers.
    """
    if device == "cpu":
        return
    try:
        import torch
    except ImportError:
        raise ProviderError(INSTALL_HINT) from None
    if not torch.cuda.is_available():
        raise ProviderError(
            "GPU requested but CUDA is not available. "
            "Ensure NVIDIA drivers are installed, or use --device cpu."
        )
