from pydantic import BaseModel, Field as PydanticField
from typing import Any, Optional, List, Dict

class Field(BaseModel):
    mstr_id: str
    type: str
    name: str
    physical_name: Optional[str] = None
    data_type: Optional[str] = None
    formula: Optional[str] = None
    is_calculated: bool = False

class SourceInfo(BaseModel):
    mstr_id: str
    name: str
    type: str
    raw_sql: Optional[str] = None
    source_schema: Optional[str] = None
    source_table: Optional[str] = None
    sql_generation_required: bool = False

class CanonicalDataset(BaseModel):
    source_info: SourceInfo
    fields: List[Field]
    # Usamos PydanticField para no colisionar con la clase Field de arriba
    visual_metrics: Optional[List[Dict[str, Any]]] = PydanticField(default_factory=list)