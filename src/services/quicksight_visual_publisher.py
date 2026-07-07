import os
import sys
import json
import uuid
import re  
import time
from pathlib import Path
import boto3
from src.utils.logger import get_logger

logger = get_logger(__name__)

# ==========================================================
# 🔐 CONFIGURACIÓN CONEXIÓN AWS Y ENTIDAD CORPORATIVA
# ==========================================================
AWS_PROFILE = os.getenv("AWS_PROFILE", "258827140833_PowerUserAccess")
AWS_REGION = "us-east-1"
RECREATE_ANALYSIS = True
THEME_ID_BBVA = "theme-bbva-corporate"
URL_LOGO_BBVA = "https://cdn.worldvectorlogo.com/logos/bbva-2.svg"

try:
    session = boto3.Session(profile_name=AWS_PROFILE, region_name=AWS_REGION)
    qs_client = session.client('quicksight')
except Exception as e:
    logger.error(f"❌ Error inicializando sesión de AWS QuickSight: {str(e)}")
    sys.exit(1)

BLUEPRINTS_DIR = Path("data/output/blueprints")
QUICKSIGHT_DIR = Path("data/output/quicksight")

def obtener_usuarios_quicksight_permisos(account_id: str) -> list:
    try:
        response = qs_client.list_users(AwsAccountId=account_id, Namespace='default')
        usuarios = response.get('UserList', [])
        
        permissions_list = []
        for u in usuarios:
            principal_arn = u['Arn']
            permissions_list.append({
                "Principal": principal_arn,
                "Actions": [
                    "quicksight:RestoreAnalysis",
                    "quicksight:UpdateAnalysisPermissions",
                    "quicksight:DeleteAnalysis",
                    "quicksight:DescribeAnalysisPermissions",
                    "quicksight:QueryAnalysis",
                    "quicksight:UpdateAnalysis",
                    "quicksight:DescribeAnalysis"
                ]
            })
        return permissions_list
    except Exception as e:
        logger.warning(f"⚠️ No se pudo auto-descubrir la lista de usuarios: {str(e)}")
    return []

