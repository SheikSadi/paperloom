"""Build adapters for the configured STORAGE mode.

``STORAGE=local`` imports only the local module. GCP client libraries are not
imported unless ``STORAGE=gcp``.
"""

from dataclasses import dataclass

from fastapi import Request

from app.adapters.base import BillingLedger, BlobCache, KeyVault, Store
from app.config import Settings


@dataclass
class Services:
    settings: Settings
    store: Store
    blobs: BlobCache
    vault: KeyVault
    billing: BillingLedger
    billing_enabled: bool
    _closer: object | None = None

    async def close(self) -> None:
        closer = self._closer
        if closer is not None:
            await closer()  # type: ignore[operator]


async def build_services(settings: Settings) -> Services:
    if settings.storage == "local":
        from app.adapters.local import (
            LocalBlobCache,
            LocalDatabase,
            LocalKeyVault,
            LocalStore,
            NoOpBillingLedger,
        )

        database = LocalDatabase(settings.data_dir / "paperloom.db")
        await database.connect()
        return Services(
            settings=settings,
            store=LocalStore(database),
            blobs=LocalBlobCache(settings.data_dir / "papers"),
            vault=LocalKeyVault(database),
            billing=NoOpBillingLedger(),
            billing_enabled=False,
            _closer=database.close,
        )

    from app.adapters.gcp import (
        FirestoreStore,
        GcsBlobCache,
        GoogleFirestoreBackend,
        KmsEnvelopeCipher,
        KmsKeyVault,
    )
    from app.billing.ledger import FirestoreBillingLedger

    backend = GoogleFirestoreBackend(settings.gcp_project, settings.firestore_database)
    cipher = KmsEnvelopeCipher(settings.kms_key)
    return Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=GcsBlobCache(settings.gcs_bucket),
        vault=KmsKeyVault(backend, cipher),
        billing=FirestoreBillingLedger(backend, daily_limit=settings.free_daily_managed_turns),
        billing_enabled=True,
        _closer=None,
    )


def get_services(request: Request) -> Services:
    return request.app.state.services
