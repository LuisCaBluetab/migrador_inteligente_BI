import os
import sys
import json
import re
import time
import uuid
from pathlib import Path
import boto3
from src.utils.logger import get_logger

logger = get_logger(__name__)

# ==========================================================
# 🔐 CONFIGURACIÓN SEGURO DE CONEXIÓN AWS
# ==========================================================
AWS_PROFILE = os.getenv("AWS_PROFILE", "258827140833_PowerUserAccess")
AWS_REGION = "us-east-1"

# 🎯 DIRECTIVA DE PRODUCCIÓN: Elimina datasets previos para forzar una compilación limpia de esquemas en AWS
RECREATE_DATASET = True

try:
    session = boto3.Session(profile_name=AWS_PROFILE, region_name=AWS_REGION)
    qs_client = session.client('quicksight')
except Exception as e:
    logger.error(f"❌ Error inicializando sesión de AWS QuickSight: {str(e)}")
    sys.exit(1)

BLUEPRINTS_DIR = Path("data/output/blueprints")
QUICKSIGHT_DIR = Path("data/output/quicksight")

def obtener_usuarios_quicksight_permisos(account_id: str) -> list:
    """
    MÓDULO DE ESCALABILIDAD EN MASA:
    Auto-descubre de forma dinámica todos los usuarios activos en la plataforma
    y les genera un bloque de permisos de Owner. Garantiza el acceso compartido.
    """
    try:
        response = qs_client.list_users(AwsAccountId=account_id, Namespace='default')
        usuarios = response.get('UserList', [])
        
        permissions_list = []
        for u in usuarios:
            principal_arn = u['Arn']
            logger.info(f"🎯 [AUTO-DISCOVERY] Habilitando acceso de Propietario a: {principal_arn}")
            permissions_list.append({
                "Principal": principal_arn,
                "Actions": [
                    "quicksight:DescribeDataSet",
                    "quicksight:DescribeDataSetPermissions",
                    "quicksight:PassDataSet",
                    "quicksight:DescribeIngestion",
                    "quicksight:ListIngestions",
                    "quicksight:UpdateDataSet",
                    "quicksight:DeleteDataSet",
                    "quicksight:CreateIngestion",
                    "quicksight:CancelIngestion",
                    "quicksight:UpdateDataSetPermissions"
                ]
            })
        return permissions_list
    except Exception as e:
        logger.warning(f"⚠️  No se pudo autodescubrir usuarios de QuickSight: {str(e)}")
        return []

def homologar_tipo_quicksight(tipo_texto: str) -> str:
    """
    Traduce el tipo de dato reportado en el Blueprint o en AWS
    al enumerador exacto que acepta la API de QuickSight:
    [STRING, INTEGER, DECIMAL, DATETIME, BIT, BOOLEAN, JSON]
    """
    if not tipo_texto:
        return "STRING"
        
    t_clean = str(tipo_texto).strip().upper()
    
    if t_clean in ["DATE", "DATETIME", "TIMESTAMP", "TIME", "TIMESTAMP WITHOUT TIME ZONE"]:
        return "DATETIME"
    elif t_clean in ["INTEGER", "INT", "BIGINT", "SMALLINT", "NUMERIC"]:
        return "INTEGER"
    elif t_clean in ["DECIMAL", "DOUBLE", "FLOAT", "REAL", "DOUBLE PRECISION"]:
        return "DECIMAL"
    elif t_clean in ["BOOLEAN", "BOOL", "BIT"]:
        return "BOOLEAN"
    else:
        return "STRING"

