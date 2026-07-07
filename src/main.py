import json
import uuid
import re
from pathlib import Path
from collections import defaultdict
from typing import Optional, List, Dict, Any

from src.utils.logger import get_logger
from src.parsers.mstr_parser import MicroStrategyParser
from src.parsers.visual_parser import VisualParser
from src.parsers.sql_semantic_parser import SQLSemanticParser  
from src.services.field_resolver import FieldResolver
from src.services.dataset_deployer import DatasetDeployer  
from src.services.FormulaTranslator import MstrToQuickSightTranslator

# Instanciamos el motor AST de forma global para no recargarlo en cada iteración
formula_translator = MstrToQuickSightTranslator()

logger = get_logger(__name__)

# ==========================================================
# 🛠️ CAPA DE CARGA DINÁMICA DE CONFIGURACIONES EXTERNAS
# ==========================================================
CONFIG_DIR = Path("config")

def cargar_config_externa(file_name: str) -> Dict[str, Any]:
    path = CONFIG_DIR / file_name
    if not path.exists():
        logger.error(f"❌ ARCHIVO DE CONFIGURACIÓN AUSENTE: No se encontró '{path.resolve()}'.")
        return {}
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
        # 📊 TELEMETRÍA DE DICCIONARIOS EXPLICITA PEDIDA POR LUIS
        if isinstance(data, dict) and data:
            logger.info(f"✅ [CONFIG-LOADED] El archivo '{file_name}' se cargó COMPLETO con {len(data)} llaves principales.")
        elif isinstance(data, list) and data:
            logger.info(f"✅ [CONFIG-LOADED] El archivo '{file_name}' se cargó COMPLETO con {len(data)} registros indexados.")
        else:
            logger.warning(f"⚠️ [CONFIG-EMPTY-WARN] El archivo '{file_name}' se encuentra completamente VACÍO.")
        return data

infra_config = cargar_config_externa("aws_infrastructure.json")
inventory_config = cargar_config_externa("aurora_inventory.json")
cube_config = cargar_config_externa("cube_overrides.json")

AWS_ACCOUNT_ID = infra_config.get("aws_account_id")
AWS_REGION = infra_config.get("aws_region", "us-east-1")
DEFAULT_DATA_SOURCE_ARN = infra_config.get("default_data_source_arn")
MAPA_DATASOURCES_AWS = infra_config.get("mapa_datasources_aws", {})
CUBE_OVERRIDE_MAPPINGS = cube_config

NOTE_TABLAS_DISPONIBLES_AWS = set(inventory_config.get("aurora_rds_available_tables", []))

DATASET_INPUT = Path("data/input/datasets")
VISUAL_INPUT = Path("data/input/visuals")
OUTPUT_PATH = Path("data/output")
BLUEPRINT_OUTPUT = OUTPUT_PATH / "blueprints"
BLUEPRINT_OUTPUT.mkdir(parents=True, exist_ok=True)

dataset_parser = MicroStrategyParser()
visual_parser = VisualParser()

# ==========================================================
# FUNCIONES AUXILIARES: EXTRACCIÓN EXTRA-FORENSE Y LINAJE
# ==========================================================
def encontrar_todos_los_datasets(nodo) -> Dict[str, Any]:
    """
    🎯 AGNOSTIC DATASET ESCANER: Recorre el árbol JSON de forma recursiva
    localizando cualquier bloque 'datasets' válido sin importar su nivel de anidamiento.
    """
    datasets_encontrados = {}
    if isinstance(nodo, dict):
        if "datasets" in nodo and isinstance(nodo["datasets"], dict):
            for k, v in nodo["datasets"].items():
                if isinstance(v, dict) and ("mx" in v or "att" in v or "name" in v):
                    datasets_encontrados.update(nodo["datasets"])
        for v in nodo.values():
            datasets_encontrados.update(encontrar_todos_los_datasets(v))
    elif isinstance(nodo, list):
        for item in nodo:
            datasets_encontrados.update(encontrar_todos_los_datasets(item))
    return datasets_encontrados

