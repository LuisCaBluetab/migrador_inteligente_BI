import json

from src.utils.json_utils import find_key

from src.models.canonical_model import (
    CanonicalDataset,
    SourceInfo,
    Field
)


class MicroStrategyParser:

    DATA_TYPE_MAPPING = {
        33: "STRING",
        6: "INTEGER",
        8: "DOUBLE",
        14: "DATE",
        1: "BOOLEAN",
        16: "TIMESTAMP",
        34: "TIME"
    }

    def infer_metrics_from_sql(self, raw_sql):
        metrics = []
        if not raw_sql:
            return metrics
        sql_lower = raw_sql.lower()
        return metrics

    def extract_dataset(self, file_path):
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        # =========================
        # ROOT OBJECTS
        # =========================
        base_obj = data.get('btb', [{}])[0]
        oi = base_obj.get('oi', {})
        rit = data.get('rit', {})

        # =========================
        # RESILIENT SEARCH
        # =========================
        datap = {}
        best_score = -1
        datap_results = find_key(data, 'datap')

        for result in datap_results:
            if isinstance(result, list):
                for item in result:
                    amps_count = len(item.get('maps', {}).get('amps', []))
                    
                    # FIX DE ARQUITECTURA: Leer mtmps desde su ruta real (maps -> mtmps)
                    mtmps_count = len(item.get('maps', {}).get('mtmps', [])) 

                    score = amps_count + mtmps_count
                    if score > best_score:
                        best_score = score
                        datap = item

        # =========================
        # SOURCE SEARCH
        # =========================
        srce_results = find_key(data, 'srce')
        srce = srce_results[0] if srce_results else {}

        # =========================
        # SQL DETECTION
        # =========================
        raw_sql = srce.get('csl')
        source_schema = srce.get('ns')
        source_table = srce.get('tbal') or srce.get('tbn')

        # =========================
        # SOURCE TYPE DETECTION (BIFURCACIÓN DE PRECISIÓN EN ORIGEN)
        # =========================
        es_cubo_mstr = (datap.get('xt') == 368)

        if es_cubo_mstr:
            source_type = "INTELLIGENT_CUBE"
            # Forzar metadato físico real omitiendo etiquetas comerciales secundarias
            tabla_real = datap.get('srce', {}).get('tbn') or datap.get('srce', {}).get('tbal') or datap.get('tbn') or datap.get('tbal') or source_table
            if tabla_real:
                source_table = str(tabla_real).strip().lower()
            source_schema = datap.get('srce', {}).get('ns') or source_schema or "public"
            raw_sql = f"SELECT * FROM {source_schema}.{source_table}"
        elif rit.get('pcube', 0) > 0:
            source_type = "IN_MEMORY_CUBE"
        elif raw_sql:
            source_type = "SQL_DIRECT"
        elif source_table:
            source_type = "TABLE_SOURCE"
        else:
            source_type = "UNKNOWN"

        # =========================
        # SOURCE INFO
        # =========================
        dataset = CanonicalDataset(
            source_info=SourceInfo(
                mstr_id=oi.get('did'),
                name=oi.get('n'),
                type=source_type,
                raw_sql=raw_sql,
                source_schema=source_schema,
                source_table=source_table,
                sql_generation_required=(
                    True if not raw_sql and source_type != "INTELLIGENT_CUBE" else False
                )
            ),
            fields=[]
        )

        # =========================
        # DIMENSIONS
        # =========================
        for amp in datap.get('maps', {}).get('amps', []):
            attr = amp.get('aimp', {})
            afmps = amp.get('afmps', [])
            physical_name = None
            data_type = None

            if afmps:
                first_form = afmps[0]
                col_def = first_form.get('col', {}).get('oi', {}).get('def', {})
                physical_name = col_def.get('cln')
                dt_tp = col_def.get('dt', {}).get('tp')
                data_type = self.DATA_TYPE_MAPPING.get(dt_tp, f"UNKNOWN_{dt_tp}")

            dataset.fields.append(
                Field(
                    mstr_id=attr.get('atid'),
                    type="DIMENSION",
                    name=attr.get('atnm'),
                    physical_name=physical_name,
                    data_type=data_type,
                    is_calculated=False
                )
            )

        # =========================
        # SIMPLE METRICS (FIX ARQUITECTÓNICO MSTR)
        # =========================
        # Extraer desde `maps -> mtmps` donde MSTR realmente las guarda
        mtmps_array = datap.get('maps', {}).get('mtmps', [])
        if not mtmps_array:
            mtmps_array = datap.get('mtmps', [])

        for mtmp in mtmps_array:
            col_def = mtmp.get('col', {}).get('oi', {}).get('def', {})
            dt_tp = col_def.get('dt', {}).get('tp')
            data_type = self.DATA_TYPE_MAPPING.get(dt_tp, f"UNKNOWN_{dt_tp}")

            dataset.fields.append(
                Field(
                    mstr_id=mtmp.get('mtid'),
                    type="MEASURE",
                    name=mtmp.get('mtn'),
                    physical_name=col_def.get('cln'),
                    data_type=data_type,
                    formula=None,
                    is_calculated=False
                )
            )

        # =========================
        # CALCULATED METRICS
        # =========================
        mx_results = find_key(data, 'mx')
        mx_list = []
        for result in mx_results:
            if isinstance(result, list):
                mx_list.extend(result)

        for mx in mx_list:
            metric_id = mx.get('did')
            already_exists = any(field.mstr_id == metric_id for field in dataset.fields)

            if not already_exists:
                dataset.fields.append(
                    Field(
                        mstr_id=metric_id,
                        type="MEASURE",
                        name=mx.get('n'),
                        physical_name=None,
                        data_type=None,
                        formula=mx.get('f'),
                        is_calculated=True
                    )
                )

        # =========================
        # INFERRED METRICS
        # =========================
        inferred_metrics = self.infer_metrics_from_sql(raw_sql)
        existing_names = {field.physical_name for field in dataset.fields}

        for metric in inferred_metrics:
            if metric.physical_name not in existing_names:
                dataset.fields.append(metric)

        return dataset