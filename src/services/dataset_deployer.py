import uuid
import logging
import re  # <--- IMPORTANTE: Importamos librería de expresiones regulares
from typing import Dict, Any, Optional
from src.models.canonical_model import CanonicalDataset

logger = logging.getLogger(__name__)

class DatasetDeployer:
    TYPE_MAPPING = {
            "STRING": "STRING",
            "INTEGER": "INTEGER",
            "DOUBLE": "DECIMAL",
            "DECIMAL": "DECIMAL",
            "DATE": "DATE",
            "DATETIME": "DATETIME",
            "TIMESTAMP": "DATETIME",
            "TIME": "DATETIME",
            "BOOLEAN": "BOOLEAN"
        }

    @classmethod
    def convert_to_quicksight_payload(
        cls, 
        dataset: CanonicalDataset, 
        account_id: str, 
        data_source_arn: str, 
        dataset_id: str
    ) -> Dict[str, Any]:
        """
        Toma un CanonicalDataset tipado y genera el diccionario exacto 
        para la llamada client.create_data_set() de boto3.
        """
        # 🚀 LUIS FIX: Manejo ultra-seguro para extraer nombre y sql incluso si dataset es dict
        if isinstance(dataset, dict):
            source_info = dataset.get("source_info", {})
            dataset_fields = dataset.get("fields", [])
            # Forzamos crear la lista si no existe en el dict
            if "visual_metrics" not in dataset:
                dataset["visual_metrics"] = []
            dataset_visual_metrics = dataset["visual_metrics"]
        else:
            source_info_obj = getattr(dataset, "source_info", None)
            source_info = source_info_obj.__dict__ if hasattr(source_info_obj, "__dict__") else {}
            dataset_fields = getattr(dataset, "fields", [])
            # Forzamos crear la lista en el objeto si no existe
            if not hasattr(dataset, "visual_metrics"):
                dataset.visual_metrics = []
            dataset_visual_metrics = dataset.visual_metrics

        nombre_dataset = source_info.get("name", f"Dataset_Migrado_{dataset_id}")
        sql_query = source_info.get("raw_sql", "")
        
        # ==========================================================
        # FALLBACK RESILIENTE PARA FUENTES DE TABLA PURA (TABLE_SOURCE)
        # ==========================================================
        if not sql_query and source_info.get("source_table"):
            schema = source_info.get("source_schema") or "public"
            table = source_info.get("source_table")
            sql_query = f'SELECT * FROM "{schema}"."{table}"'
        
        if not sql_query:
            raise ValueError(
                f"El dataset '{nombre_dataset}' no contiene una consulta SQL cruda "
                f"ni una tabla física mapeada útil para la migración por Direct Query."
            )

        # ==========================================================
        # COMPILACIÓN DE COLUMNAS FÍSICAS (Ignorando las Calculadas)
        # ==========================================================
        input_columns = []
        _seen_physical_columns = set()
        
        for field in dataset_fields:
            # 🚀 LUIS FIX: Manejo seguro de diccionarios y objetos
            if isinstance(field, dict):
                field_data = field
            elif hasattr(field, "model_dump"):
                field_data = field.model_dump()
            elif hasattr(field, "dict"):
                field_data = field.dict()
            else:
                field_data = field.__dict__ if hasattr(field, "__dict__") else {}
                
            is_calc = field_data.get("is_calculated", False)
            phys_name = field_data.get("physical_name")
            
            if is_calc or not phys_name:
                continue
                
            # Evitar enviar columnas físicas duplicadas a AWS
            if phys_name in _seen_physical_columns:
                continue
            _seen_physical_columns.add(phys_name)
                
            raw_type = str(field_data.get("data_type") or "STRING").strip().upper()
            qs_type = cls.TYPE_MAPPING.get(raw_type, "STRING")
            
            input_columns.append({
                "Name": phys_name,
                "Type": qs_type
            })

        physical_table_map = {
            "TablaFisicaMSTR": {
                "CustomSql": {
                    "DataSourceArn": data_source_arn,
                    "Name": "CustomSQL_MSTR",
                    "SqlQuery": sql_query,
                    "Columns": input_columns
                }
            }
        }

        # ==========================================================
        # 🚀 ARQUITECTURA MAESTRA: CAPA LÓGICA CON CAMPOS CALCULADOS
        # ==========================================================
        projected_column_names = []
        
        # 1. Proyectamos primero las columnas físicas base
        for field in dataset_fields:
            # Reutilizamos lógica segura
            if isinstance(field, dict):
                field_data = field
            else:
                field_data = field.__dict__ if hasattr(field, "__dict__") else {}
                
            if field_data.get("is_calculated", False) or not field_data.get("physical_name"):
                continue
            projected_column_names.append(field_data.get("physical_name"))

        # 2. Recorremos e inyectamos las métricas calculadas que ya procesó main.py
        campos_calculados = []
        
        for field in dataset_fields:
            # 🚀 LUIS FIX: Manejo seguro de diccionarios y objetos
            if isinstance(field, dict):
                field_data = field
            elif hasattr(field, "model_dump"):
                field_data = field.model_dump()
            elif hasattr(field, "dict"):
                field_data = field.dict()
            else:
                field_data = field.__dict__ if hasattr(field, "__dict__") else {}
            
            is_calc = field_data.get("is_calculated", False)
            # Tomamos la fórmula final que main.py ya tradujo usando el AST
            formula_final = str(field_data.get("formula") or field_data.get("quicksight_formula", "")).strip()
            
            if is_calc and formula_final and formula_final != "None":
                calc_name = str(field_data.get("name", f"calc_{uuid.uuid4().hex[:6]}")).strip()
                
                # Limpieza estándar (comillas dobles a simples, y forzamos corchetes a llaves de QuickSight)
                formula_final = formula_final.replace('"', "'").replace('[', '{').replace(']', '}')
                
                # 🛡️ CIRCUIT BREAKER 1: Bloqueo de agregaciones (Regex Súper Robusto)
                formula_lower = formula_final.lower()
                agg_functions = [
                    "sum", "avg", "average", "count", "max", "min", "distinct_count", 
                    "median", "stdev", "stdevp", "var", "varp", "percentilecont", "percentiledisc",
                    "sumif", "avgif", "countif", "minif", "maxif",
                    "sumover", "avgover", "countover", "maxover", "minover", "distinct_countover"
                ]
                regex_agg = r'(?:^|[^a-zA-Z0-9_])(?:' + '|'.join(agg_functions) + r')\s*\('
                
                if re.search(regex_agg, formula_lower):
                    logger.info(f"⚠️ [CIRCUIT-BREAKER] Agregación detectada en '{calc_name}'. Se envía al bloque Visual.")
                    # 🚀 INYECTAMOS EN EL BLUEPRINT (lista visual_metrics)
                    dataset_visual_metrics.append({
                        "mstr_id": field_data.get("mstr_id", ""),
                        "name": calc_name,
                        "quicksight_formula": formula_final,
                        "destination": "VISUAL_ANALYSIS"
                    })
                    continue

                # 🛡️ CIRCUIT BREAKER 2: Pre-compilador de Símbolos Desconocidos
                columnas_referenciadas = re.findall(r'\{([^}]+)\}', formula_final)
                columnas_invalidas = [col for col in columnas_referenciadas if col not in projected_column_names]

                if columnas_invalidas:
                    logger.warning(f"⚠️ Omisión Segura -> '{calc_name}' referencia columnas inexistentes o no traducidas: {columnas_invalidas}. Se omite para evitar fallo CONTEXTUAL_UNKNOWN_SYMBOL en AWS.")
                    continue

                # Si pasa todas las validaciones, es 100% segura para inyectar al Dataset de QuickSight
                campos_calculados.append({
                    "ColumnName": calc_name,
                    "ColumnId": f"calc_{str(uuid.uuid4())[:8]}",
                    "Expression": formula_final
                })
                # ¡Agregamos la columna recién calculada por si otra depende de ella!
                projected_column_names.append(calc_name)

        data_transforms = []

        # 3. Orden estricto de AWS: 1ro Creamos las columnas...
        if campos_calculados:
            data_transforms.append({
                "CreateColumnsOperation": {
                    "Columns": campos_calculados
                }
            })

        # ...2do Proyectamos TODAS juntas (Físicas + Calculadas)
        data_transforms.append({
            "ProjectOperation": {
                "ProjectedColumns": projected_column_names
            }
        })

        logical_table_map = {
            "TablaLogicaMSTR": {
                "Alias": "Datos_Reporte",
                "Source": {
                    "PhysicalTableId": "TablaFisicaMSTR"
                },
                "DataTransforms": data_transforms
            }
        }

        return {
            "AwsAccountId": account_id,
            "DataSetId": dataset_id,
            "Name": nombre_dataset,
            "PhysicalTableMap": physical_table_map,
            "LogicalTableMap": logical_table_map,
            "ImportMode": "DIRECT_QUERY"
        }