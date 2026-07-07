import os
import sys
import json
import re
import time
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

# ==========================================================
# 🧠 MOTOR DE ESCANEO POR DEMANDA VISUAL CON LINAJE DERIVADO
# ==========================================================
def descubrir_columnas_demandadas_por_layout(blueprint: dict, ds_guid: str) -> set:
    """
    🎯 VISUAL-DEMAND SCANNER CON CONCIENCIA SEMÁNTICA:
    Examina el layout jerárquico y el pool analítico de métricas derivadas para asegurar
    que las columnas relacionales base de Aurora viajen en el query SQL optimizado.
    """
    columnas_demandadas = set()
    ds_guid_upper = str(ds_guid).strip().upper()
    ds_meta = blueprint.get("report_datasets_pool", {}).get(ds_guid_upper, {})
    fields_pool = ds_meta.get("fields", [])
    
    # Capturar el catálogo de métricas lógicas calculadas inyectadas en el Blueprint
    user_derived_pool = ds_meta.get("user_derived_metrics", {})
    
    # Mapas de traducción inversa preservando el casing original de la base de datos
    mapa_name_a_phys = {}
    mapa_id_a_phys = {}
    for f in fields_pool:
        p_name = f.get("physical_name")
        m_id = f.get("mstr_id")
        c_name = f.get("name")
        if p_name and p_name != "unknown":
            p_name_clean = str(p_name).strip()  # 🔐 PRESERVACIÓN ABSOLUTA DE CASING
            if m_id: mapa_id_a_phys[str(m_id).strip().upper()] = p_name_clean
            if c_name: mapa_name_a_phys[str(c_name).strip().lower()] = p_name_clean

    chapters = blueprint.get("dossier_layout_hierarchy", {}).get("chapters", [])
    for ch in chapters:
        for page_name, visuals in ch.get("pages_structure", {}).items():
            for visual in visuals:
                if str(visual.get("dataset_id")).strip().upper() != ds_guid_upper:
                    continue
                
                # 1. Dimensiones usadas en Ejes
                for dim in visual.get("dimensions_used", []):
                    f_id_upper = str(dim.get("field_id", "")).strip().upper()
                    
                    # Si la dimensión consumida es una métrica derivada, jalamos su columna base de Aurora
                    if f_id_upper in user_derived_pool:
                        base_col = user_derived_pool[f_id_upper].get("base_physical_column")
                        if base_col and base_col != "unknown": columnas_demandadas.add(str(base_col).strip())
                    else:
                        col = dim.get("physical_column")
                        if col and col != "unknown":
                            columnas_demandadas.add(str(col).strip())
                        elif dim.get("field_id") in mapa_id_a_phys:
                            columnas_demandadas.add(mapa_id_a_phys[dim["field_id"]])

                # 2. Medidas usadas en Ejes (Gráficos y KPIs Scorecards)
                for meas in visual.get("measures_used", []):
                    v_id_upper = str(meas.get("visual_field_id", "")).strip().upper()
                    
                    # 🚀 LUIS CROSS-MAP FIX: Si la medida visual es una métrica de usuario, forzar linaje de su columna raíz
                    if v_id_upper in user_derived_pool:
                        base_col = user_derived_pool[v_id_upper].get("base_physical_column")
                        if base_col and base_col != "unknown": 
                            logger.info(f"🎯 [DEMAND-TRACE] KPI/Gráfico solicita métrica derivada '{meas.get('commercial_name')}'. Forzando inclusión de columna base: '{base_col}'")
                            columnas_demandadas.add(str(base_col).strip())
                    else:
                        orig = meas.get("migration_blueprint", {}).get("source_database_origin", {})
                        col = orig.get("physical_column_source")
                        if col and col != "unknown":
                            columnas_demandadas.add(str(col).strip())
                        elif meas.get("visual_field_id") in mapa_id_a_phys:
                            columnas_demandadas.add(mapa_id_a_phys[meas["visual_field_id"]])
                        
                # 3. Controles de Filtrado Interactivo (Selectores 111)
                if visual.get("visual_type") == "FILTER_CONTROL":
                    col = visual.get("physical_column")
                    if col and col != "unknown":
                        columnas_demandadas.add(str(col).strip())
                    elif visual.get("visual_field_id") in mapa_id_a_phys:
                        columnas_demandadas.add(mapa_id_a_phys[visual["visual_field_id"]])
                        
                # 4. Escaneo de expresiones lógicas internas de filtros
                for filt in visual.get("filters", []):
                    expr_raw = str(filt.get("expression_raw", "")).lower()
                    for comercial_name, phys_col in mapa_name_a_phys.items():
                        if comercial_name in expr_raw:
                            columnas_demandadas.add(phys_col)

    # 5. Dependencias de Métricas Calculadas Semánticas del Pool
    for f in fields_pool:
        if f.get("is_calculated") and f.get("formula"):
            formula_str = str(f.get("formula")).lower()
            p_name = f.get("physical_name")
            if p_name and str(p_name).strip() in columnas_demandadas:
                for comercial_name, phys_col in mapa_name_a_phys.items():
                    if comercial_name in formula_str:
                        logger.info(f"🧬 [METRIC-TRACE] Métrica calculada requiere columna base: '{phys_col}'")
                        columnas_demandadas.add(phys_col)

    return columnas_demandadas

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
                    "quicksight:DescribeDataSet", "quicksight:DescribeDataSetPermissions",
                    "quicksight:PassDataSet", "quicksight:DescribeIngestion",
                    "quicksight:ListIngestions", "quicksight:UpdateDataSet",
                    "quicksight:DeleteDataSet", "quicksight:CreateIngestion",
                    "quicksight:CancelIngestion", "quicksight:UpdateDataSetPermissions"
                ]
            })
        return permissions_list
    except Exception as e:
        logger.warning(f"⚠️ No se pudo auto-descubrir la lista de usuarios: {str(e)}")
    return []

