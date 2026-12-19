"""STORAGE=local must not execute a Google Cloud import."""

import ast
import sys
from pathlib import Path

import app.adapters.gcp as gcp_module
import app.agent.llm as llm_module
import app.agent.react as react_module
from app.adapters.base import BlobCache, KeyVault, Store
from app.adapters.gcp import GcpBlobCache, GcpKeyVault, GcpStore, KmsEnvelopeCipher
from app.adapters.local import LocalBlobCache, LocalKeyVault, LocalStore, NoOpBillingLedger
from app.billing.polar import PolarBillingLedger


def test_gcp_module_has_no_top_level_sdk_import() -> None:
    source = Path(gcp_module.__file__ or "").read_text()
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(name.startswith("google") for name in names)
    assert not any(name.startswith("google.cloud") for name in sys.modules)
    assert llm_module.ManagedGeminiProvider is not None
    assert react_module.iter_react_events is not None
    assert not any(name == "google" or name.startswith("google.genai") for name in sys.modules)


def test_local_and_gcp_classes_match_the_protocols() -> None:
    for cls, protocol in (
        (LocalStore, Store),
        (GcpStore, Store),
        (LocalBlobCache, BlobCache),
        (GcpBlobCache, BlobCache),
        (LocalKeyVault, KeyVault),
        (GcpKeyVault, KeyVault),
    ):
        for name in protocol.__protocol_attrs__:  # type: ignore[attr-defined]
            assert callable(getattr(cls, name))
    assert callable(NoOpBillingLedger.record)
    assert callable(PolarBillingLedger.handle_webhook)
    assert callable(KmsEnvelopeCipher.encrypt)
