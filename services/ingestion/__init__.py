"""Ingestion pipeline (services.ingestion).

Three stages, single responsibility per stage:

    1. raw_store        — immutable storage of the uploaded artefact.
    2. adapter_mapper   — header → canonical field-name remapping.
    3. normalizer       — typed conversion + Pydantic validation.

Plus parquet_writer, which sinks validated canonical records to the
partitioned Parquet layout defined in ADR-002.
"""

from services.ingestion.adapter_mapper import (
    AdapterMapper,
    MappedRow,
    MappingResult,
)
from services.ingestion.normalizer import (
    NormalizationResult,
    Normalizer,
    RejectedRow,
)
from services.ingestion.parquet_writer import (
    DatasetMetadata,
    ParquetWriter,
    WriteResult,
)
from services.ingestion.raw_store import RawStore, StoredFile

__all__ = [
    "AdapterMapper",
    "MappedRow",
    "MappingResult",
    "Normalizer",
    "NormalizationResult",
    "RejectedRow",
    "ParquetWriter",
    "DatasetMetadata",
    "WriteResult",
    "RawStore",
    "StoredFile",
]
