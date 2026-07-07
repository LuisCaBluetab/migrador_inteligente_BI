from typing import List, Dict, Any
from collections import defaultdict
import uuid
from src.models.canonical_visual import CanonicalVisual, VisualField

class DashboardCompiler:

    @staticmethod
    def _map_field_well(field: VisualField, dataset_identifier: str, axis_type: str) -> Dict[str, Any]:
        """
        Traduce un VisualField canónico en la estructura de campo estricta de QuickSight.
        Deduce si es medida, dimensión o fecha según el contexto del eje y el ID.
        """
        col_name = field.field_name or "unknown_column"
        
        # Lógica de detección de tipo de campo para QuickSight
        if axis_type == "Y_AXIS":  # Las métricas analíticas van como medidas numéricas sumatizadas
            return {
                "NumericalMeasureField": {
                    "FieldId": f"m_{col_name}_{str(uuid.uuid4())[:4]}",
                    "Column": {"DataSetIdentifier": dataset_identifier, "ColumnName": col_name},
                    "AggregationFunction": {"SimpleNumericalAggregation": "SUM"}
                }
            }
        
        # Validación de campos de fecha por nombre de columna
        nombre_lower = col_name.lower()
        es_fecha = "date" in nombre_lower or "time" in nombre_lower or "timestamp" in nombre_lower
        
        if es_fecha:
            return {
                "DateDimensionField": {
                    "FieldId": f"d_{col_name}_{str(uuid.uuid4())[:4]}",
                    "Column": {"DataSetIdentifier": dataset_identifier, "ColumnName": col_name},
                    "DateGranularity": "DAY"
                }
            }
            
        # Por defecto tratamos el eje como una dimensión categórica (Texto/String)
        return {
            "CategoricalDimensionField": {
                "FieldId": f"c_{col_name}_{str(uuid.uuid4())[:4]}",
                "Column": {"DataSetIdentifier": dataset_identifier, "ColumnName": col_name}
            }
        }

    @classmethod
    def _calculate_grid_geometry(cls, visual: CanonicalVisual) -> Dict[str, int]:
        """
        Traduce las coordenadas en píxeles crudas de MicroStrategy 
        al sistema proporcional de rejilla de 24 columnas de QuickSight.
        """
        # Valores por defecto seguros si la geometría viene vacía o nula
        left_px = visual.left if visual.left is not None else 0
        top_px = visual.top if visual.top is not None else 0
        width_px = visual.width if visual.width is not None else 600
        height_px = visual.height if visual.height is not None else 300

        # Asumimos un lienzo estándar de MicroStrategy de ~1500px de ancho total
        mstr_canvas_width = 1500
        px_per_column = mstr_canvas_width / 24

        # Calcular columnas en la cuadrícula de QuickSight (0 a 23)
        column = int(left_px / px_per_column)
        column = max(0, min(column, 23))
        
        column_span = int(width_px / px_per_column)
        column_span = max(2, min(column_span, 24 - column)) # Evitar desbordamiento del grid

        # Escalar filas proporcionalmente (cada fila equivale a ~40px de alto en QuickSight)
        row = int(top_px / 40)
        row_span = max(4, int(height_px / 40))

        return {
            "Column": column,
            "ColumnSpan": column_span,
            "Row": row,
            "RowSpan": row_span
        }

    @classmethod
    def compile_analysis_definition(
        cls, 
        visuals: List[CanonicalVisual], 
        dataset_arn_map: Dict[str, str]
    ) -> Dict[str, Any]:
        """
        Agrupa los visuales por página y ensambla el objeto 'Definition' 
        completo requerido por las APIs de AWS QuickSight.
        """
        # 1. Declarar los identificadores de datasets que usará el reporte
        dataset_declarations = []
        dataset_id_map = {} # Traduce did_MSTR -> Identificador_Interno_QS
        
        for index, (mstr_id, arn) in enumerate(dataset_arn_map.items()):
            identifier = f"DataSet_Source_{index + 1}"
            dataset_declarations.append({
                "Identifier": identifier,
                "DataSetArn": arn
            })
            dataset_id_map[mstr_id] = identifier

        # Fallback en caso de que el gráfico no declare un ID de dataset explícito
        default_identifier = list(dataset_id_map.values())[0] if dataset_id_map else "Datos_Reporte"

        # 2. Agrupar la lista plana de visuales por su respectiva página (Hojas)
        visuals_by_page = defaultdict(list)
        for v in visuals:
            visuals_by_page[v.page_name].append(v)

        sheets_payload = []

        # 3. Compilar cada hoja con sus respectivos visuales y layouts geométricos
        for page_name, page_visuals in visuals_by_page.items():
            sheet_id = f"sheet-{str(uuid.uuid4())[:8]}"
            qs_visuals_list = []
            grid_elements = []

            for v in page_visuals:
                v_id = f"v-{v.visual_id.lower().replace('|', '_') if v.visual_id else str(uuid.uuid4())[:8]}"
                ds_identifier = dataset_id_map.get(str(v.dataset_id).strip().upper(), default_identifier)

                # Compilar los Field Wells cruzando con nuestro Mapa de Almas integrado
                categories = [cls._map_field_well(f, ds_identifier, "X_AXIS") for f in v.x_axis]
                values = [cls._map_field_well(f, ds_identifier, "Y_AXIS") for f in v.y_axis]
                colors = [cls._map_field_well(f, ds_identifier, "COLOR_BY") for f in v.color_by]

                # Estructurar la configuración según el tipo de gráfico canónico
                chart_config = {}
                visual_key = "TableVisual" # Por defecto Tabla

                if v.visual_type == "LINE_CHART":
                    visual_key = "LineChartVisual"
                    chart_config = {
                        "FieldWells": {
                            "LineChartAggregatedFieldWells": {
                                "Category": categories,
                                "Values": values,
                                "Colors": colors
                            }
                        }
                    }
                elif v.visual_type == "BAR_CHART":
                    visual_key = "BarChartVisual"
                    chart_config = {
                        "FieldWells": {
                            "BarChartAggregatedFieldWells": {
                                "Category": categories,
                                "Values": values,
                                "Colors": colors
                            }
                        }
                    }
                elif v.visual_type in ["PIE_CHART", "DONUT_CHART"]:
                    visual_key = "PieChartVisual"
                    chart_config = {
                        "FieldWells": {
                            "PieChartAggregatedFieldWells": {
                                "Category": categories,
                                "Values": values
                            }
                        }
                    }
                else:
                    # Formato por defecto para Grillas/Tablas estructurales
                    visual_key = "TableVisual"
                    chart_config = {
                        "FieldWells": {
                            "TableAggregatedFieldWells": {
                                "GroupBy": categories,
                                "Values": values
                            }
                        }
                    }

                # Insertar la pieza del visual estructurada
                qs_visuals_list.append({
                    visual_key: {
                        "VisualId": v_id,
                        "Title": {"FormatText": {"PlainText": v.title}},
                        "ChartConfiguration": chart_config
                    }
                })

                # Calcular la geometría para colocar el visual en la rejilla de la hoja
                geo = cls._calculate_grid_geometry(v)
                grid_elements.append({
                    "VisualId": v_id,
                    "ElementType": "VISUAL",
                    "Column": geo["Column"],
                    "ColumnSpan": geo["ColumnSpan"],
                    "Row": geo["Row"],
                    "RowSpan": geo["RowSpan"]
                })

            # Añadir la definición de la hoja completa al set de datos de AWS
            sheets_payload.append({
                "SheetId": sheet_id,
                "Name": page_name,
                "Visuals": qs_visuals_list,
                "Layouts": [
                    {
                        "GridLayout": {
                            "Elements": grid_elements
                        }
                    }
                ]
            })

        # 4. Consolidar el objeto global de definición de análisis
        return {
            "DataSetIdentifierDeclarations": dataset_declarations,
            "Sheets": sheets_payload
        }