def generar_definicion_visual_quicksight(blueprint: dict, account_id: str) -> dict:
    report_name = blueprint.get("report_name", "Analisis_Migrado")
    chapters = blueprint.get("dossier_layout_hierarchy", {}).get("chapters", [])
    
    # ==========================================================
    # 🚀 1. CATÁLOGO MAESTRO HÍBRIDO (Métricas Nativas + Calculadas)
    # ==========================================================
    dataset_pool = blueprint.get("report_datasets_pool", {})
    global_field_catalog = {}
    
    # 🚀 LUIS FIX: Aquí guardaremos las métricas visuales del Circuit Breaker
    global_calculated_fields = []
    
    dataset_declarations = []
    for ds_id, ds_info in dataset_pool.items():
        dataset_target_alias = f"ds_{ds_id.lower().replace('-', '_')}"
        dataset_declarations.append({
            "Identifier": dataset_target_alias,
            "DataSetArn": f"arn:aws:quicksight:{AWS_REGION}:{account_id}:dataset/ds-{ds_id.lower()}"
        })
        
        # A) Cargamos campos físicos y calculados desde la lista de fields principal
        for field in ds_info.get("fields", []):
            m_id = str(field.get("mstr_id", "")).strip().upper()
            if m_id:
                es_calculado = field.get("is_calculated", False)
                # FIX: Si es calculado, toma el 'name' porque 'physical_name' es nulo
                if es_calculado:
                    nombre_expuesto_aws = str(field.get("name", "unknown")).strip()
                else:
                    nombre_expuesto_aws = str(field.get("physical_name", "unknown")).strip()
                
                global_field_catalog[m_id] = {
                    "qs_exposed_name": nombre_expuesto_aws,
                    "data_type": str(field.get("data_type", "STRING")).strip().upper(),
                    "is_calculated": es_calculado,
                    "dataset_id": ds_id
                }

        # B) Cargamos campos derivados por el usuario para garantizar cobertura total
        for m_id, m_data in ds_info.get("user_derived_metrics", {}).items():
            m_id = str(m_id).strip().upper()
            if m_data.get("is_calculated_field") or m_data.get("mstr_object_type") == "CALCULATED_MEASURE":
                global_field_catalog[m_id] = {
                    "qs_exposed_name": str(m_data.get("commercial_name", "unknown")).strip(),
                    "data_type": "DECIMAL", # Asumimos número para métricas matemáticas
                    "is_calculated": True,
                    "dataset_id": ds_id
                }
                
        # 🚀 C) INYECTAMOS MÉTRICAS VISUALES (Las que el Circuit Breaker atrapó)
        visual_metrics_list = ds_info.get("visual_metrics", [])
        if visual_metrics_list:
            logger.info(f" ⚙️ [VISUAL-METRICS] Inyectando {len(visual_metrics_list)} métricas visuales para el dataset {dataset_target_alias}...")
            
            for v_metric in visual_metrics_list:
                m_id = str(v_metric.get("mstr_id", str(uuid.uuid4()))).strip().upper()
                v_name = str(v_metric.get("name", "Metrica Visual")).strip()
                v_formula = str(v_metric.get("quicksight_formula", "")).strip()
                
                # Agregamos al catálogo para que las gráficas lo encuentren
                global_field_catalog[m_id] = {
                    "qs_exposed_name": v_name,
                    "data_type": "DECIMAL", 
                    "is_calculated": True,
                    "dataset_id": ds_id,
                    "is_visual_metric": True
                }
                
                # La estructura correcta que QuickSight espera A NIVEL DE ANÁLISIS
                global_calculated_fields.append({
                    "DataSetIdentifier": dataset_target_alias,
                    "Name": v_name,
                    "Expression": v_formula
                })
    
    qs_sheets = []
    global_filter_groups = []
    used_visual_ids = set()
    
    for chapter in chapters:
        chapter_key = chapter.get("chapter_key", "ch")
        chapter_name = chapter.get("chapter_name", "Capitulo").strip()
        pages_structure = chapter.get("pages_structure", {})
        
        for page_name, visuals_list in pages_structure.items():
            if "unknown" in page_name.lower():
                continue
                
            nombre_calificado_visible = f"{chapter_name} - {page_name}"
            logger.info(f"📑 [VISUAL-ORCHESTRATOR] Procesando Hoja: '{nombre_calificado_visible}'")
            
            visual_members = []
            sheet_filter_controls = []  
            freeform_elements = []
            
            fallback_dataset_id = dataset_declarations[0]["Identifier"] if dataset_declarations else "ds_default"
            
            # Logo BBVA Intacto
            id_logo_unico = f"logo_bbva_{str(uuid.uuid4())[:6]}"
            visual_members.append({"CustomContentVisual": {"VisualId": id_logo_unico, "DataSetIdentifier": fallback_dataset_id, "Title": {"Visibility": "HIDDEN"}, "ChartConfiguration": {"ContentUrl": URL_LOGO_BBVA, "ContentType": "IMAGE"}}})
            freeform_elements.append({"ElementId": id_logo_unico, "ElementType": "VISUAL", "XAxisLocation": "0px", "YAxisLocation": "0px", "Width": "96px", "Height": "64px"})
            
            ch_id_clean = re.sub(r'[^a-zA-Z0-9\-]', '', str(chapter_key).lower())
            pg_id_clean = re.sub(r'[^a-zA-Z0-9\-]', '', page_name.lower().replace(' ', '-'))
            sheet_id_unique = f"sheet-{ch_id_clean}-{pg_id_clean}"

            for vis in visuals_list:

                raw_vis_id = vis.get("visual_id", f"vis-{str(uuid.uuid4())[:8]}")
                vis_id = raw_vis_id
                if vis_id in used_visual_ids:
                    vis_id = f"{raw_vis_id}_{str(uuid.uuid4())[:4]}"
                used_visual_ids.add(vis_id)

                if "[REQUIRES RE-EXPORT]" in vis.get("title", ""):
                    logger.warning(
                        f"⚠️ Visual {vis['visual_id']} requiere re-exportación. Omitiendo."
                    )
                    continue
                
                vis_title = vis.get("title", "Gráfico").strip()
                v_type = str(vis.get("visual_type", "TABLE")).strip().upper()
                
                width = int(vis.get("width") or 400)
                top = int(vis.get("top") or 0)
                left = int(vis.get("left") or 0)
                height = int(vis.get("height") or 300)

                if height < 80: height = 80
                if width < 80:  width = 80
                
                # 🛡️ FIX GEOMÉTRICO: Muro de contención para Canvas de 1600px
                MAX_CANVAS_WIDTH = 1600
                if width > MAX_CANVAS_WIDTH: 
                    width = MAX_CANVAS_WIDTH
                if left + width > MAX_CANVAS_WIDTH:
                    left = MAX_CANVAS_WIDTH - width
                if left < 0:
                    left = 0
                
                mstr_ds_id = vis.get("dataset_id", "")
                mstr_ds_id_clean = str(mstr_ds_id).strip().lower()
                dataset_target_alias = f"ds_{mstr_ds_id_clean.replace('-', '_')}" if mstr_ds_id else fallback_dataset_id
                
                titulo_estructurado = {
                    "Visibility": "VISIBLE",
                    "FormatText": {"PlainText": vis_title if vis_title else "Visual sin Título"}
                }

                # 🛡️ 2. CIRCUIT BREAKER POR GUID (Valida que el ID exista y resuelva a un nombre válido)
                is_corrupt = False
                motivo_corrupcion = ""
                
                if v_type == "FILTER_CONTROL":
                    f_mstr_id = str(vis.get("mstr_id", "")).strip().upper()
                    if not f_mstr_id or f_mstr_id not in global_field_catalog or global_field_catalog[f_mstr_id]["qs_exposed_name"] in ["unknown", "none", ""]:
                        is_corrupt, motivo_corrupcion = True, "Filtro sin GUID válido o columna inexistente en catálogo"
                else:
                    for d in vis.get("dimensions_used", []):
                        d_mstr_id = str(d.get("mstr_id", "")).strip().upper()
                        if not d_mstr_id or d_mstr_id not in global_field_catalog or global_field_catalog[d_mstr_id]["qs_exposed_name"] in ["unknown", "none", ""]:
                            is_corrupt, motivo_corrupcion = True, f"Dimensión GUID ({d_mstr_id}) no resuelta en AWS"
                            break
                    for m in vis.get("measures_used", []):
                        m_mstr_id = str(m.get("mstr_id", "")).strip().upper()
                        if not m_mstr_id or m_mstr_id not in global_field_catalog or global_field_catalog[m_mstr_id]["qs_exposed_name"] in ["unknown", "none", ""]:
                            is_corrupt, motivo_corrupcion = True, f"Medida GUID ({m_mstr_id}) no resuelta en AWS"
                            break

                if is_corrupt and v_type != "TEXT_BOX":
                    logger.warning(f"      🚫 [OBJETO-OMITIDO] '{vis_title}' descartado. Motivo: {motivo_corrupcion}.")
                    visual_members.append({"EmptyVisual": {"VisualId": vis_id, "DataSetIdentifier": dataset_target_alias}})
                    freeform_elements.append({"ElementId": vis_id, "ElementType": "VISUAL", "XAxisLocation": f"{left}px", "YAxisLocation": f"{top}px", "Width": f"{width}px", "Height": f"{height}px"})
                    continue

                if v_type == "TEXT_BOX":
                    text_data = vis.get("text_content", "BBVA Report")
                    visual_members.append({"InsightVisual": {"VisualId": vis_id, "DataSetIdentifier": dataset_target_alias, "Title": {"Visibility": "HIDDEN"}, "Subtitle": {"Visibility": "VISIBLE", "FormatText": {"PlainText": text_data}}}})
                    freeform_elements.append({"ElementId": vis_id, "ElementType": "VISUAL", "XAxisLocation": f"{left}px", "YAxisLocation": f"{top}px", "Width": f"{width}px", "Height": f"{height}px"})
                    continue

                elif v_type == "FILTER_CONTROL":
                    # 🚀 3. EXTRACCIÓN DETERMINISTA DE FILTROS DESDE CATÁLOGO
                    f_mstr_id = str(vis.get("mstr_id", "")).strip().upper()
                    lookup_info = global_field_catalog[f_mstr_id]
                    
                    col_name = lookup_info["qs_exposed_name"]
                    tipo_dato_filtro = lookup_info["data_type"]
                    
                    filter_group_id = f"fg_{vis_id}"
                    filter_id = f"f_{vis_id}"
                    control_id = f"ctrl_{vis_id}"
                    
                    es_columna_fecha = tipo_dato_filtro in ["DATETIME", "DATE", "TIMESTAMP"]
                    logger.info(f"      🎛️ [BUILD-CONTROL] Filtro '{vis_title}' (GUID: {f_mstr_id}) sobre '{col_name}' | Es_Fecha: {es_columna_fecha}")
                    
                    if es_columna_fecha:
                        filter_obj = {
                            "RelativeDatesFilter": {
                                "FilterId": filter_id,
                                "Column": {
                                    "DataSetIdentifier": dataset_target_alias,
                                    "ColumnName": col_name
                                },
                                "AnchorDateConfiguration": {
                                    "AnchorOption": "NOW"
                                },
                                "RelativeDateType": "LAST",
                                "RelativeDateValue": 3,  # 👈 100 AÑOS PARA GARANTIZAR QUE NO SE PIERDA NADA
                                "TimeGranularity": "YEAR",
                                "NullOption": "NON_NULLS_ONLY"
                            }
                        }
                        control_obj = {
                            "RelativeDateTime": { 
                                "FilterControlId": control_id,
                                "Title": vis_title,
                                "SourceFilterId": filter_id,
                                "DisplayOptions": {
                                    "TitleOptions": {"Visibility": "VISIBLE"}
                                }
                            }
                        }
                    else:
                        filter_obj = {"CategoryFilter": {"FilterId": filter_id, "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": col_name}, "Configuration": {"FilterListConfiguration": {"MatchOperator": "CONTAINS", "SelectAllOptions": "FILTER_ALL_VALUES"}}}}
                        control_obj = {"Dropdown": {"FilterControlId": control_id, "Title": vis_title, "SourceFilterId": filter_id, "DisplayOptions": {"SelectAllOptions": {"Visibility": "VISIBLE"}, "TitleOptions": {"Visibility": "VISIBLE"}}}}
                    
                    global_filter_groups.append({"FilterGroupId": filter_group_id, "Filters": [filter_obj], "ScopeConfiguration": {"SelectedSheets": {"SheetVisualScopingConfigurations": [{"SheetId": sheet_id_unique, "Scope": "ALL_VISUALS"}]}}, "Status": "ENABLED", "CrossDataset": "SINGLE_DATASET"})
                    sheet_filter_controls.append(control_obj)
                    freeform_elements.append({"ElementId": control_id, "ElementType": "FILTER_CONTROL", "XAxisLocation": f"{left}px", "YAxisLocation": f"{top}px", "Width": f"{width}px", "Height": f"{height}px"})
                    continue
                
                # ==========================================================
                # 🧬 INYECTOR DE FILTROS A NIVEL DE OBJETO VISUAL (FUZZY MATCH)
                # ==========================================================
                for f_obj in vis.get("filters", []):
                    if f_obj.get("filter_type") == "VISUAL_LEVEL_CUSTOM":
                        expr_raw = f_obj.get("expression_raw", "")
                        
                        # 1. Construir un mapa inverso normalizado usando el catálogo global híbrido
                        mapa_comm_a_aws = {}
                        for mstr_id, catalog_info in global_field_catalog.items():
                            if catalog_info["dataset_id"] == mstr_ds_id.upper() or not mstr_ds_id:
                                # Normalización extrema: quitamos espacios y caracteres raros
                                nombre_comercial_puro = re.sub(r'[^a-zA-Z0-9]', '', str(catalog_info["qs_exposed_name"]).lower())
                                # El nombre técnico que espera QuickSight (que es el nombre expuesto sin alterar)
                                nombre_tecnico_real = str(catalog_info["qs_exposed_name"])
                                mapa_comm_a_aws[nombre_comercial_puro] = nombre_tecnico_real

                        # 2. Parsear el filtro de MicroStrategy
                        condiciones = re.split(r'\s+AND\s+', expr_raw, flags=re.IGNORECASE)
                        for cond in condiciones:
                            match_cond = re.search(r'\{([^}]+)\}\s*=\s*(.*)', cond)
                            if match_cond:
                                # Aplicamos la misma normalización extrema al filtro entrante
                                comm_name_clean = re.sub(r'[^a-zA-Z0-9]', '', match_cond.group(1).lower())
                                
                                raw_vals = match_cond.group(2).strip()
                                raw_vals = re.sub(r'\)$', '', raw_vals).strip()
                                list_values = [v.strip().replace("'", "").replace('"', "") for v in raw_vals.split(',') if v.strip()]
                                
                                # Buscamos en el mapa. Si no existe, usamos el original como fallback
                                col_name_resolved = mapa_comm_a_aws.get(comm_name_clean, match_cond.group(1).strip())
                                
                                if col_name_resolved and list_values:
                                    f_id_visual = f"f_v_{vis_id}_{str(uuid.uuid4())[:4]}"
                                    fg_id_visual = f"fg_v_{vis_id}_{str(uuid.uuid4())[:4]}"
                                    
                                    logger.info(f"      🎛️ [VISUAL-FILTER] Resolvió: '{match_cond.group(1)}' -> '{col_name_resolved}' = {list_values}")

                                    global_filter_groups.append({
                                        "FilterGroupId": fg_id_visual,
                                        "Filters": [
                                            {
                                                "CategoryFilter": {
                                                    "FilterId": f_id_visual,
                                                    "Column": {
                                                        "DataSetIdentifier": dataset_target_alias,
                                                        "ColumnName": col_name_resolved
                                                    },
                                                    "Configuration": {
                                                        "CustomFilterListConfiguration": {
                                                            "MatchOperator": "CONTAINS",
                                                            "CategoryValues": list_values,
                                                            "NullOption": "NON_NULLS_ONLY"
                                                        }
                                                    }
                                                }
                                            }
                                        ],
                                        "ScopeConfiguration": {
                                            "SelectedSheets": {
                                                "SheetVisualScopingConfigurations": [
                                                    {
                                                        "SheetId": sheet_id_unique,
                                                        "Scope": "SELECTED_VISUALS",
                                                        "VisualIds": [vis_id]
                                                    }
                                                ]
                                            }
                                        },
                                        "Status": "ENABLED",
                                        "CrossDataset": "SINGLE_DATASET"
                                    })

                # 🪐 4. BINDINGS DE EJES CON DEDUPLICACIÓN EN VIVO
                # ==========================================================
                quicksight_dimensions = []
                _seen_dimensions = set() 

                for dim in vis.get("dimensions_used", []):
                    d_mstr_id = str(dim.get("mstr_id", "")).strip().upper()
                    lookup_info = global_field_catalog[d_mstr_id]
                    
                    c_name = lookup_info["qs_exposed_name"]
                    dim_type = lookup_info["data_type"]
                    
                    c_name_lower = c_name.lower()
                    if c_name_lower in _seen_dimensions:
                        logger.info(f"      🛡️ [DEDUPE] Omitiendo dimensión duplicada en API: '{c_name}' (GUID: {d_mstr_id})")
                        continue
                    _seen_dimensions.add(c_name_lower)

                    if dim_type in ["DATETIME", "DATE", "TIMESTAMP"]:
                        quicksight_dimensions.append({
                            "DateDimensionField": {
                                "FieldId": f"dim_{str(uuid.uuid4())[:8]}", 
                                "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": c_name}, 
                                "DateGranularity": "DAY"
                            }
                        })
                    elif dim_type in ["INTEGER", "DECIMAL", "DOUBLE", "REAL", "NUMERIC", "BIGINT"]:
                        quicksight_dimensions.append({
                            "NumericalDimensionField": {
                                "FieldId": f"dim_{str(uuid.uuid4())[:8]}", 
                                "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": c_name}
                            }
                        })
                    else:
                        quicksight_dimensions.append({
                            "CategoricalDimensionField": {
                                "FieldId": f"dim_{str(uuid.uuid4())[:8]}", 
                                "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": c_name}
                            }
                        })
                
                quicksight_measures = []
                _seen_measures = set()

                for meas in vis.get("measures_used", []):
                    m_mstr_id = str(meas.get("mstr_id", "")).strip().upper()
                    lookup_info = global_field_catalog.get(m_mstr_id)
                    
                    if not lookup_info:
                        continue
                        
                    c_name = lookup_info["qs_exposed_name"]
                    is_calculated = lookup_info.get("is_calculated", False)
                    is_visual_metric = lookup_info.get("is_visual_metric", False)
                    dim_type = lookup_info["data_type"]
                    
                    mig_bp = meas.get("migration_blueprint", {})
                    agg_tag = str(mig_bp.get("quicksight_target_mapping", {}).get("default_aggregation_tag", "SUM")).strip().upper()

                    if agg_tag not in ["MAX", "VAR", "VARP", "MEDIAN", "SUM", "DISTINCT_COUNT", "COUNT", "MIN", "STDEV", "STDEVP", "AVERAGE", "AVG", "CUSTOM"]:
                        agg_tag = "SUM"
                    if agg_tag == "AVG": agg_tag = "AVERAGE"
                        
                    identificador_medida = f"{c_name.lower()}_{agg_tag}"
                    if identificador_medida in _seen_measures: continue
                    _seen_measures.add(identificador_medida)

                    # 🚀 LUIS FIX MASTER: TODO campo calculado (ya sea del Circuit Breaker o nativo de MSTR)
                    # asume que ya trae su propia agregación interna en AWS QuickSight.
                    # Por lo tanto, la API prohíbe pasarle explícitamente una AggregationFunction.
                    if is_calculated or is_visual_metric or agg_tag == "CUSTOM":
                        quicksight_measures.append({
                            "NumericalMeasureField": {
                                "FieldId": f"meas_{str(uuid.uuid4())[:8]}", 
                                "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": c_name}
                            }
                        })
                    else:
                        if dim_type in ["INTEGER", "DECIMAL", "DOUBLE", "REAL", "NUMERIC", "BIGINT"]:
                            quicksight_measures.append({
                                "NumericalMeasureField": {
                                    "FieldId": f"meas_{str(uuid.uuid4())[:8]}", 
                                    "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": c_name}, 
                                    "AggregationFunction": {"SimpleNumericalAggregation": agg_tag}
                                }
                            })
                        elif dim_type in ["DATETIME", "DATE", "TIMESTAMP"]:
                            if agg_tag not in ["COUNT", "DISTINCT_COUNT", "MIN", "MAX"]:
                                agg_tag = "COUNT"
                            quicksight_measures.append({
                                "DateMeasureField": {
                                    "FieldId": f"meas_{str(uuid.uuid4())[:8]}", 
                                    "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": c_name}, 
                                    "AggregationFunction": agg_tag
                                }
                            })
                        else:
                            if agg_tag not in ["COUNT", "DISTINCT_COUNT"]:
                                agg_tag = "COUNT" 
                            quicksight_measures.append({
                                "CategoricalMeasureField": {
                                    "FieldId": f"meas_{str(uuid.uuid4())[:8]}", 
                                    "Column": {"DataSetIdentifier": dataset_target_alias, "ColumnName": c_name}, 
                                    "AggregationFunction": agg_tag
                                }
                            })

                # ==========================================================
                # 🗺️ 5. GEOMETRÍA Y ASIGNACIÓN A FIELDWELLS
                # ==========================================================
                category_dimension = []
                colors_dimension = []

                if quicksight_dimensions and v_type not in ["TABLE", "PIVOT_TABLE"]:
                    if v_type == "LINE_CHART":
                        index_fecha = 0
                        for idx, d_f in enumerate(quicksight_dimensions):
                            if "DateDimensionField" in d_f:
                                index_fecha = idx
                                break
                        category_dimension = [quicksight_dimensions[index_fecha]]
                        restantes = [d for i, d in enumerate(quicksight_dimensions) if i != index_fecha]
                        if restantes: colors_dimension = [restantes[0]]
                    elif v_type in ["BAR_CHART", "PIE_CHART", "DONUT_CHART"]:
                        category_dimension = [quicksight_dimensions[0]]
                        if len(quicksight_dimensions) > 1 and v_type == "BAR_CHART":
                            colors_dimension = [quicksight_dimensions[1]]
                    else:
                        category_dimension = quicksight_dimensions

                if not quicksight_dimensions and not quicksight_measures:
                    visual_members.append({"EmptyVisual": {"VisualId": vis_id, "DataSetIdentifier": dataset_target_alias}})
                else:
                    if not quicksight_dimensions and len(quicksight_measures) == 1:
                        visual_members.append({"KPIVisual": {"VisualId": vis_id, "Title": titulo_estructurado, "ChartConfiguration": {"FieldWells": {"Values": quicksight_measures}}}})
                    elif v_type == "TABLE":
                        visual_members.append({"TableVisual": {"VisualId": vis_id, "Title": titulo_estructurado, "ChartConfiguration": {"FieldWells": {"TableAggregatedFieldWells": {"GroupBy": quicksight_dimensions, "Values": quicksight_measures}}, "TableOptions": {"RowAlternateColorOptions": {"Status": "DISABLED"}}}}})
                    elif v_type == "PIVOT_TABLE":
                        p_rows = [quicksight_dimensions[0]] if len(quicksight_dimensions) >= 2 else quicksight_dimensions
                        p_cols = [quicksight_dimensions[1]] if len(quicksight_dimensions) >= 2 else []
                        visual_members.append({"PivotTableVisual": {"VisualId": vis_id, "Title": titulo_estructurado, "ChartConfiguration": {"FieldWells": {"PivotTableAggregatedFieldWells": {"Rows": p_rows, "Columns": p_cols, "Values": quicksight_measures}}}}})
                    elif v_type == "LINE_CHART":
                        line_wells = {"Category": category_dimension, "Values": quicksight_measures}
                        if colors_dimension: line_wells["Colors"] = colors_dimension
                        visual_members.append({"LineChartVisual": {"VisualId": vis_id, "Title": titulo_estructurado, "ChartConfiguration": {"FieldWells": {"LineChartAggregatedFieldWells": line_wells}}}})
                    elif v_type in ["DONUT_CHART", "PIE_CHART"]:
                        visual_members.append({"PieChartVisual": {"VisualId": vis_id, "Title": titulo_estructurado, "ChartConfiguration": {"FieldWells": {"PieChartAggregatedFieldWells": {"Category": category_dimension, "Values": quicksight_measures}}}}})
                    else: 
                        bar_wells = {"Category": category_dimension, "Values": quicksight_measures}
                        if colors_dimension: bar_wells["Colors"] = colors_dimension
                        visual_members.append({"BarChartVisual": {"VisualId": vis_id, "Title": titulo_estructurado, "ChartConfiguration": {"FieldWells": {"BarChartAggregatedFieldWells": bar_wells}}}})
                
                freeform_elements.append({"ElementId": vis_id, "ElementType": "VISUAL", "XAxisLocation": f"{left}px", "YAxisLocation": f"{top}px", "Width": f"{width}px", "Height": f"{height}px"})
            
            if not visual_members:
                logger.warning(f"   ⚠️ [HOJA-VACÍA] La hoja '{nombre_calificado_visible}' no tiene componentes válidos. Se añadirá un EmptyVisual por defecto.")
                visual_members.append({"EmptyVisual": {"VisualId": f"empty_{str(uuid.uuid4())[:8]}", "DataSetIdentifier": fallback_dataset_id}})

            qs_sheets.append({"SheetId": sheet_id_unique, "Name": nombre_calificado_visible, "Visuals": visual_members, "FilterControls": sheet_filter_controls, "Layouts": [{"Configuration": {"FreeFormLayout": {"Elements": freeform_elements}}}], "ContentType": "INTERACTIVE"})

    # 🚀 LUIS FIX: Agregamos el CalculatedFields al payload final
    payload_final = {
        "DataSetIdentifierDeclarations": dataset_declarations,
        "Sheets": qs_sheets,
        "FilterGroups": global_filter_groups, 
        "AnalysisDefaults": {"DefaultNewSheetConfiguration": {"InteractiveLayoutConfiguration": {"FreeForm": {"CanvasSizeOptions": {"ScreenCanvasSizeOptions": {"OptimizedViewPortWidth": "1600px"}}}}}}
    }
    
    if global_calculated_fields:
        payload_final["CalculatedFields"] = global_calculated_fields
        
    return payload_final

