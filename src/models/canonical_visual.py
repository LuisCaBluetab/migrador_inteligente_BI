from pydantic import BaseModel
from typing import List, Optional, Dict, Any

class VisualField(BaseModel):
    """Representa un campo lógico (dimensión o métrica) asignado a un eje del gráfico."""
    field_id: str
    field_name: Optional[str] = None  # 🎯 Blindado para aceptar None desde maquetas crudas
    aggregation: Optional[str] = None

class VisualFilter(BaseModel):
    """Representa un filtro aplicado a nivel de componente visual."""
    field_id: str
    field_name: Optional[str] = None  # 🎯 Blindado también por seguridad estructural
    filter_type: Optional[str] = None
    values: List[Any] = []

class CanonicalVisual(BaseModel):
    """Estructura canónica autocontenida para la maqueta de un componente visual."""
    visual_id: str
    title: str
    visual_type: str
    dataset_id: Optional[str] = None
    page_name: str
    top: Optional[int] = None
    left: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None
    
    # Listas estructuradas usando los sub-modelos correspondientes
    x_axis: List[VisualField] = []
    y_axis: List[VisualField] = []
    color_by: List[VisualField] = []
    filters: List[VisualFilter] = []
    
    # Nodo flexible para la inyección dinámica de linaje y auditoría forense
    additional_metadata: Dict[str, Any] = {}