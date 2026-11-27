"""Importa todos os modelos para registrar as tabelas em `Base.metadata`."""

from app.catalog import models as catalog_models
from app.core.models_base import Base
from app.discovery import models as discovery_models
from app.pricing import models as pricing_models

__all__ = ["Base", "catalog_models", "discovery_models", "pricing_models"]
