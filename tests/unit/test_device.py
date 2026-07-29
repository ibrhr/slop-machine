"""Device validation: GPU detection gates real providers.

Spec: the CLI defaults to GPU (--device gpu). When building a real
(non-mock) provider with --device gpu, the pipeline checks that torch can
import AND CUDA is available. --device cpu never checks. The error
messages must be actionable (install hint, driver hint).
"""

import sys
import types

import pytest

from app.device import verify_device
from app.errors import ProviderError


class FakeTorchCudaUnavailable:
    def is_available(self) -> bool:
        return False

    def __getattr__(self, name: str):
        if name == "is_available":
            return self.is_available
        raise AttributeError(name)


def test_cpu_device_never_crashes():
    verify_device("cpu")


def test_gpu_device_fails_when_torch_not_installed(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def block_torch(name, *args, **kwargs):
        if name == "torch":
            raise ImportError("No module named 'torch'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", block_torch)

    with pytest.raises(ProviderError, match="uv sync --extra gpu"):
        verify_device("gpu")


def test_gpu_device_fails_when_cuda_unavailable(monkeypatch):
    fake_torch = types.ModuleType("torch")
    fake_torch.__dict__["cuda"] = FakeTorchCudaUnavailable()
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    with pytest.raises(ProviderError, match="CUDA is not available"):
        verify_device("gpu")


def test_gpu_device_passes_when_cuda_available(monkeypatch):
    fake_torch = types.ModuleType("torch")

    class FakeCUDA:
        @staticmethod
        def is_available() -> bool:
            return True

    fake_torch.__dict__["cuda"] = FakeCUDA
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    verify_device("gpu")
