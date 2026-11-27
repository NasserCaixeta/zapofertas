"""Importa todos os modelos para registrar as tabelas em `Base.metadata`."""

from app.affiliate import models as affiliate_models
from app.catalog import models as catalog_models
from app.core.models_base import Base
from app.curation import models as curation_models
from app.discovery import models as discovery_models
from app.pricing import models as pricing_models
from app.publishing import models as publishing_models

__all__ = [
    "Base",
    "affiliate_models",
    "catalog_models",
    "curation_models",
    "discovery_models",
    "pricing_models",
    "publishing_models",
]