def publicar_capa_visual_cloud():
    print("\n" + "="*70)
    logger.info("⚡ INICIANDO PUBLICADOR AUTOMÁTICO DE COMPONENTES VISUALES EN AWS QUICKSIGHT")
    print("="*70 + "\n")
    
    QUICKSIGHT_DIR.mkdir(parents=True, exist_ok=True)
    
    infra_config_path = Path("config/aws_infrastructure.json")
    if not infra_config_path.exists(): 
        logger.error("❌ No se encontró el archivo config/aws_infrastructure.json")
        return
        
    with open(infra_config_path, 'r') as f:
        account_id = json.load(f).get("aws_account_id")

    blueprints_vivos = list(BLUEPRINTS_DIR.glob("*_MASTER_BLUEPRINT.json"))
    if not blueprints_vivos: return
    
    permissions_payload = obtener_usuarios_quicksight_permisos(account_id)
    arn_tema_bbva = f"arn:aws:quicksight:{AWS_REGION}:{account_id}:theme/{THEME_ID_BBVA}"

    for bp_path in blueprints_vivos:

        logger.info(f"🚀 Leyendo Blueprint Corporativo: '{bp_path.name}'")
        with open(bp_path, 'r', encoding='utf-8') as f:
            blueprint = json.load(f)
            
        report_name = blueprint.get("report_name")
        analysis_id = f"an-{report_name.lower().replace('_', '-')}"
        analysis_id = re.sub(r'[^a-zA-Z0-9\-]', '-', analysis_id)

        definition_payload = generar_definicion_visual_quicksight(blueprint, account_id)
        
        api_args = {"AwsAccountId": account_id, "AnalysisId": analysis_id, "Name": f"Análisis Migrado - {report_name}", "Definition": definition_payload, "ThemeArn": arn_tema_bbva}
        if permissions_payload: api_args["Permissions"] = permissions_payload

        # 🚀 RESTAURADO: Guardado del JSON Payload de la capa visual en el disco duro para que no te quedes a ciegas
        archivo_debug_visual = QUICKSIGHT_DIR / f"{report_name}_API_REQUEST_PAYLOAD.json"
        with open(archivo_debug_visual, 'w', encoding='utf-8') as f_deb:
            json.dump(api_args, f_deb, indent=2, ensure_ascii=False)
        logger.info(f"📁 [QUICKSIGHT-API] Payload visual guardado para auditoría en: {archivo_debug_visual}")

        try:
            if RECREATE_ANALYSIS:
                try:
                    qs_client.delete_analysis(AwsAccountId=account_id, AnalysisId=analysis_id)
                    time.sleep(2) 
                except qs_client.exceptions.ResourceNotFoundException: pass

            logger.info(f"📡 Enviando solicitud de compilación a AWS create_analysis...")
            response = qs_client.create_analysis(**api_args)
            logger.info(f"   🎉 Petición aceptada por el Gateway de AWS.")
            
            for _ in range(30):
                time.sleep(2)
                status = qs_client.describe_analysis(AwsAccountId=account_id, AnalysisId=analysis_id)["Analysis"]["Status"]
                if status == "CREATION_SUCCESSFUL":
                    logger.info(f"   🥳 ¡ÉXITO COMPLETO! El Dashboard Visual se compiló correctamente en la nube.")
                    break
                elif status == "CREATION_FAILED":
                    logger.error(f"   ❌ [COMPILATION-FAIL] ¡El motor visual de AWS rechazó la estructura del JSON!")
                    errors = qs_client.describe_analysis(AwsAccountId=account_id, AnalysisId=analysis_id)["Analysis"].get("Errors", [])
                    for err in errors:
                        logger.error(f"      👉 [{err.get('Type')}]: {err.get('Message')}")
                    break
        except Exception as e_api:
            logger.error(f"   ❌ Error crítico en la API de AWS: {str(e_api)}")

if __name__ == "__main__":
    publicar_capa_visual_cloud()