def publicar_blueprint_datasets(blueprint_path: Path):
    if not blueprint_path.exists():
        logger.error(f"❌ No se encontró el Blueprint en la ruta: {blueprint_path}")
        return

    logger.info(f"📖 Leyendo Master Blueprint para la publicación: '{blueprint_path.name}'")
    with open(blueprint_path, 'r', encoding='utf-8') as f:
        blueprint = json.load(f)

    infra_config_path = Path("config/aws_infrastructure.json")
    account_id = None
    mapa_datasources = {}
    default_arn = None

    if infra_config_path.exists():
        with open(infra_config_path, 'r') as f_inf:
            infra_data = json.load(f_inf)
        account_id = infra_data.get("aws_account_id")
        default_arn = infra_data.get("default_data_source_arn")
        mapa_datasources = infra_data.get("mapa_datasources_aws", {})

    if not account_id:
        logger.error("❌ Fallo crítico: No se localizó un AwsAccountId válido en 'aws_infrastructure.json'.")
        return

    permissions_payload = obtener_usuarios_quicksight_permisos(account_id)
    datasets_pool = blueprint.get("report_datasets_pool", {})
    logger.info(f"📥 Se detectaron {len(datasets_pool)} datasets en el pool semántico para desplegar.")

    for ds_id, ds_meta in datasets_pool.items():
        payload_sugerido = ds_meta.get("suggested_quicksight_payload", {})
        if not payload_sugerido:
            continue

        dataset_id_qs = f"ds-{ds_id.lower()}"
        base_name = payload_sugerido.get("Name", f"Dataset Migrado - {ds_id}")
        dataset_name_qs = f"{base_name}"

        physical_table_map = payload_sugerido.get("PhysicalTableMap", {})
        logical_table_map = payload_sugerido.get("LogicalTableMap", {})

        db_instance_key = ds_meta.get("mstr_db_instance")
        
        if not db_instance_key:
            db_instance_key = list(mapa_datasources.keys())[0] if mapa_datasources else "athena-data-catalog"

        infra_meta = mapa_datasources.get(db_instance_key, {})
        # 🚀 LUIS FIX: Extraer de forma dinámica el esquema (source_schema o ns) para evitar el "default"
        bp_schema = ds_meta.get("source_info", {}).get("source_schema")
        if not bp_schema or bp_schema.lower() == "unknown":
            # Fallback al nodo físico crudo del blueprint si existe
            bp_schema = ds_meta.get("suggested_quicksight_payload", {}).get("PhysicalTableMap", {}).get("TablaFisicaMSTR", {}).get("RelationalTable", {}).get("Schema", "public")

        if isinstance(infra_meta, str):
            engine_type, target_arn, target_catalog, target_schema = "ATHENA", infra_meta, "AwsDataCatalog", bp_schema
        else:
            engine_type = infra_meta.get("engine_type", "ATHENA")
            target_arn = infra_meta.get("arn") or default_arn
            target_catalog = infra_meta.get("catalog", "AwsDataCatalog")
            # Prioridad máxima al esquema del Blueprint/MSTR, si no viene, usa el de la infraestructura configurada
            target_schema = infra_meta.get("schema") or bp_schema or "public"
            
        if str(target_schema).lower() == "default":
            target_schema = "public"

        logger.info(f"⚙️ [ROUTING] Dataset '{dataset_name_qs}' enrutado a motor: {engine_type} via '{db_instance_key}'")

        # ==========================================================
        # 🕵️‍♂️ RESOLUCIÓN AUTOMÁTICA DE TABLA POR MÁXIMA INTERSECCIÓN
        # ==========================================================
        available_tables = infra_meta.get("available_tables", {})
        target_table_key = None
        
        mstr_table_name = ds_meta.get("source_info", {}).get("source_table", "").strip().lower()
        
        for t_key in available_tables.keys():
            if t_key.lower() == mstr_table_name or mstr_table_name in t_key.lower() or t_key.lower() in mstr_table_name:
                target_table_key = t_key
                break
                
        if not target_table_key and available_tables:
            for key, table_config in physical_table_map.items():
                source_node = table_config.get("CustomSql") or table_config.get("RelationalTable") or {}
                raw_cols_names = {str(col.get("Name", "")).strip().lower() for col in source_node.get("Columns", []) or source_node.get("InputColumns", [])}
                
                max_matches = -1
                for t_key, t_cols in available_tables.items():
                    t_cols_set = {c.lower() for c in t_cols.keys()}
                    matches = len(raw_cols_names.intersection(t_cols_set))
                    if matches > max_matches:
                        max_matches = matches
                        target_table_key = t_key
                break
            logger.info(f"🕵️‍♂️ [SMART-MATCH] Resolución por intersección de columnas seleccionó la tabla del catálogo: '{target_table_key}'")

        if target_table_key and target_table_key in available_tables:
            valid_columns_catalog = available_tables[target_table_key]
            valid_columns_lower = {c.lower(): c for c in valid_columns_catalog.keys()}
            valid_columns_lower["count"] = "count"
        else:
            logger.warning(f"⚠️  [VALIDATION-WARN] No se localizó la tabla en el inventario. Se omitirá filtrado estricto.")
            valid_columns_catalog = None
            valid_columns_lower = None

        # ==========================================================
        # 🎯 TRANSFORMADOR CIEGO DE COLUMNAS (Delegado 100% al Blueprint)
        # ==========================================================
        mapa_tipos_blueprint = {}
        for field in ds_meta.get("fields", []):
            phys_name = str(field.get("physical_name", "")).strip().lower()
            d_type = str(field.get("data_type", "STRING")).strip().upper()
            if phys_name:
                mapa_tipos_blueprint[phys_name] = d_type

        for p_id, p_table in list(physical_table_map.items()):
            if "RelationalTable" in p_table:
                p_table["RelationalTable"]["DataSourceArn"] = target_arn
                p_table["RelationalTable"]["Catalog"] = target_catalog
                p_table["RelationalTable"]["Schema"] = target_schema
                
                old_columns = p_table["RelationalTable"].get("InputColumns", [])
                input_columns = []
                for col in old_columns:
                    c_name = col.get("Name")
                    c_name_clean = str(c_name).strip().lower()
                    
                    if valid_columns_lower is not None and c_name_clean not in valid_columns_lower:
                        logger.warning(f"🚫 [COLUMN-DISCARDED] La columna '{c_name}' no existe en la tabla física real de AWS. Removiendo del payload.")
                        continue
                        
                    # 🚀 TRADUCCIÓN A DICCIONARIO QUICKSIGHT
                    c_type = homologar_tipo_quicksight(mapa_tipos_blueprint.get(c_name_clean) or col.get("Type", "STRING"))
                        
                    if c_name:
                        input_columns.append({"Name": c_name, "Type": c_type})
                p_table["RelationalTable"]["InputColumns"] = input_columns

            elif "CustomSql" in p_table:
                p_table["CustomSql"]["DataSourceArn"] = target_arn
                
                old_columns = p_table["CustomSql"].get("Columns", [])
                filtered_columns = []
                for col in old_columns:
                    c_name = col.get("Name")
                    c_name_clean = str(c_name).strip().lower()
                    
                    if valid_columns_lower is not None and c_name_clean not in valid_columns_lower:
                        logger.warning(f"🚫 [COLUMN-DISCARDED] La columna '{c_name}' no existe en la tabla física real de AWS. Removiendo del payload.")
                        continue
                        
                    # 🚀 TRADUCCIÓN A DICCIONARIO QUICKSIGHT
                    col["Type"] = homologar_tipo_quicksight(mapa_tipos_blueprint.get(c_name_clean) or col.get("Type", "STRING"))
                    filtered_columns.append(col)
                p_table["CustomSql"]["Columns"] = filtered_columns

        # ==========================================================
        # 🚀 SECCIÓN PUNTUAL: CREACIÓN DE COLUMNAS CALCULADAS Y CIRCUIT BREAKER
        # ==========================================================
        logger.info(f"🔍 [DEBUG] Buscando campos calculados en el dataset {ds_id}...")
        
        campos_calculados_encontrados = []
        
        # 1. Buscar en el arreglo 'fields' (Estructura de tu MASTER_BLUEPRINT)
        for field in ds_meta.get("fields", []):
            if field.get("is_calculated"):
                logger.info(f"   💡 [DEBUG] Campo calculado encontrado en 'fields': {field.get('name')}")
                campos_calculados_encontrados.append(field)

        # 2. Buscar en 'user_derived_metrics' (Estructura alternativa)
        for m_id, m_data in ds_meta.get("user_derived_metrics", {}).items():
            if m_data.get("is_calculated_field") or m_data.get("mstr_object_type") == "CALCULATED_MEASURE":
                logger.info(f"   💡 [DEBUG] Campo calculado encontrado en 'user_derived_metrics': {m_data.get('commercial_name') or m_data.get('name')}")
                campos_calculados_encontrados.append(m_data)

        if not campos_calculados_encontrados:
            logger.warning(f"   ⚠️ [DEBUG] No se encontraron métricas calculadas para inyectar en {dataset_name_qs}.")
            
        if campos_calculados_encontrados and logical_table_map:
            qs_calculated_columns = []
            nombres_columnas_calculadas = []
            
            # 🚀 INYECCIÓN PARA BLUEPRINT VISUAL
            if "visual_metrics" not in ds_meta:
                ds_meta["visual_metrics"] = []
            
            for m_data in campos_calculados_encontrados:
                c_name = m_data.get("name") or m_data.get("commercial_name", "Metrica_Calculada")
                c_name = str(c_name).strip()
                
                expression_qs = m_data.get("formula") or m_data.get("quicksight_formula")
                
                if not expression_qs:
                    logger.warning(f"   ⚠️ [DEBUG] El campo '{c_name}' está marcado como calculado pero NO tiene fórmula. Se omitirá.")
                    continue
                    
                expression_qs = str(expression_qs).strip().replace('"', "'")
                
                # 🛡️ CIRCUIT BREAKER: Bloqueo de agregaciones (Regex Súper Robusto)
                formula_lower = expression_qs.lower()

                #"sum", "avg", "average", "count", "max", "min", "distinct_count", "median", "stdev", "stdevp", "var", "varp", "sumif", "avgif", "countif", "minif", "maxif",
                agg_functions = [
                    "percentilecont", "percentiledisc",                 
                    "sumover", "avgover", "countover", "maxover", "minover", "distinct_countover"
                ]
                regex_agg = r'(?:^|[^a-zA-Z0-9_])(?:' + '|'.join(agg_functions) + r')\s*\('
                
                if re.search(regex_agg, formula_lower):
                    logger.info(f"   ⚠️ [CIRCUIT-BREAKER] Agregación detectada en '{c_name}'. Se envía a 'visual_metrics' en el Blueprint.")
                    # Verificamos que no se duplique antes de inyectar
                    if not any(v.get("name") == c_name for v in ds_meta["visual_metrics"]):
                        ds_meta["visual_metrics"].append({
                            "mstr_id": m_data.get("mstr_id", ""),
                            "name": c_name,
                            "quicksight_formula": expression_qs,
                            "destination": "VISUAL_ANALYSIS"
                        })
                    continue
                
                logger.info(f"   📐 [MATH-ENGINE] Inyectando fórmula permitida: '{c_name}' -> '{expression_qs}'")
                
                m_id_val = m_data.get("mstr_id", str(uuid.uuid4()))
                qs_calculated_columns.append({
                    "ColumnName": c_name,
                    "ColumnId": f"calc_{str(m_id_val).lower().replace('-', '_')[:12]}",
                    "Expression": expression_qs
                })
                nombres_columnas_calculadas.append(c_name)

            if qs_calculated_columns:
                logger.info(f"   ⚙️ [DEBUG] Insertando {len(qs_calculated_columns)} columnas calculadas en logical_table_map...")
                for logical_table in logical_table_map.values():
                    transforms = logical_table.setdefault("DataTransforms", [])
                    
                    # 🚀 LUIS FIX: Prevenir COLUMN_NAME_CONFLICT eliminando operaciones previas idénticas
                    transforms_limpios = []
                    for op in transforms:
                        if "CreateColumnsOperation" not in op:
                            transforms_limpios.append(op)
                    transforms = transforms_limpios
                    
                    # 1. Crear las columnas al inicio (Asegurando que solo haya un CreateColumnsOperation)
                    transforms.insert(0, {
                        "CreateColumnsOperation": {
                            "Columns": qs_calculated_columns
                        }
                    })
                    
                    # 2. Proyectarlas al final
                    for op in transforms:
                        if "ProjectOperation" in op:
                            proyectadas_actuales = op["ProjectOperation"].get("ProjectedColumns", [])
                            for calc_name in nombres_columnas_calculadas:
                                if calc_name not in proyectadas_actuales:
                                    proyectadas_actuales.append(calc_name)
                                    logger.info(f"   ✅ [DEBUG] Proyectando exitosamente la columna: '{calc_name}'")
                            op["ProjectOperation"]["ProjectedColumns"] = proyectadas_actuales
                            
                    logical_table["DataTransforms"] = transforms
                            
            # 🚀 SOBRESCRIBIMOS EL BLUEPRINT JSON PARA GUARDAR LAS MÉTRICAS VISUALES
            if ds_meta.get("visual_metrics"):
                with open(blueprint_path, 'w', encoding='utf-8') as f:
                    json.dump(blueprint, f, indent=2, ensure_ascii=False)

        # ==========================================================

        api_args = {
            "AwsAccountId": account_id,
            "DataSetId": dataset_id_qs,
            "Name": dataset_name_qs,
            "PhysicalTableMap": physical_table_map,
            "LogicalTableMap": logical_table_map,
            "ImportMode": payload_sugerido.get("ImportMode", "DIRECT_QUERY")
        }

        if permissions_payload:
            api_args["Permissions"] = permissions_payload

        archivo_debug_dataset = QUICKSIGHT_DIR / f"{dataset_id_qs}_API_REQUEST_PAYLOAD.json"
        with open(archivo_debug_dataset, 'w', encoding='utf-8') as f_deb:
            json.dump(api_args, f_deb, indent=2, ensure_ascii=False)
        logger.info(f"📁 [QUICKSIGHT] Solicitud JSON exacta del dataset exportada a: {archivo_debug_dataset}")

        if RECREATE_DATASET:
            try:
                logger.info(f"🗑️  [CLEANUP] Eliminando Dataset previo '{dataset_id_qs}' para forzar reconstrucción limpia de esquema...")
                qs_client.delete_data_set(AwsAccountId=account_id, DataSetId=dataset_id_qs)
                time.sleep(1.2)
            except qs_client.exceptions.ResourceNotFoundException:
                pass

        logger.info(f"🚀 Desplegando en la nube: '{dataset_name_qs}' (ID: {dataset_id_qs})...")

        try:
            response = qs_client.create_data_set(**api_args)
            logger.info(f"   ✅ ¡ÉXITO! Dataset creado en QuickSight. ARN: {response.get('Arn')}\n")
        except Exception as e_api:
            logger.error(f"   ❌ Fallo en la llamada API create_data_set: {str(e_api)}\n")

def orquestar_despliegue_cloud():
    print("\n" + "="*70)
    logger.info("⚡ INICIANDO ORQUESTADOR DE PUBLICACIÓN AUTOMÁTICA HÍBRIDA EN AWS QUICKSIGHT")
    print("="*70 + "\n")

    QUICKSIGHT_DIR.mkdir(parents=True, exist_ok=True)

    if not BLUEPRINTS_DIR.exists():
        logger.error(f"❌ El directorio de blueprints '{BLUEPRINTS_DIR}' no existe.")
        return

    archivos_blueprint = list(BLUEPRINTS_DIR.glob("*_MASTER_BLUEPRINT.json"))
    if not archivos_blueprint:
        logger.warning("⚠️  No se encontraron archivos Master Blueprint para publicar.")
        return

    for bp_path in archivos_blueprint:
        try:
            publicar_blueprint_datasets(bp_path)
        except Exception as e:
            logger.error(f"💥 Error inesperado procesando {bp_path.name}: {str(e)}")

if __name__ == "__main__":
    orquestar_despliegue_cloud()