def tipar_columna_desde_infra_dinamico(col_fisica, table_name, global_mapa_aws):
    if not col_fisica: return "STRING"
    col_fisica = str(col_fisica).strip().lower()
    for db_info in global_mapa_aws.values():
        if isinstance(db_info, dict):
            available_tables = db_info.get("available_tables", {})
            target_t = None
            for t_k in available_tables.keys():
                if t_k.lower() == table_name.lower() or table_name.lower() in t_k.lower() or t_k.lower() in table_name.lower():
                    target_t = t_k
                    break
            
            if target_t:
                cols = {k.lower(): v for k, v in available_tables[target_t].items()}
                if col_fisica in cols:
                    t_db = str(cols[col_fisica]).upper()
                    if t_db in ["DATE", "DATETIME", "TIMESTAMP"]: return "DATETIME"
                    elif t_db in ["INTEGER", "INT", "BIGINT", "SMALLINT"]: return "INTEGER"
                    elif t_db in ["DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "REAL"]: return "DECIMAL"
                    return "STRING"
    return "STRING"

def descubrir_nombre_columna_forense(field_id: str, field_name: str, csi_log: str, raw_ds_data: dict, global_data: dict, dataset_lookup_local: dict = None) -> Optional[str]:
    if not field_id and not field_name:
        return None
    
    field_id_upper = str(field_id).strip().upper() if field_id else ""
    field_name_clean = str(field_name).strip().lower() if field_name else ""

    def buscar_cln_por_cid(nodo: Any, target_cid: str) -> Optional[str]:
        if isinstance(nodo, dict):
            if any(str(v).strip().upper() == target_cid for v in nodo.values() if isinstance(v, (str, int))):
                if "cln" in nodo: return str(nodo["cln"]).strip()
            for v in nodo.values():
                res = buscar_cln_por_cid(v, target_cid)
                if res: return res
        elif isinstance(nodo, list):
            for item in nodo:
                res = buscar_cln_por_cid(item, target_cid)
                if res: return res
        return None

    if global_data and field_id_upper:
        inner_doc = global_data.get("docModelData", global_data)
        datasets_node = encontrar_todos_los_datasets(global_data)
        for ds_key, ds_data in datasets_node.items():
            for attr in ds_data.get("att", []):
                if str(attr.get("did")).strip().upper() == field_id_upper:
                    for form in attr.get("fs", []):
                        if "f" in form and isinstance(form["f"], str):
                            formula_mstr = form["f"]
                            match_base = re.search(r'\[([^\]]+)\]', formula_mstr)
                            if match_base and dataset_lookup_local:
                                nombre_atributo_base = match_base.group(1).strip().lower()
                                logger.info(f"🧬 [DERIVED-TRACE] Atributo calculado '{field_name}' depende del atributo base: '{nombre_atributo_base}'")
                                for f_obj in dataset_lookup_local.values():
                                    if isinstance(f_obj, dict) and str(f_obj.get("name", "")).strip().lower() == nombre_atributo_base:
                                        col_real_base = f_obj.get("physical_name")
                                        if col_real_base and col_real_base != "unknown":
                                            logger.info(f"✅ [LINEAGE-SUCCESS] Linaje resuelto a columna base: '{col_real_base}'")
                                            return col_real_base

    if global_data and field_id_upper and raw_ds_data:
        inner_doc = global_data.get("docModelData", global_data)
        datasets_node = encontrar_todos_los_datasets(global_data)
        for ds_key, ds_data in datasets_node.items():
            for attr in ds_data.get("att", []):
                if str(attr.get("did")).strip().upper() == field_id_upper:
                    for form in attr.get("fs", []):
                        if "cid" in form:
                            target_cid = str(form["cid"]).strip().upper()
                            real_name = buscar_cln_por_cid(raw_ds_data, target_cid)
                            if real_name:
                                logger.info(f"🔗 [LINEAGE-MATCH] Columna relacional encontrada vía Catálogo local para '{field_name}': {real_name}")
                                return real_name

    if csi_log:
        if field_name:
            pattern_token = rf"\[{re.escape(field_name)}\]@\[([^\]]+)\]"
            match_token = re.search(pattern_token, csi_log, re.IGNORECASE)
            if match_token:
                col_csi = match_token.group(1).strip()
                if col_csi.upper() not in ["ID", "DESC"]:
                    logger.info(f"🔬 [LINEAGE-MATCH] Columna encontrada en token analítico CSI para '{field_name}': {col_csi}")
                    return col_csi

        query_plana = csi_log.replace('\n', ' ').replace('\t', ' ')
        pattern_sql = r"\"a11\"\.\"([^\"]+)\"\s+AS\s+\"([^\"]+)\""
        matches_sql = re.findall(pattern_sql, query_plana, re.IGNORECASE)
        for col_real, alias_real in matches_sql:
            if field_name_clean and (alias_real.lower() == field_name_clean.replace(" ", "_") or col_real.lower() == field_name_clean.replace(" ", "_")):
                logger.info(f"🔬 [LINEAGE-MATCH] Columna encontrada en query SQL Pass para '{field_name}': {col_real}")
                return col_real

    return None

def detectar_si_es_cubo_mstr(raw_json: dict) -> bool:
    if isinstance(raw_json, dict):
        if raw_json.get("xt") == 368:
            return True
        for v in raw_json.values():
            if detectar_si_es_cubo_mstr(v): return True
    elif isinstance(raw_json, list):
        for item in raw_json:
            if detectar_si_es_cubo_mstr(item): return True
    return False

def extraer_tabla_y_esquema_de_cubo(raw_json: dict) -> tuple:
    if isinstance(raw_json, dict):
        if "srce" in raw_json and isinstance(raw_json["srce"], dict):
            s = raw_json["srce"]
            t = s.get("tbn") or s.get("tbal")
            ns = s.get("ns") or "public"
            if t and t != "unknown_table":
                return str(t).strip().lower(), str(ns).strip().lower()
        if "tbn" in raw_json or "tbal" in raw_json:
            t = raw_json.get("tbn") or raw_json.get("tbal")
            ns = raw_json.get("ns") or "public"
            if t and t != "unknown_table":
                return str(t).strip().lower(), str(ns).strip().lower()
        for v in raw_json.values():
            t, ns = extraer_tabla_y_esquema_de_cubo(v)
            if t: return t, ns
    elif isinstance(raw_json, list):
        for item in raw_json:
            t, ns = extraer_tabla_y_esquema_de_cubo(item)
            if t: return t, ns
    return None, None

def extraer_mapa_gsi_desde_data(nodo) -> Dict[str, Dict[str, Any]]:
    mapa = {}
    if isinstance(nodo, dict):
        if "k" in nodo and "gsi" in nodo:
            mapa[str(nodo["k"]).strip().upper()] = nodo["gsi"]
        for v in nodo.values():
            mapa.update(extraer_mapa_gsi_desde_data(v))
    elif isinstance(nodo, list):
        for item in nodo:
            mapa.update(extraer_mapa_gsi_desde_data(item))
    return mapa

def extraer_mapa_vftext_desde_data(nodo) -> Dict[str, str]:
    mapa = {}
    if isinstance(nodo, dict):
        if "k" in nodo and "vftext" in nodo and isinstance(nodo["vftext"], str):
            mapa[str(nodo["k"]).strip().upper()] = nodo["vftext"]
        if "units" in nodo and isinstance(nodo["units"], dict):
            for unit_id, unit_data in nodo["units"].items():
                if isinstance(unit_data, dict) and "vftext" in unit_data and isinstance(unit_data["vftext"], str):
                    mapa[str(unit_id).strip().upper()] = unit_data["vftext"]
        for v in nodo.values():
            mapa.update(extraer_mapa_vftext_desde_data(v))
    elif isinstance(nodo, list):
        for item in nodo:
            mapa.update(extraer_mapa_vftext_desde_data(item))
    return mapa

def buscar_valor_por_clave(nodo, target_key: str) -> Optional[str]:
    if isinstance(nodo, dict):
        if str(nodo.get("k")).strip().upper() == str(target_key).strip().upper() and "v" in nodo:
            return nodo.get("v")
        for v in nodo.values():
            res = buscar_valor_por_clave(v, target_key)
            if res: return res
    elif isinstance(nodo, list):
        for item in nodo:
            res = buscar_valor_por_clave(item, target_key)
            if res: return res
    return None

def extraer_nombre_tabla_de_sql(sql_text: str) -> Optional[str]:
    if not sql_text: 
        return None
        
    # 1. Limpieza inicial de saltos de línea y tabulaciones
    clean_sql = sql_text.replace('\n', ' ').replace('\t', ' ').replace('"', '').replace("'", "")
    
    # 2. Remover subconsultas internas entre paréntesis (...) para evitar falsos FROMs
    # Esto elimina "(select MAX(cutoff_date) from public.t_engi_kpis_ivr_call)" antes de evaluar el FROM principal
    clean_sql = re.sub(r'\([^)]*\)', '', clean_sql)
    
    # 3. Buscar el patrón FROM
    match = re.search(r"FROM\s+([^\s;)]+)", clean_sql, re.IGNORECASE)
    if match:
        full_table = match.group(1).strip()
        
        # 4. Sanación de caracteres de escape por si acaso
        full_table = full_table.replace(')', '').replace('(', '').strip()
        
        # 5. Si viene con el esquema (ej: public.tabla), nos quedamos solo con la tabla
        if '.' in full_table:
            return full_table.split('.')[-1]
        return full_table
        
    return None

def extraer_json_de_html(text: str) -> Optional[str]:
    idx = text.find("docModelData:")
    if idx == -1:
        return None
    start_brace = text.find("{", idx)
    if start_brace == -1:
        return None
    
    count = 0
    in_string = False
    escape = False
    
    for i in range(start_brace, len(text)):
        char = text[i]
        if escape:
            escape = False
            continue
        if char == '\\':
            escape = True
            continue
        if char == '"':
            in_string = not in_string
            continue
        if not in_string:
            if char == '{':
                count += 1
            elif char == '}':
                count -= 1
                if count == 0:
                    return text[start_brace:i+1]
    return None

def encontrar_metadata_campo(field_id: str, field_name: str, lookup_dict: dict, dataset_fields: list, local_metrics: dict) -> Dict[str, Any]:
    resultado = {"physical_name": "unknown", "type": "UNKNOWN"}
    if not field_id and not field_name:
        return resultado

    keys_to_try = []
    if field_id:
        fid_clean = str(field_id).strip()
        keys_to_try.extend([fid_clean, fid_clean.upper(), fid_clean.lower()])

    for k in keys_to_try:
        if k in lookup_dict:
            info = lookup_dict[k]
            if isinstance(info, dict):
                resultado["physical_name"] = info.get("physical_name") or info.get("physical_column") or "unknown"
                resultado["type"] = info.get("type") or "UNKNOWN"
            else:
                resultado["physical_name"] = getattr(info, "physical_name", None) or getattr(info, "physical_column", "unknown")
                resultado["type"] = getattr(info, "type", "UNKNOWN")
            if resultado["physical_name"] != "unknown":
                return resultado

    for k in keys_to_try:
        if k in local_metrics:
            m_info = local_metrics[k]
            nombre_maestro = m_info.get("name") if isinstance(m_info, dict) else getattr(m_info, "name", "")
            if nombre_maestro:
                for f in dataset_fields:
                    if f.get("name", "").lower() == nombre_maestro.lower():
                        resultado["physical_name"] = f.get("physical_name", "unknown")
                        resultado["type"] = "MEASURE"
                        return resultado

    if field_name:
        fn_lower = str(field_name).lower()
        for f in dataset_fields:
            if f.get("name", "").lower() == fn_lower or f.get("physical_name", "").lower() == fn_lower:
                resultado["physical_name"] = f.get("physical_name", "unknown")
                resultado["type"] = f.get("type", "UNKNOWN")
                return resultado

    return resultado

def buscar_db_instance_en_json(nodo) -> Optional[str]:
    if isinstance(nodo, dict):
        if "csi" in nodo and isinstance(nodo["csi"], str):
            match = re.search(r"DB Instance:\s+([^\s\n\t\\]+)", nodo["csi"])
            if match: return match.group(1)
        for v in nodo.values():
            res = buscar_db_instance_en_json(v)
            if res: return res
    elif isinstance(nodo, list):
        for item in nodo:
            res = buscar_db_instance_en_json(item)
            if res: return res
    return None

def descubrir_nombre_tabla_origen(mstr_raw_dataset: dict) -> str:
    try:
        datap_list = mstr_raw_dataset.get("datap")
        if not datap_list and "btb" in mstr_raw_dataset and isinstance(mstr_raw_dataset["btb"], list) and mstr_raw_dataset["btb"]:
            datap_list = mstr_raw_dataset["btb"][0].get("datap")
        if datap_list: return datap_list[0].get("tbn") or datap_list[0].get("tbal") or "unknown_table"
    except Exception: pass
    return "unknown_table"

def extraer_csi_por_dataset(visual_paths: list, target_dataset_id: str) -> str:
    log_filtrado = ""
    target_id_upper = str(target_dataset_id).strip().upper()
    def buscar_nodos(nodo, context_dataset_id=None):
        nonlocal log_filtrado
        if isinstance(nodo, dict):
            current_ds_id = nodo.get("datasetId") or nodo.get("ctid") or context_dataset_id
            current_ds_upper = str(current_ds_id).strip().upper() if current_ds_id else ""
            if "csi" in nodo and isinstance(nodo["csi"], str):
                if current_ds_upper == target_id_upper: log_filtrado += "\n" + nodo["csi"]
            for v in nodo.values(): buscar_nodos(v, current_ds_id)
        elif isinstance(nodo, list):
            for item in nodo:
                buscar_nodos(item, context_dataset_id)
    for path in visual_paths:
        try:
            with open(path, 'r', encoding='utf-8') as f: buscar_nodos(json.load(f))
        except Exception: pass
    return log_filtrado

# ==========================================================
# EXECUTION PIPELINE
# ==========================================================
raw_visual_candidates = list(VISUAL_INPUT.glob("*.json")) + list(VISUAL_INPUT.glob("*.html"))
dataset_files = list(DATASET_INPUT.glob("*.json"))

logger.info(f"🚀 Iniciando Motor de Migración Unificado: {len(raw_visual_candidates)} maquetas candidatas y {len(dataset_files)} datasets.")

temp_files_created = []
visual_files = []

for file_path in raw_visual_candidates:
    if file_path.suffix.lower() in ['.html', '.htm']:
        try:
            logger.info(f"🔍 [HTML] Extrayendo metadatos de maqueta: '{file_path.name}'")
            with open(file_path, 'r', encoding='utf-8') as f_html:
                html_content = f_html.read()
            
            extracted_json_string = extraer_json_de_html(html_content)
            if extracted_json_string:
                def pure_json_sanitize(text: str) -> str:
                    def replace_slash(match):
                        full_match = match.group(0)
                        if re.match(r'^\\(?:["\\/bfnrt]|u[0-9A-Fa-f]{4})$', full_match):
                            return full_match
                        return '\\\\' + full_match[1:]
                    return re.sub(r'\\u.{0,4}|\\.', replace_slash, text)

                extracted_json_string = pure_json_sanitize(extracted_json_string)
                validated_dict = json.loads(extracted_json_string)
                validated_dict["__mstr_provenance__"] = "DOCUMENT_RSD"
                
                temp_json_path = VISUAL_INPUT / f"__volatile_tmp_{file_path.stem}.json"
                with open(temp_json_path, 'w', encoding='utf-8') as f_tmp:
                    json.dump(validated_dict, f_tmp, indent=2, ensure_ascii=False)
                
                visual_files.append(temp_json_path)
                temp_files_created.append(temp_json_path)
            else:
                logger.error(f"❌ Variable docModelData ausente en {file_path.name}.")
        except Exception as e:
            logger.error(f"❌ Fallo extraído del HTML {file_path.name}: {str(e)}")
    else:
        visual_files.append(file_path)

visual_bundles = defaultdict(list)
for json_file in visual_files:
    try:
        with open(json_file, 'r', encoding='utf-8') as f:
            schema = json.load(f)
            if schema:
                logger.info(f"✅ [LAYOUT-LOADED] Estructura visual '{json_file.name}' cargada COMPLETA.")
            else:
                logger.warning(f"⚠️ [LAYOUT-WARN] Archivo visual '{json_file.name}' cargado VACÍO.")
            report_oid = schema.get('oid') or schema.get('docModelData', {}).get('oid')
            if report_oid: 
                visual_bundles[report_oid].append(json_file)
    except Exception as e: 
        logger.error(f"Error indexando {json_file.name}: {str(e)}")

for actual_report_oid, file_list in visual_bundles.items():
    try:
        with open(file_list[0], 'r', encoding='utf-8') as f:
            global_data = json.load(f)
            inner_ref = global_data.get("docModelData", global_data)
            report_name = inner_ref.get("n", "Reporte").replace(" ", "_")
            layouts_pool = inner_ref.get("defn", {}).get("layouts", [])

        es_documento_por_origen = global_data.get("__mstr_provenance__") == "DOCUMENT_RSD" or inner_ref.get("__mstr_provenance__") == "DOCUMENT_RSD"
        
        tiene_secciones_fijas = False
        for layout in layouts_pool:
            if any(key in layout for key in ["sec", "sections", "controls"]):
                tiene_secciones_fijas = True
                break

        if es_documento_por_origen or tiene_secciones_fijas:
            mstr_object_type = "DOCUMENT"
        else:
            mstr_object_type = "DOSSIER"
        
        logger.info(f"======================================================================")
        logger.info(f"🏗️  Procesando Objeto [{mstr_object_type}]: {report_name} (Oid: {actual_report_oid})")

        layout_titles_map = {layout.get("k"): layout.get("title", f"Capítulo_{layout.get('k')}") for layout in layouts_pool}
        
        #Tomar la instancia por defecto del archivo de infraestructura
        default_db_key = infra_config.get("default_db_instance")
        
        # Si no hay una explícita, tomamos la primera instancia disponible en el mapa de bases de datos
        if not default_db_key and MAPA_DATASOURCES_AWS:
            default_db_key = list(MAPA_DATASOURCES_AWS.keys())[0]
            
        global_db_instance = buscar_db_instance_en_json(global_data) or default_db_key

        report_datasets_pool = {}
        tablas_requeridas_por_el_reporte = set()
        dataset_lookup_local = {}
        novedades_cubos_alertas = {}
        mapeo_instancias_por_dataset = {}
        
        mapa_dataset_a_tabla_fisica = {}
        gsi_global_pool = {} 
        vftext_global_pool = {} 
        
        capitulos_indexados_blueprint = {}
        unit_to_layout_map = {}
        mapa_id_paginas = {}
        
        raw_ds_data_cache = {}

        dataset_ids_en_reporte = set()
        for single_file in file_list:
            try:
                file_visuals, _ = visual_parser.extract_visuals([single_file])
                for v in file_visuals:
                    if v.dataset_id: dataset_ids_en_reporte.add(str(v.dataset_id).strip().upper())
            except Exception: pass

        for single_file in file_list:
            with open(single_file, 'r', encoding='utf-8') as f_lay:
                file_schema_tmp = json.load(f_lay)
                gsi_global_pool.update(extraer_mapa_gsi_desde_data(file_schema_tmp))
                vftext_global_pool.update(extraer_mapa_vftext_desde_data(file_schema_tmp)) 
                
                file_inner = file_schema_tmp.get("docModelData", file_schema_tmp)
                layout_key = file_inner.get("currlaykey", "DEFAULT_LAYOUT")
                layout_title = layout_titles_map.get(layout_key, f"Capítulo_{layout_key}")
                
                for ch in file_inner.get("toc", {}).get("chapters", []):
                    for pg in ch.get("pages", []):
                        p_oid = pg.get("oid")
                        p_name = pg.get("n")
                        if p_oid: mapa_id_paginas[str(p_oid).strip().upper()] = p_name

            if layout_key not in capitulos_indexados_blueprint:
                capitulos_indexados_blueprint[layout_key] = {
                    "chapter_key": layout_key,
                    "chapter_name": layout_title,
                    "pages_structure": defaultdict(list)
                }

            for layout in file_inner.get("defn", {}).get("layouts", []):
                l_k = layout.get("k", layout_key)
                if l_k not in capitulos_indexados_blueprint:
                    capitulos_indexados_blueprint[l_k] = {
                        "chapter_key": l_k,
                        "chapter_name": layout_titles_map.get(l_k, f"Capítulo_{l_k}"),
                        "pages_structure": defaultdict(list)
                    }
                for u_k in layout.get("units", {}).keys():
                    unit_to_layout_map[str(u_k).strip().upper()] = l_k

        # ==========================================================
        # 🪐 RESOLUCIÓN DE DATASETS: BIFURCACIÓN JERÁRQUICA TOTAL ABSOLUTA
        # ==========================================================
        for ds_file in dataset_files:
            try:
                with open(ds_file, 'r', encoding='utf-8') as f_ds:
                    raw_ds_data = json.load(f_ds)
                    if raw_ds_data:
                        logger.info(f"✅ [DATASET-LOADED] Archivo relacional de origen '{ds_file.name}' cargado COMPLETO.")
                    else:
                        logger.warning(f"⚠️ [DATASET-WARN] Archivo de datos '{ds_file.name}' se cargó VACÍO.")
                        
                    mstr_ds_guid = raw_ds_data["btb"][0].get("oi", {}).get("did", "") if "btb" in raw_ds_data else ""
                    mstr_ds_guid_upper = str(mstr_ds_guid).strip().upper()

                    if mstr_ds_guid_upper not in dataset_ids_en_reporte: 
                        continue

                    raw_ds_data_cache[mstr_ds_guid_upper] = raw_ds_data

                    dataset_objeto = dataset_parser.extract_dataset(ds_file)
                    es_cubo_en_memoria = detectar_si_es_cubo_mstr(raw_ds_data)
                    
                    if es_cubo_en_memoria:
                        dataset_objeto.source_info.type = "INTELLIGENT_CUBE"
                        tabla_meta, esquema_meta = extraer_tabla_y_esquema_de_cubo(raw_ds_data)
                        tabla_physica_origen = tabla_meta if (tabla_meta and tabla_meta != "unknown_table") else "unknown_table"
                        esquema_origen = esquema_meta or "public"
                        
                        dataset_objeto.source_info.raw_sql = f"SELECT * FROM {esquema_origen}.{tabla_physica_origen}"
                        dataset_objeto.source_info.sql_generation_required = False
                        
                        override_data = CUBE_OVERRIDE_MAPPINGS.get(mstr_ds_guid_upper)
                        if override_data:
                            tabla_physica_origen = override_data["verified_source_table"]
                            dataset_objeto.source_info.raw_sql = override_data["verified_custom_sql"]
                    else:
                        dataset_objeto.source_info.type = "SQL_DIRECT"
                        tabla_desde_query = extraer_nombre_tabla_de_sql(dataset_objeto.source_info.raw_sql)
                        tabla_physica_origen = tabla_desde_query or "unknown_table"
                        
                        esquema_origen = "public"
                        if dataset_objeto.source_info.raw_sql:
                            clean_sql = dataset_objeto.source_info.raw_sql.replace('\n', ' ').replace('\t', ' ').replace('"', '').replace("'", "").strip()
                            match_schema = re.search(r"FROM\s+([^\s;]+)", clean_sql, re.IGNORECASE)
                            if match_schema:
                                parts = match_schema.group(1).split(".")
                                if len(parts) > 1:
                                    esquema_origen = parts[-2].strip().lower()

                    dataset_objeto.source_info.source_table = tabla_physica_origen
                    dataset_objeto.source_info.source_schema = esquema_origen

                    if tabla_physica_origen != "unknown_table": 
                        tablas_requeridas_por_el_reporte.add(tabla_physica_origen)
                    
                    mapa_dataset_a_tabla_fisica[mstr_ds_guid_upper] = tabla_physica_origen

                    csi_log_deducido = extraer_csi_por_dataset(file_list, mstr_ds_guid_upper)
                    match_db_inst = re.search(r"DB Instance:\s+([^\s\n\t\\]+)", csi_log_deducido)
                    db_instance_dataset = match_db_inst.group(1) if match_db_inst else global_db_instance
                    
                    # 🪐 RESOLUCIÓN ESCALAR DE INFRAESTRUCTURA (Luis Fix)
                    infra_meta = MAPA_DATASOURCES_AWS.get(db_instance_dataset, DEFAULT_DATA_SOURCE_ARN)
                    if isinstance(infra_meta, dict):
                        aws_data_source_arn = infra_meta.get("arn") or DEFAULT_DATA_SOURCE_ARN
                    else:
                        aws_data_source_arn = infra_meta or DEFAULT_DATA_SOURCE_ARN
                    
                    mapeo_instancias_por_dataset[mstr_ds_guid_upper] = {
                        "mstr_db_instance": db_instance_dataset,
                        "resolved_quicksight_datasource_arn": aws_data_source_arn
                    }

                    # 🔥 INTERCEPTOR CORPORATIVO DE MARCO RELACIONAL MULTI-LLAVE (Luis Fix definitivo)
                    lookup = FieldResolver.build_lookup(dataset_objeto)
                    
                    # 🔍 EXTRA-INSPECCIÓN DE MÉTRICAS ANIDADAS (Luis Deep Nesting Fix)
                    # Rescata métricas analíticas ocultas en la subruta del mapa que el parser estándar ignora
                    try:
                        datap_list = raw_ds_data.get("datap", [])
                        if datap_list and isinstance(datap_list, list):
                            mtmps_list = datap_list[0].get("maps", {}).get("mtmps", [])
                            for m_item in mtmps_list:
                                m_id = m_item.get("mtid")
                                m_name = m_item.get("mtn")
                                p_col = m_item.get("col", {}).get("oi", {}).get("def", {}).get("cln")
                                
                                if m_id and m_name and p_col:
                                    m_id_upper = str(m_id).strip().upper()
                                    if m_id_upper not in lookup:
                                        lookup[m_id_upper] = {
                                            "mstr_id": m_id_upper,
                                            "type": "MEASURE",
                                            "name": m_name,
                                            "physical_name": p_col,
                                            "data_type": "NUMBER",
                                            "formula": None,
                                            "is_calculated": False
                                        }
                    except Exception as e_deep:
                        logger.warning(f"⚠️ No se pudieron indexar las métricas de la subcapa profunda: {str(e_deep)}")

                    for k, v in lookup.items():
                        # 1. Conservar indexación estándar por GUID corporativo
                        dataset_lookup_local[k.lower()] = v
                        dataset_lookup_local[k.upper()] = v
                        
                        # 2. Inyección Polimórfica: Habilitar búsquedas por nombres comerciales y físicos
                        c_name = v.get("name") if isinstance(v, dict) else getattr(v, "name", None)
                        p_name = v.get("physical_name") if isinstance(v, dict) else getattr(v, "physical_name", None)
                        
                        if c_name:
                            dataset_lookup_local[str(c_name).strip().lower()] = v
                        if p_name:
                            dataset_lookup_local[str(p_name).strip().lower()] = v

                    if lookup:
                        logger.info(f"✅ [LOOKUP-HYDRATED] Catálogo local para '{mstr_ds_guid_upper}' cargado con {len(lookup)} equivalencias físicas multi-llave.")
                    else:
                        logger.warning(f"⚠️ [LOOKUP-EMPTY] Catálogo local para '{mstr_ds_guid_upper}' se generó VACÍO.")

                    qs_ds_id = f"ds-{mstr_ds_guid_upper.lower()}"
                    # 🛡️ FILTRO ESTRICTO DE INFRAESTRUCTURA Y TIPADO (LUIS FIX)
                    # ==========================================================
                    available_tables = infra_meta.get("available_tables", {})
                    target_table_key = None
                    for t_key in available_tables.keys():
                        if t_key.lower() == tabla_physica_origen.lower() or tabla_physica_origen.lower() in t_key.lower() or t_key.lower() in tabla_physica_origen.lower():
                            target_table_key = t_key
                            break
                            
                    valid_infra_columns = None
                    if target_table_key and target_table_key in available_tables:
                        valid_infra_columns = {k.lower(): v for k, v in available_tables[target_table_key].items()}
                    
                    filtered_fields = []
                    if valid_infra_columns:
                        for f_obj in dataset_objeto.fields:
                            p_name = str(f_obj.physical_name).strip().lower() if f_obj.physical_name else None
                            
                            # Validar si existe en la base de datos de AWS
                            if p_name and p_name in valid_infra_columns:
                                # ¡Lo encontró! Le inyectamos el tipo de dato de la DB
                                t_db = str(valid_infra_columns[p_name]).upper()
                                if t_db in ["DATE", "DATETIME", "TIMESTAMP"]:
                                    f_obj.data_type = "DATETIME"
                                elif t_db in ["INTEGER", "INT", "BIGINT"]:
                                    f_obj.data_type = "INTEGER"
                                elif t_db in ["DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "REAL"]:
                                    f_obj.data_type = "DECIMAL"
                                else:
                                    f_obj.data_type = "STRING"
                                filtered_fields.append(f_obj)
                            elif f_obj.is_calculated:
                                # Campos puramente calculados se preservan para la capa semántica
                                filtered_fields.append(f_obj)
                            else:
                                logger.warning(f"🚫 [INFRA-DROP] Columna '{p_name}' descartada del dataset '{mstr_ds_guid_upper}' por no existir en el inventario de AWS.")
                                
                        dataset_objeto.fields = filtered_fields
                    else:
                        logger.warning(f"⚠️ [INFRA-WARN] No se encontró la tabla '{tabla_physica_origen}' en aws_infrastructure.json. Se omite filtrado estricto.")

                    qs_payload = DatasetDeployer.convert_to_quicksight_payload(dataset=dataset_objeto, account_id=AWS_ACCOUNT_ID, data_source_arn=aws_data_source_arn, dataset_id=qs_ds_id)
                    if es_cubo_en_memoria: 
                        qs_payload["ImportMode"] = "SPICE"

                    reglas_agregacion_sql = SQLSemanticParser.extract_aggregation_rules(csi_log_deducido)

                    # ==========================================================
                    # ==========================================================
                    # 🛡️ FILTRO ESTRICTO DE INFRAESTRUCTURA Y TIPADO (LUIS FIX CON LOGS)
                    # ==========================================================
                    logger.info(f"🔎 [DEBUG-TIPADO] Iniciando validación para dataset '{mstr_ds_guid_upper}' - Tabla Origen: '{tabla_physica_origen}'")
                    available_tables = infra_meta.get("available_tables", {})
                    logger.info(f"🔎 [DEBUG-TIPADO] Tablas disponibles en infraestructura: {list(available_tables.keys())}")
                    
                    target_table_key = None
                    for t_key in available_tables.keys():
                        if t_key.lower() == tabla_physica_origen.lower() or tabla_physica_origen.lower() in t_key.lower() or t_key.lower() in tabla_physica_origen.lower():
                            target_table_key = t_key
                            logger.info(f"🔎 [DEBUG-TIPADO] ¡Match de tabla encontrado! '{tabla_physica_origen}' asimilada a '{target_table_key}'")
                            break
                            
                    valid_infra_columns = None
                    if target_table_key and target_table_key in available_tables:
                        valid_infra_columns = {k.lower(): v for k, v in available_tables[target_table_key].items()}
                        logger.info(f"🔎 [DEBUG-TIPADO] Columnas cargadas desde infraestructura para '{target_table_key}': {valid_infra_columns}")
                    else:
                        logger.warning(f"🔎 [DEBUG-TIPADO] No se pudo hacer match de la tabla '{tabla_physica_origen}' con la infraestructura.")
                    
                    filtered_fields = []
                    if valid_infra_columns:
                        logger.info(f"🔎 [DEBUG-TIPADO] Iniciando iteración de {len(dataset_objeto.fields)} campos (fields) extraídos de MSTR...")
                        for f_obj in dataset_objeto.fields:
                            p_name = str(f_obj.physical_name).strip().lower() if f_obj.physical_name else None
                            logger.info(f"🔎 [DEBUG-TIPADO] Evaluando campo MSTR: nombre_fisico='{p_name}', tipo_actual='{f_obj.data_type}', es_calculado={f_obj.is_calculated}")
                            
                            # Validar si existe en la base de datos de AWS
                            if p_name and p_name in valid_infra_columns:
                                t_db = str(valid_infra_columns[p_name]).upper()
                                tipo_anterior = f_obj.data_type
                                logger.info(f"🔎 [DEBUG-TIPADO] 🟢 MATCH DE COLUMNA: '{p_name}' encontrada en DB. Tipo en DB: '{t_db}'")
                                
                                # ¡Lo encontró! Le inyectamos el tipo de dato de la DB
                                if t_db in ["DATE", "DATETIME", "TIMESTAMP"]:
                                    f_obj.data_type = "DATETIME"    
                                elif t_db in ["INTEGER", "INT", "BIGINT"]:
                                    f_obj.data_type = "INTEGER"
                                elif t_db in ["DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "REAL"]:
                                    f_obj.data_type = "DECIMAL"
                                else:
                                    f_obj.data_type = "STRING"
                                    
                                logger.info(f"🔎 [DEBUG-TIPADO] 🔄 TIPO ACTUALIZADO: '{p_name}' pasó de '{tipo_anterior}' a '{f_obj.data_type}'")
                                filtered_fields.append(f_obj)
                            elif f_obj.is_calculated:
                                logger.info(f"🔎 [DEBUG-TIPADO] 🟡 PASA (CALCULADO): '{p_name}' no está en DB pero es un campo calculado.")
                                filtered_fields.append(f_obj)
                            else:
                                logger.warning(f"🔎 [DEBUG-TIPADO] 🚫 [INFRA-DROP] Columna '{p_name}' descartada por no existir en el inventario.")
                                
                        dataset_objeto.fields = filtered_fields
                        logger.info(f"🔎 [DEBUG-TIPADO] Finalizada actualización de campos. Total preservados: {len(filtered_fields)}")
                    else:
                        logger.warning(f"⚠️ [INFRA-WARN] No se encontró la tabla '{tabla_physica_origen}' en aws_infrastructure.json. Se omite filtrado estricto.")

                    report_report_dataset_pool = dataset_objeto.model_dump()
                    report_report_dataset_pool["sql_semantic_layer"] = reglas_agregacion_sql
                    report_report_dataset_pool["suggested_quicksight_payload"] = qs_payload
                    report_report_dataset_pool["is_mstr_cube"] = es_cubo_en_memoria
                    report_report_dataset_pool["resolved_infrastructure"] = mapeo_instancias_por_dataset[mstr_ds_guid_upper]
                    
                    report_datasets_pool[mstr_ds_guid_upper] = report_report_dataset_pool
            except Exception as e: 
                logger.error(f"Error en dataset {ds_file.name}: {str(e)}")

        # ==========================================================
        # 🛡️ PASO 1: MOTOR DE ESCANEO ANALÍTICO DE MÉTRICAS DERIVADAS
        # ==========================================================
        # =========================================================================
        # 🛡️ FASE A: TABLA DE SÍMBOLOS GLOBAL INDEXADA POR GUID (Semantic AST)
        # =========================================================================
        global_symbol_table = {}
        datasets_root = encontrar_todos_los_datasets(global_data)
        
        for ds_id_key, ds_content in datasets_root.items():
            
            # 1. Indexar Atributos (Físicos y Derivados)
            att_array = ds_content.get("atts", []) if ds_content.get("atts") else ds_content.get("att", [])
            for att_obj in att_array:
                guid = str(att_obj.get("did") or att_obj.get("id", "")).strip().upper()
                if guid:
                    is_derived = att_obj.get("da", False)
                    raw_f = att_obj.get("fs", [{}])[0].get("f") if att_obj.get("fs") else None
                    
                    global_symbol_table[guid] = {
                        "mstr_id": guid,
                        "type": "DIMENSION",
                        "name": str(att_obj.get("n", "unknown")).strip(),
                        "is_derived": is_derived,
                        "raw_formula": raw_f,
                        "quicksight_formula": None,
                        "dependencies_guids": [],
                        "is_aggregated": False
                    }

            # 2. Indexar Métricas (Simples y Derivadas)
            for mx_obj in ds_content.get("mx", []):
                guid = str(mx_obj.get("did") or mx_obj.get("mtid") or mx_obj.get("id", "")).strip().upper()
                if guid:
                    is_derived = mx_obj.get("um") in [True, 1, "1", "true", "True"]
                    
                    global_symbol_table[guid] = {
                        "mstr_id": guid,
                        "type": "MEASURE",
                        "name": str(mx_obj.get("n") or mx_obj.get("mtn", "unknown")).strip(),
                        "is_derived": is_derived,
                        "raw_formula": mx_obj.get("f", None),
                        "quicksight_formula": None,
                        "dependencies_guids": [],
                        "is_aggregated": False
                    }

        # 3. Fallback: Si el cubo no tenía el 'physical_name', usamos el que cruzamos con AWS
        for guid, data in global_symbol_table.items():
            if not data.get("physical_name"):
                info = dataset_lookup_local.get(guid) or dataset_lookup_local.get(data["name"].lower())
                if info:
                    data["physical_name"] = info.get("physical_name", data["name"])

        # =========================================================================
        # 🛡️ FASE B: COMPILACIÓN TOPOLÓGICA DE FÓRMULAS
        # =========================================================================
        for ds_id_key, ds_content in datasets_root.items():
            ds_id_key_upper = str(ds_id_key).strip().upper()
            
            # 🚀 LUIS FIX: Prevenir el "Agujero Negro" de Python.
            # Aseguramos de que el dataset existe físicamente en el pool y tiene su lista de fields.
            if ds_id_key_upper not in report_datasets_pool:
                report_datasets_pool[ds_id_key_upper] = {
                    "source_info": {"name": f"Dataset_Migrado_{ds_id_key_upper}"},
                    "fields": [],
                    "user_derived_metrics": {}
                }
                
            ds_meta_info = report_datasets_pool[ds_id_key_upper]
            if "fields" not in ds_meta_info:
                ds_meta_info["fields"] = []
            
            # =========================================================================
            # 🚀 1ro: RESCATE DE ATRIBUTOS DERIVADOS (Compilación Temprana)
            # =========================================================================
            att_array = ds_content.get("atts", []) if ds_content.get("atts") else ds_content.get("att", [])
            for att_obj in att_array:
                is_derived = att_obj.get("da", False)
                if is_derived:
                    att_id = str(att_obj.get("did", "")).strip().upper()
                    att_name = att_obj.get("n", "unknown")

                    if any(str(f.get("mstr_id")).strip().upper() == att_id for f in ds_meta_info["fields"]):
                        continue

                    formula_attr = None
                    if att_obj.get("fs") and len(att_obj.get("fs")) > 0:
                        formula_attr = att_obj["fs"][0].get("f")

                    if formula_attr:
                        # 🧠 LLAMADA AL NUEVO AST SEMÁNTICO
                        res_formula = formula_translator.resolver_formula(
                            formula_str=formula_attr, 
                            global_symbol_table=global_symbol_table, 
                            global_json=global_data,
                            dataset_lookup_local=dataset_lookup_local
                        )
                        
                        qs_formula = res_formula.get("quicksight_formula")
                        if not qs_formula:
                            qs_formula = f"{{{res_formula.get('base_col', 'unknown')}}}"
                        
                        # 🧠 GUARDAMOS EN LA TABLA DE SÍMBOLOS POR GUID
                        if att_id in global_symbol_table:
                            global_symbol_table[att_id]["quicksight_formula"] = qs_formula
                            global_symbol_table[att_id]["dependencies_guids"] = res_formula.get("dependencies_guids", [])
                            global_symbol_table[att_id]["is_aggregated"] = res_formula.get("is_aggregated", False)
                            global_symbol_table[att_id]["base_col"] = res_formula.get("base_col", "")

                        tipo_dato = "STRING"
                        if "ToDateTime" in formula_attr or "Month(" in formula_attr:
                            tipo_dato = "DATETIME"
                        elif any(op in formula_attr for op in ["/", "*", "+", "-"]):
                            tipo_dato = "DECIMAL"

                        nuevo_campo_calculado = {
                            "mstr_id": att_id,
                            "type": "DIMENSION",
                            "name": att_name,
                            "physical_name": att_name,
                            "data_type": tipo_dato,
                            "formula": qs_formula,
                            "is_calculated": True,
                            "mstr_object_type": "CALCULATED_DIMENSION",
                            "mstr_original_formula": formula_attr
                        }
                        # 🚀 Inyección segura directa a la llave real del diccionario
                        ds_meta_info["fields"].append(nuevo_campo_calculado)

            # =========================================================================
            # 🚀 2do: COMPILACIÓN DE MÉTRICAS (Resolución Topológica)
            # =========================================================================
            metric_array = ds_content.get("mx", [])
            for mx_obj in metric_array:
                if mx_obj.get("um") in [True, 1, "1", "true", "True"] and "f" in mx_obj:
                    mx_id = str(mx_obj.get("did") or mx_obj.get("mtid", "")).strip().upper()
                    mx_name = mx_obj.get("n") or mx_obj.get("mtn", "")
                    mx_formula = mx_obj.get("f", "")
                    
                    if mx_id and mx_formula:
                        # 🧠 LLAMADA AL NUEVO AST SEMÁNTICO
                        res_calculado = formula_translator.resolver_formula(
                            formula_str=mx_formula, 
                            global_symbol_table=global_symbol_table, 
                            global_json=global_data,
                            dataset_lookup_local=dataset_lookup_local
                        )
                        
                        if res_calculado["is_calculated_field"]:
                            qs_formula_metric = res_calculado["quicksight_formula"]
                            
                            # 🧠 GUARDAMOS EN LA TABLA DE SÍMBOLOS POR GUID
                            if mx_id in global_symbol_table:
                                global_symbol_table[mx_id]["quicksight_formula"] = qs_formula_metric
                                global_symbol_table[mx_id]["dependencies_guids"] = res_calculado.get("dependencies_guids", [])
                                global_symbol_table[mx_id]["is_aggregated"] = res_calculado.get("is_aggregated", False)
                                global_symbol_table[mx_id]["base_col"] = res_calculado.get("base_col", "")

                            dataset_lookup_local[mx_id] = {
                                "physical_name": mx_name,
                                "data_type": "DECIMAL",
                                "is_calculated": True
                            }
                            
                            nuevo_campo_calculado = {
                                "mstr_id": mx_id,
                                "type": "MEASURE",
                                "name": mx_name,
                                "physical_name": mx_name,
                                "data_type": "DECIMAL",
                                "formula": qs_formula_metric,
                                "is_calculated": True,
                                "mstr_object_type": "CALCULATED_MEASURE",
                                "mstr_original_formula": mx_formula
                            }
                            
                            # 🚀 Inyección segura directa a la llave real del diccionario
                            if not any(f.get("mstr_id") == mx_id for f in ds_meta_info["fields"]):
                                ds_meta_info["fields"].append(nuevo_campo_calculado)
                            
                            ds_meta_info.setdefault("user_derived_metrics", {})[mx_id] = {
                                "metric_id": mx_id,
                                "commercial_name": mx_name,
                                "quicksight_formula": qs_formula_metric
                            }

        # ==========================================================
        file_visuals, file_global_metrics = visual_parser.extract_visuals(file_list)
        global_metrics = file_global_metrics
        file_visuals = FieldResolver.enrich_visuals(file_visuals, dataset_lookup_local)

        for v in file_visuals:
            visual_dict = v.model_dump()
            visual_dict["dimensions_used"] = []
            visual_dict["measures_used"] = []
            visual_dict["filters"] = [] 
            
            v_key_clean = str(v.visual_id).strip().upper()
            gsi_node = gsi_global_pool.get(v_key_clean)
            vftext_value = vftext_global_pool.get(v_key_clean) 

            if vftext_value:
                visual_dict["filters"].append({
                    "filter_type": "VISUAL_LEVEL_CUSTOM",
                    "expression_raw": vftext_value
                })

            ds_parent_upper = str(v.dataset_id).strip().upper() if v.dataset_id else ""
            dataset_associated_pool = report_datasets_pool.get(ds_parent_upper, {})
            fields_pool_lista = dataset_associated_pool.get("fields", [])
            reglas_sql_asociadas = dataset_associated_pool.get("sql_semantic_layer", {})
            es_un_cubo_mapeado = dataset_associated_pool.get("is_mstr_cube", False)
            derived_pool_local = dataset_associated_pool.get("user_derived_metrics", {})

            tabla_real_del_campo = mapa_dataset_a_tabla_fisica.get(ds_parent_upper, "unknown_table")
            csi_log_contexto = extraer_csi_por_dataset(file_list, ds_parent_upper)

            if vftext_value and ds_parent_upper:
                hidden_names = re.findall(r'\{([^}]+)\}', vftext_value)
                for h_name in hidden_names:
                    meta_h = encontrar_metadata_campo(None, h_name, dataset_lookup_local, fields_pool_lista, global_metrics)
                    col_h = meta_h["physical_name"]
                    
                    if col_h == "unknown" and csi_log_contexto:
                        col_h = descubrir_nombre_columna_forense(None, h_name, csi_log_contexto, raw_ds_data_cache.get(ds_parent_upper), global_data, dataset_lookup_local) or "unknown"
                    
                    if col_h != "unknown":
                        existe_en_pool = any(str(f.get("physical_name")).strip() == col_h for f in fields_pool_lista)
                        if not existe_en_pool:
                            tabla_padre = mapa_dataset_a_tabla_fisica.get(ds_parent_upper, "")
                            tipo_real_infra = tipar_columna_desde_infra_dinamico(col_h, tabla_padre, MAPA_DATASOURCES_AWS)
                            logger.info(f"🧬 [METADATA-INJECTION] Inyectando campo oculto de filtro embebido '{h_name}' -> '{col_h}' (Tipo: {tipo_real_infra}) en fields y payload.")
                            nuevo_campo = {
                                "mstr_id": f"HIDDEN_{col_h.upper()}",
                                "type": "DIMENSION",
                                "name": h_name,
                                "physical_name": col_h,
                                "data_type": tipo_real_infra,
                                "formula": None,
                                "is_calculated": False
                            }
                            fields_pool_lista.append(nuevo_campo)
                            dataset_lookup_local[col_h.lower()] = nuevo_campo
                            dataset_lookup_local[col_h.upper()] = nuevo_campo
                            
                            if "suggested_quicksight_payload" in dataset_associated_pool:
                                pt_map = dataset_associated_pool["suggested_quicksight_payload"].get("PhysicalTableMap", {})
                                if "TablaFisicaMSTR" in pt_map and "CustomSql" in pt_map["TablaFisicaMSTR"]:
                                    qs_cols = pt_map["TablaFisicaMSTR"]["CustomSql"].setdefault("Columns", [])
                                    if not any(c.get("Name") == col_h for c in qs_cols):
                                        qs_cols.append({"Name": col_h, "Type": tipo_real_infra})

            for x_field in v.x_axis:
                x_id_upper = str(x_field.field_id).strip().upper()
                
                if x_id_upper in derived_pool_local:
                    columna_physica = derived_pool_local[x_id_upper].get("base_physical_column", "unknown")
                else:
                    meta = encontrar_metadata_campo(x_field.field_id, x_field.field_name, dataset_lookup_local, fields_pool_lista, global_metrics)
                    columna_physica = meta["physical_name"]
                    if columna_physica == "unknown":
                        columna_physica = descubrir_nombre_columna_forense(x_field.field_id, x_field.field_name, csi_log_contexto, raw_ds_data_cache.get(ds_parent_upper), global_data, dataset_lookup_local) or "unknown"

                if columna_physica != "unknown":
                    existe_en_pool = any(str(f.get("physical_name")).strip() == columna_physica for f in fields_pool_lista)
                    if not existe_en_pool:
                        logger.info(f"🧬 [METADATA-INJECTION] Inyectando campo ausente de eje X '{x_field.field_name}' -> '{columna_physica}' en fields y payload.")
                        nuevo_campo = {
                            "mstr_id": x_field.field_id or f"INJECTED_{columna_physica.upper()}",
                            "type": "DIMENSION",
                            "name": x_field.field_name,
                            "physical_name": columna_physica,
                            "data_type": "STRING",
                            "formula": None,
                            "is_calculated": False
                        }
                        fields_pool_lista.append(nuevo_campo)
                        dataset_lookup_local[columna_physica.lower()] = nuevo_campo
                        dataset_lookup_local[columna_physica.upper()] = nuevo_campo
                        
                        if "suggested_quicksight_payload" in dataset_associated_pool:
                            pt_map = dataset_associated_pool["suggested_quicksight_payload"].get("PhysicalTableMap", {})
                            if "TablaFisicaMSTR" in pt_map and "CustomSql" in pt_map["TablaFisicaMSTR"]:
                                qs_cols = pt_map["TablaFisicaMSTR"]["CustomSql"].setdefault("Columns", [])
                                if not any(c.get("Name") == columna_physica for c in qs_cols):
                                    qs_cols.append({"Name": columna_physica, "Type": "DECIMAL"})

                tipo_eje_origen = "ROW"
                if gsi_node:
                    for col_item in gsi_node.get("cols", []):
                        if str(col_item.get("did")).strip().upper() == str(x_field.field_id).strip().upper() or \
                           str(col_item.get("n")).lower() == str(x_field.field_name).lower():
                            tipo_eje_origen = "COLUMN"
                            break

                # Rescatamos el tipo de dato desde el catálogo central
                tipo_dato_eje = "STRING"
                if columna_physica != "unknown":
                    obj_lookup = dataset_lookup_local.get(columna_physica.lower())
                    if obj_lookup:
                        tipo_dato_eje = obj_lookup.get("data_type", "STRING")

                visual_dict["dimensions_used"].append({
                    "mstr_id": str(x_field.field_id).strip().upper(),  # 🚀 LUIS FIX: El GUID como ancla principal
                    "field_id": x_field.field_id,
                    "commercial_name": x_field.field_name,
                    "source_table": tabla_real_del_campo,
                    "physical_column": columna_physica,
                    "data_type": tipo_dato_eje,  # 🚀 LUIS FIX: Tipado real inyectado
                    "axis": tipo_eje_origen,
                    "mstr_source_trace": { "json_path": f"datap[0].maps.amps[?(@.aimp.atid=='{x_field.field_id}')].afmps[0].col.cln" }
                })

            for y_field in v.y_axis:
                y_id_upper = str(y_field.field_id).strip().upper()
                
                if y_id_upper in derived_pool_local:
                    columna_physica = derived_pool_local[y_id_upper].get("base_physical_column", "unknown")
                    operacion_sql_detectada = derived_pool_local[y_id_upper].get("derived_aggregation", "COUNT")
                    logger.info(f"🎯 [MEASURE-INTERCEPT] Match de GUID {y_field.field_id} amarrado a la columna física: '{columna_physica}' ({operacion_sql_detectada})")
                else:
                    meta = encontrar_metadata_campo(y_field.field_id, y_field.field_name, dataset_lookup_local, fields_pool_lista, global_metrics)
                    columna_physica = meta["physical_name"]

                    if columna_physica == "unknown":
                        columna_physica = descubrir_nombre_columna_forense(y_field.field_id, y_field.field_name, csi_log_contexto, raw_ds_data_cache.get(ds_parent_upper), global_data, dataset_lookup_local) or "unknown"

                    # 🚀 LUIS FIX: Fallback seguro a SUM para evitar errores de enum en AWS QuickSight
                    operacion_sql_detectada = "SUM"
                    for alias_key, rule in reglas_sql_asociadas.items():
                        if rule.get("physical_column_source") == str(columna_physica).lower():
                            # Aseguramos que la función detectada sea válida para QS
                            func_raw = str(rule.get("aggregation_function", "SUM")).strip().upper()
                            if func_raw in ["MAX", "VAR", "VARP", "MEDIAN", "SUM", "DISTINCT_COUNT", "COUNT", "MIN", "STDEV", "STDEVP", "AVERAGE"]:
                                operacion_sql_detectada = func_raw
                            break

                if columna_physica != "unknown":
                    existe_en_pool = any(str(f.get("physical_name")).strip() == columna_physica for f in fields_pool_lista)
                    if not existe_en_pool:
                        logger.info(f"🧬 [METADATA-INJECTION] Inyectando campo ausente de eje Y '{y_field.field_name}' -> '{columna_physica}' en fields y payload.")
                        nuevo_campo = {
                            "mstr_id": y_field.field_id or f"INJECTED_{columna_physica.upper()}",
                            "type": "MEASURE",
                            "name": y_field.field_name,
                            "physical_name": columna_physica,
                            "data_type": "STRING",
                            "formula": None,
                            "is_calculated": False
                        }
                        fields_pool_lista.append(nuevo_campo)
                        dataset_lookup_local[columna_physica.lower()] = nuevo_campo
                        dataset_lookup_local[columna_physica.upper()] = nuevo_campo
                        
                        if "suggested_quicksight_payload" in dataset_associated_pool:
                            pt_map = dataset_associated_pool["suggested_quicksight_payload"].get("PhysicalTableMap", {})
                            if "TablaFisicaMSTR" in pt_map and "CustomSql" in pt_map["TablaFisicaMSTR"]:
                                qs_cols = pt_map["TablaFisicaMSTR"]["CustomSql"].setdefault("Columns", [])
                                if not any(c.get("Name") == columna_physica for c in qs_cols):
                                    qs_cols.append({"Name": columna_physica, "Type": "DECIMAL"})

                tipo_dato_medida = "DECIMAL"
                obj_lookup = dataset_lookup_local.get(columna_physica.lower())
                if obj_lookup:
                    tipo_dato_medida = obj_lookup.get("data_type", "DECIMAL")

                visual_dict["measures_used"].append({
                    "mstr_id": str(y_field.field_id).strip().upper() if y_field.field_id else None, # 🚀 FIX: El GUID como ancla principal
                    "visual_field_id": y_field.field_id,
                    "commercial_name": y_field.field_name,
                    "data_type": tipo_dato_medida,  # 🚀 FIX: Tipado real inyectado
                    "migration_blueprint": {
                        "mstr_definition_type": "USER_DERIVED_METRIC" if y_id_upper in derived_pool_local else ("INTELLIGENT_CUBE_LEAF" if es_un_cubo_mapeado else "STANDARD_MEASURE"),
                        "mstr_dataset_parent_guid": v.dataset_id,
                        "source_database_origin": {
                            "origin_table": tabla_real_del_campo,  
                            "physical_column_source": columna_physica,  
                            "is_calculated_field": True if y_id_upper in ds_meta_info.get("user_derived_metrics", {}) else False,
                            "sql_function_detected": operacion_sql_detectada
                        },
                        "quicksight_target_mapping": {
                            "field_id_quicksight": f"m_{str(columna_physica).lower()}",
                            "default_aggregation_tag": operacion_sql_detectada,
                            "calculated_expression_syntax": None
                        }
                    }
                })

            layout_key_resolved = unit_to_layout_map.get(v_key_clean, "DEFAULT_LAYOUT")
            if layout_key_resolved not in capitulos_indexados_blueprint:
                layout_key_resolved = list(capitulos_indexados_blueprint.keys())[0] if capitulos_indexados_blueprint else "DEFAULT_LAYOUT"

            if visual_dict.get("top", 0) < 150:
                visual_dict["top"] = 150

            target_page_name = v.page_name if v.page_name else "Unknown Page"
            capitulos_indexados_blueprint[layout_key_resolved]["pages_structure"][target_page_name].append(visual_dict)

        # ==========================================================
        # 🪐 MOTOR EXTRA-FORENSE TEMPLATE: TÍTULOS (106) Y SELECTORES (111)
        # ==========================================================
        logger.info(f"🔍 [FORENSIC-SCANNER] Escaneando objetos estáticos y capas de filtrado interactivo...")
        
        elementos_procesados = set()

        for single_file in file_list:
            with open(single_file, 'r', encoding='utf-8') as f_lay:
                file_schema_tmp = json.load(f_lay) 
                file_inner = file_schema_tmp.get("docModelData", file_schema_tmp)
                layout_key_file = file_inner.get("currlaykey", "DEFAULT_LAYOUT")
                
            for layout in file_inner.get("defn", {}).get("layouts", []):
                l_k = layout.get("k", layout_key_file)
                units = layout.get("units", {})
                for u_key, u_data in units.items():
                    u_type = u_data.get("t")
                    if u_type not in [106, 111]:
                        continue
                        
                    fmts = u_data.get("fmts", {})
                    top = int(str(fmts.get("top", "0")).replace("px", "")) if fmts.get("top") else 0
                    left = int(str(fmts.get("left", "0")).replace("px", "")) if fmts.get("left") else 0
                    width = int(str(fmts.get("width", "400")).replace("px", "")) if fmts.get("width") else 400
                    height = int(str(fmts.get("height", "60")).replace("px", "")) if fmts.get("height") else 60
                    
                    if top == 0 and left == 0:
                        left = 110

                    parent_key = str(u_data.get("pnk", "")).strip().upper()
                    target_pages = []
                    
                    if parent_key in mapa_id_paginas:
                        target_pages.append(mapa_id_paginas[parent_key])
                    else:
                        if l_k in capitulos_indexados_blueprint:
                            target_pages = list(capitulos_indexados_blueprint[l_k]["pages_structure"].keys())
                        if not target_pages: target_pages = ["Unknown Page"]

                    if u_type == 106:
                        tracking_id = (l_k, u_key)
                        if tracking_id in elementos_procesados:
                            continue
                            
                        text_raw = buscar_valor_por_clave(file_schema_tmp, u_key)
                        if not text_raw: text_raw = buscar_valor_por_clave(global_data, u_key)
                        
                        if not text_raw and not layout.get("loaded", True):
                            continue
                            
                        if not text_raw: text_raw = u_data.get("n", "Texto")
                        text_clean = str(text_raw).strip()
                        
                        elementos_processed_id = (l_k, u_key)
                        elementos_procesados.add(elementos_processed_id)
                        
                        for p_name in target_pages:
                            capitulos_indexados_blueprint[l_k]["pages_structure"][p_name].append({
                                "visual_id": u_key,
                                "title": "Texto Estático",
                                "visual_type": "TEXT_BOX",
                                "text_content": text_clean,
                                "top": top,
                                "left": left,
                                "width": width,
                                "height": height
                            })

                    elif u_type == 111:
                        tracking_id = (l_k, u_key)
                        if tracking_id in elementos_procesados:
                            continue
                            
                        src_id = u_data.get("srcid")
                        meta_filtro = encontrar_metadata_campo(src_id, u_data.get("n"), dataset_lookup_local, fields_pool_lista, global_metrics)
                        columna_physica = meta_filtro["physical_name"]
                        
                        ds_id_raw = str(u_data.get("dsid", "")).strip().upper()
                        
                        if not ds_id_raw and src_id:
                            for ds_guid, ds_content in report_datasets_pool.items():
                                for f_item in ds_content.get("fields", []):
                                    if str(f_item.get("mstr_id")).strip().upper() == str(src_id).strip().upper():
                                        ds_id_raw = ds_guid
                                        break
                                if ds_id_raw: break
                        
                        if not ds_id_raw and "ds" in u_data:
                            ds_idx = u_data["ds"]
                            ds_keys = list(file_inner.get("datasets", {}).keys())
                            if ds_idx < len(ds_keys):
                                ds_id_raw = str(ds_keys[ds_idx]).strip().upper()
                        
                        if columna_physica == "unknown" and ds_id_raw:
                            csi_selector_log = extraer_csi_por_dataset(file_list, ds_id_raw)
                            # 🚀 LUIS DESACOPLADO-FIX: Remover dependencia estricta de la presencia física de trazas CSI
                            columna_physica = descubrir_nombre_columna_forense(src_id, u_data.get("n"), csi_selector_log, raw_ds_data_cache.get(ds_id_raw), global_data, dataset_lookup_local) or "unknown"

                        if columna_physica != "unknown" and ds_id_raw:
                            ds_content_pool = report_datasets_pool.get(ds_id_raw, {})
                            fields_pool_sel = ds_content_pool.get("fields", [])
                            existe_en_pool = any(str(f.get("physical_name")).strip() == columna_physica for f in fields_pool_sel)
                            if not existe_en_pool:
                                logger.info(f"🧬 [METADATA-INJECTION] Inyectando campo ausente de selector interactivo '{u_data.get('n')}' -> '{columna_physica}' en fields y payload.")
                                nuevo_campo = {
                                    "mstr_id": src_id or f"INJECTED_{columna_physica.upper()}",
                                    "type": "DIMENSION",
                                    "name": u_data.get("n", "Selector"),
                                    "physical_name": columna_physica,
                                    "data_type": "STRING",
                                    "formula": None,
                                    "is_calculated": False
                                }
                                fields_pool_sel.append(nuevo_campo)
                                dataset_lookup_local[columna_physica.lower()] = nuevo_campo
                                dataset_lookup_local[columna_physica.upper()] = nuevo_campo
                                
                                if "suggested_quicksight_payload" in ds_content_pool:
                                    pt_map = ds_content_pool["suggested_quicksight_payload"].get("PhysicalTableMap", {})
                                    if "TablaFisicaMSTR" in pt_map and "CustomSql" in pt_map["TablaFisicaMSTR"]:
                                        qs_cols = pt_map["TablaFisicaMSTR"]["CustomSql"].setdefault("Columns", [])
                                        if not any(c.get("Name") == columna_physica for c in qs_cols):
                                            qs_cols.append({"Name": columna_physica, "Type": tipo_real_infra})

                        tabla_origen_filtro = mapa_dataset_a_tabla_fisica.get(ds_id_raw, "unknown_table")
                        
                        elementos_processed_id = (l_k, u_key)
                        elementos_procesados.add(elementos_processed_id)
                        
                        if top < 65:
                            top = 65

                        for p_name in target_pages:
                            # 🚀 FIX: Obtenemos el tipo de dato real consultando nuestro catálogo global usando la columna_physica
                            tipo_dato_filtro = "STRING"
                            if columna_physica != "unknown":
                                info_campo = dataset_lookup_local.get(columna_physica.lower())
                                if info_campo:
                                    tipo_dato_filtro = info_campo.get("data_type", "STRING")

                            capitulos_indexados_blueprint[l_k]["pages_structure"][p_name].append({
                                "mstr_id": str(src_id).strip().upper() if src_id else None, # 🚀 LUIS FIX: GUID inyectado para linaje
                                "visual_id": u_key,
                                "title": u_data.get("ttl", u_data.get("n", "Selector")).strip(),
                                "visual_type": "FILTER_CONTROL",
                                "dataset_id": ds_id_raw,
                                "source_table": tabla_origen_filtro,
                                "physical_column": columna_physica,
                                "data_type": tipo_dato_filtro,  # 🚀 FIX: Tipo explícito para AWS
                                "is_multi_select": u_data.get("multi", True),
                                "top": top,
                                "left": left,
                                "width": width,
                                "height": height
                            })

        lista_capitulos_finales = []
        for l_key, l_data in capitulos_indexados_blueprint.items():
            l_data["pages_structure"] = dict(l_data["pages_structure"])
            lista_capitulos_finales.append(l_data)

        # =======================================================
        # 🚀 SMART PRE-FLIGHT CHECK DE TABLAS FALTANTES (Búsqueda en todo AWS)
        # =======================================================
        tablas_requeridas_lista = list(tablas_requeridas_por_el_reporte)
        tablas_faltantes = []
        
        logger.info(f"🔎 [PRE-FLIGHT] Verificando {len(tablas_requeridas_lista)} tablas requeridas contra TODO el inventario AWS...")
        
        for req_table in tablas_requeridas_lista:
            if req_table.startswith("pending_override_"):
                continue
            
            match_found = False
            req_clean = req_table.strip().lower()
            
            # Recorremos ABSOLUTAMENTE TODAS las bases de datos de la infraestructura
            for db_key, db_info in MAPA_DATASOURCES_AWS.items():
                if not isinstance(db_info, dict): continue
                
                available_tables = db_info.get("available_tables", {})
                
                # Buscamos la tabla dentro de esta base de datos en particular
                for available_t in available_tables.keys():
                    av_clean = available_t.strip().lower()
                    
                    if req_clean == av_clean or req_clean in av_clean or av_clean in req_clean:
                        logger.info(f"   ✅ [PRE-FLIGHT] Tabla '{req_table}' encontrada en la DB '{db_key}' (Match: '{available_t}').")
                        match_found = True
                        break
                
                if match_found:
                    break  # Salimos de la búsqueda de bases de datos porque ya la encontramos
            
            # Si después de escanear todo el ecosistema de AWS no hubo suerte:
            if not match_found:
                logger.error(f"   ❌ [PRE-FLIGHT-FAIL] La tabla '{req_table}' NO se encontró en NINGUNA base de datos del inventario AWS.")
                tablas_faltantes.append(req_table)
        
        if novedades_cubos_alertas: 
            status_check = "REQUIRES_CUBE_OVERRIDE_ASSESSMENT"
        elif tablas_faltantes: 
            status_check = "FAILED_INFRASTRUCTURE_MISSING"
        else: 
            status_check = "SUCCESSFUL"

        # 🕒 FECHA Y HORA DINÁMICA DE EJECUCIÓN
        from datetime import datetime
        current_time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # =========================================================================
        # 🚀 LUIS FIX: RE-GENERAR PAYLOAD DE QUICKSIGHT CON FÓRMULAS INYECTADAS
        # =========================================================================
        for ds_id_key, ds_meta_info in report_datasets_pool.items():
            # Construimos un objeto CanonicalDataset falso pero útil para pasarlo al Deployer
            # ya que el Deployer espera un objeto con atributos, no un diccionario
            class DummyDataset: pass
            dummy_ds = DummyDataset()
            
            class DummySourceInfo: pass
            dummy_source = DummySourceInfo()
            dummy_source.name = ds_meta_info.get("source_info", {}).get("name", f"DS_{ds_id_key}")
            dummy_source.raw_sql = ds_meta_info.get("source_info", {}).get("raw_sql", "")
            dummy_source.source_table = ds_meta_info.get("source_info", {}).get("source_table", "")
            dummy_source.source_schema = ds_meta_info.get("source_info", {}).get("source_schema", "public")
            dummy_ds.source_info = dummy_source
            dummy_ds.fields = ds_meta_info.get("fields", [])
            
            # Generamos el payload final (ahora sí incluirá DataTransforms y CreateColumns)
            try:
                final_payload = DatasetDeployer.convert_to_quicksight_payload(
                    dataset=dummy_ds, 
                    account_id=AWS_ACCOUNT_ID, 
                    data_source_arn=aws_data_source_arn, 
                    dataset_id=ds_id_key.lower()
                )
                
                # Respetamos la bandera SPICE que pusimos al principio
                if ds_meta_info.get("is_mstr_cube"):
                    final_payload["ImportMode"] = "SPICE"
                    
                # Inyectamos el payload enriquecido de vuelta al pool
                ds_meta_info["suggested_quicksight_payload"] = final_payload
                
            except Exception as e:
                logger.error(f"⚠️ [PAYLOAD-WARN] No se pudo regenerar el payload final para {ds_id_key}: {e}")

        # Aquí empieza tu código normal de master_blueprint = { ...
        master_blueprint = {
            "blueprint_version": "6.0_Dossier_Hierarchy_Unified",
            "mstr_object_type": mstr_object_type,
            "report_id": actual_report_oid,
            "report_name": report_name,
            "infrastructure_validation_summary": {
                "target_aws_default_schema": "bbva_poc_migration",
                "required_tables_in_aws_catalog": tablas_requeridas_lista,
                "pre_flight_telemetry_check": { 
                    "status": status_check, 
                    "validated_at": current_time_str, 
                    "missing_tables_in_aws_inventory": tablas_faltantes,
                    "cube_assessment_alerts": novedades_cubos_alertas if novedades_cubos_alertas else "Verified."
                }
            },
            "resolved_multi_source_datasets_mapping": mapeo_instancias_por_dataset,
            "report_datasets_pool": report_datasets_pool, 
            "semantic_symbol_table": global_symbol_table,
            "dossier_layout_hierarchy": {
                "chapters": lista_capitulos_finales
            }
        }

        output_blueprint_file = BLUEPRINT_OUTPUT / f"{report_name}_MASTER_BLUEPRINT.json"
        with open(output_blueprint_file, 'w', encoding='utf-8') as f_out: 
            json.dump(master_blueprint, f_out, indent=2, ensure_ascii=False)
        logger.info(f"      MASTER BLUEPRINT UNIFICADO GENERADO CON ÉXITO: {output_blueprint_file}")
    except Exception as e: 
        logger.error(f"Fallo crítico en el Dossier {actual_report_oid}: {str(e)}")

if temp_files_created:
    logger.info(f"🧹 Saneando caché volátil...")
    for temp_file in temp_files_created:
        try:
            if temp_file.exists(): temp_file.unlink()
        except Exception: pass

print("\n" + "="*70 + "\n")
logger.info("    MOTOR DE ASSESSMENT CON JERARQUÍA COMPLETA COMPLETADO.")