def publicar_datasets_desde_blueprint_por_demanda(blueprint_path: Path):
    if not blueprint_path.exists():
        logger.error(f"❌ No se encontró el Blueprint en la ruta: {blueprint_path}")
        return

    logger.info(f"📖 [DEMAND-ENGINE] Analizando Layout Jerárquico del Blueprint: '{blueprint_path.name}'")
    with open(blueprint_path, 'r', encoding='utf-8') as f:
        blueprint = json.load(f)

    infra_config_path = Path("config/aws_infrastructure.json")
    account_id, default_arn, mapa_datasources = None, None, {}

    if infra_config_path.exists():
        with open(infra_config_path, 'r') as f_inf:
            infra_data = json.load(f_inf)
            account_id = infra_data.get("aws_account_id")
            default_arn = infra_data.get("default_data_source_arn")
            mapa_datasources = infra_data.get("mapa_datasources_aws", {})
    
    if not account_id and "infrastructure_validation_summary" in blueprint:
        account_id = blueprint["infrastructure_validation_summary"].get("target_aws_account_id")

    if not account_id:
        logger.error("❌ ERROR CRÍTICO: No se localizó el AWS Account ID.")
        return

    permissions_payload = obtener_usuarios_quicksight_permisos(account_id)
    datasets_pool = blueprint.get("report_datasets_pool", {})

    for ds_guid, ds_meta in datasets_pool.items():
        payload_sugerido = ds_meta.get("suggested_quicksight_payload")
        if not payload_sugerido:
            continue

        dataset_id_qs = f"ds-{ds_guid.lower()}"
        dataset_name_qs = payload_sugerido.get("Name")
        physical_table_map = payload_sugerido.get("PhysicalTableMap", {})
        logical_table_map = payload_sugerido.get("LogicalTableMap", {})

        # ==========================================================
        # 🪐 FILTRADO SEMÁNTICO DE COLUMNAS DEMANDADAS
        # ==========================================================
        columnas_requeridas = descubrir_columnas_demandadas_por_layout(blueprint, ds_guid)
        columnas_requeridas_lower = {c.lower() for c in columnas_requeridas}
        logger.info(f"🎯 [FILTER] Dataset '{dataset_name_qs}' proyectará solo {len(columnas_requeridas)} columnas requeridas hacia Aurora.")

        infra_resolved = ds_meta.get("resolved_infrastructure", {})
        db_instance_key = infra_resolved.get("mstr_db_instance") or ds_meta.get("mstr_db_instance") or ds_meta.get("db_instance") or "athena-data-catalog"

        infra_meta = mapa_datasources.get(db_instance_key, {})
        if isinstance(infra_meta, str):
            engine_type, target_arn, target_catalog, target_schema = "ATHENA", infra_meta, "AwsDataCatalog", "bbva_poc_migration"
        else:
            engine_type = infra_meta.get("engine_type", "ATHENA")
            target_arn = infra_meta.get("arn") or default_arn
            target_catalog = infra_meta.get("catalog", "AwsDataCatalog")
            target_schema = infra_meta.get("schema", "bbva_poc_migration")

        logger.info(f"⚙️ [ROUTING] Enrutando a motor: {engine_type} via '{db_instance_key}'")

        for key, table_config in list(physical_table_map.items()):
            source_node = table_config.get("CustomSql") or table_config.get("RelationalTable")
            if not source_node:
                continue
                
            # 🧬 Reconstrucción Quirúrgica de la Sentencia SQL Proyectada
            sql_original = source_node.get("SqlQuery", "")
            if "select *" in sql_original.lower():
                columnas_proyectadas_str = ", ".join([f'"{c}"' for c in list(columnas_requeridas)])
                source_table_real = ds_meta.get("source_info", {}).get("source_table", "unknown_table")
                source_schema_real = ds_meta.get("source_info", {}).get("source_schema", "public")
                query_optimizada = f'SELECT {columnas_proyectadas_str} FROM "{source_schema_real}"."{source_table_real}"'
                if "CustomSql" in table_config:
                    table_config["CustomSql"]["SqlQuery"] = query_optimizada
                    logger.info(f"   🎯 [SQL-REBUILD] Query optimizada de inyección generada con éxito.")

            # Filtrar la canasta de metadatos físicos removiendo campos ociosos
            if "Columns" in source_node:
                columnas_filtradas = [col for col in source_node["Columns"] if str(col.get("Name", "")).strip().lower() in columnas_requeridas_lower]
                if "count" in sql_original.lower() and not any(col.get("Name", "").lower() == "count" for col in columnas_filtradas):
                    columnas_filtradas.append({"Name": "count", "Type": "INTEGER"})
                source_node["Columns"] = columnas_filtradas
                if "CustomSql" in table_config:
                    table_config["CustomSql"]["DataSourceArn"] = target_arn

            if "InputColumns" in source_node:
                columnas_filtradas = [col for col in source_node["InputColumns"] if str(col.get("Name", "")).strip().lower() in columnas_requeridas_lower]
                source_node["InputColumns"] = columnas_filtradas
                if "RelationalTable" in table_config:
                    table_config["RelationalTable"]["DataSourceArn"] = target_arn
                    table_config["RelationalTable"]["Catalog"] = target_catalog
                    table_config["RelationalTable"]["Schema"] = target_schema

        # ==========================================================
        # 🚀 INYECTOR CORPORATIVO DE DATA TRANSFORMS (Luis Fix)
        # ==========================================================
        user_derived_pool = ds_meta.get("user_derived_metrics", {})
        if user_derived_pool and logical_table_map:
            logger.info(f"   🧬 [TRANSFORM-ENGINE] Inyectando {len(user_derived_pool)} medidas lógicas en el LogicalTableMap por demanda...")
            
            qs_calculated_columns = []
            for m_id, m_data in user_derived_pool.items():
                c_name = m_data.get("commercial_name", "Métrica Calculada")
                base_col = m_data.get("base_physical_column", "count")
                agg_type = m_data.get("derived_aggregation", "SUM").lower()
                
                if agg_type == "count": expression_qs = f"count({{ {base_col} }})"
                elif agg_type == "average": expression_qs = f"avg({{ {base_col} }})"
                elif agg_type == "min": expression_qs = f"min({{ {base_col} }})"
                elif agg_type == "max": expression_qs = f"max({{ {base_col} }})"
                else: expression_qs = f"sum({{ {base_col} }})"
                
                qs_calculated_columns.append({
                    "ColumnName": c_name,
                    "ColumnId": f"calc_{m_id.lower()[:8]}",
                    "Expression": expression_qs
                })

            for logical_table in logical_table_map.values():
                transforms = logical_table.setdefault("DataTransforms", [])
                transforms.append({
                    "CreateColumnsOperation": {
                        "Columns": qs_calculated_columns
                    }
                })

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

        archivo_debug_dataset = QUICKSIGHT_DIR / f"{dataset_id_qs}_DEMAND_API_REQUEST_PAYLOAD.json"
        with open(archivo_debug_dataset, 'w', encoding='utf-8') as f_debug:
            json.dump(api_args, f_debug, indent=2, ensure_ascii=False)
        logger.info(f"📁 [DEMAND-OUTPUT] Archivo de auditoría generado en: {archivo_debug_dataset}")

        if RECREATE_DATASET:
            try:
                logger.info(f"🗑️  [CLEANUP] Eliminando Dataset previo '{dataset_id_qs}' para forzar reconstrucción limpia de esquema...")
                qs_client.delete_data_set(AwsAccountId=account_id, DataSetId=dataset_id_qs)
                time.sleep(1.2) 
            except qs_client.exceptions.ResourceNotFoundException:
                pass

        logger.info(f"🚀 Desplegando en AWS por demanda visual: '{dataset_name_qs}'...")
        try:
            response = qs_client.create_data_set(**api_args)
            logger.info(f"   ✅ ¡ÉXITO! Dataset desplegado. ARN: {response.get('Arn')}")
        except Exception as e_api:
            logger.error(f"   ❌ Fallo en la llamada API create_data_set: {str(e_api)}")

def orquestar_despliegue_demand():
    print("\n" + "="*70)
    logger.info("⚡ INICIANDO PUBLICADOR MASIVO POR DEMANDA VISUAL (VISUAL-DRIVEN ENGINE)")
    print("="*70 + "\n")
    QUICKSIGHT_DIR.mkdir(parents=True, exist_ok=True)
    blueprints_vivos = list(BLUEPRINTS_DIR.glob("*_MASTER_BLUEPRINT.json"))
    for bp_path in blueprints_vivos:
        publicar_datasets_desde_blueprint_por_demanda(bp_path)

if __name__ == "__main__":
    orquestar_despliegue_demand()