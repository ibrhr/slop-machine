"""Architecture guardrail: the core app must never require the optional
inference packages (openai, faster-whisper, torch, torchaudio, chatterbox).

Spec: importing every module under ``app`` must succeed in an environment
without those packages, and must not pull them into ``sys.modules`` — all
inference imports are lazy (inside functions/constructors), guarded by
actionable ProviderError messages.
"""

import importlib
import pkgutil
import sys

import app

INFERENCE_PACKAGES = ("openai", "faster_whisper", "torch", "torchaudio", "chatterbox")


def test_all_app_modules_import_without_inference_extras():
    imported_before = set(sys.modules)
    for module_info in pkgutil.walk_packages(app.__path__, prefix="app."):
        importlib.import_module(module_info.name)
    leaked = {
        name
        for name in sys.modules
        if name.split(".")[0] in INFERENCE_PACKAGES and name not in imported_before
    }
    assert not leaked, f"app modules must not import inference packages: {leaked}"
