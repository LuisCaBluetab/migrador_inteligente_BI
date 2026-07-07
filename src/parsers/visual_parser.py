import json
import re
from pathlib import Path
from typing import Optional, List, Dict, Union
from src.models.canonical_visual import CanonicalVisual, VisualField, VisualFilter

class VisualParser:
    VISUAL_TYPE_MAPPING = {
        "Line": "LINE_CHART",
        "Bar": "BAR_CHART",
        "Pie": "PIE_CHART",
        "Ring": "DONUT_CHART",
        "Area": "AREA_CHART",
        "Table": "TABLE"
    }

    def _sanitize_geometry(self, value) -> Optional[int]:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return int(value)
        match = re.match(r"([0-9.]+)", str(value).replace("px", "").strip())
        if match:
            return int(float(match.group(1)))
        try:
            return int(float(str(value).split('|')[0]))
        except ValueError:
            return None

    def _build_page_map(self, toc_data: dict) -> Dict[str, str]:
        page_map = {}
        chapters = toc_data.get("chapters", [])
        for chapter in chapters:
            for page in chapter.get("pages", []):
                page_oid = page.get("oid")
                page_name = page.get("n")
                if page_oid:
                    page_map[str(page_oid).strip().upper()] = page_name
        return page_map

    def _resolve_page_name(self, unit_key: str, defn_units: dict, page_map: dict) -> str:
        current_key = str(unit_key).strip().upper()
        visited = set()
        
        while current_key and current_key not in visited:
            visited.add(current_key)
            if current_key in page_map:
                return page_map[current_key]
            
            unit_data = defn_units.get(current_key, {})
            current_key = str(unit_data.get("pnk", "")).strip().upper()
            
        return "Unknown Page"

    def extract_visuals(self, file_paths: Union[Path, List[Path]]):
        """
        Acepta un archivo único o una lista de archivos JSON (hojas) del mismo Dossier
        y los consolida en una única estructura unificada en memoria.
        """
        if isinstance(file_paths, (str, Path)):
            file_paths = [file_paths]

        visuals = []
        page_map = {}
        defn_units = {}
        visual_data_instances = {}
        local_dossier_lookup = {}

        # ==========================================================
        # 1. FASE DE CONSOLIDACIÓN: FUSIONAR EN MEMORIA TODAS LAS HOJAS
        # ==========================================================
        for path in file_paths:
            with open(path, 'r', encoding='utf-8') as f:
                raw_data = json.load(f)

            # 🎯 REMEDIO ARQUITECTÓNICO: Desempaquetar si viene envuelto en docModelData
            data = raw_data.get("docModelData", raw_data)

            # Absorber el mapa de páginas (TOC)
            toc_data = data.get("toc", {})
            if toc_data:
                page_map.update(self._build_page_map(toc_data))

            # Absorber las definiciones geométricas base (defn)
            for layout in data.get("defn", {}).get("layouts", []):
                for unit_key, unit_data in layout.get("units", {}).items():
                    defn_units[str(unit_key).strip().upper()] = unit_data

            # Absorber métricas derivadas locales del dossier
            dossier_datasets = data.get("data", {}).get("datasets", {}) or data.get("datasets", {})
            if isinstance(dossier_datasets, dict):
                for ds_id, ds_meta in dossier_datasets.items():
                    if isinstance(ds_meta, dict):
                        for mx in ds_meta.get("mx", []):
                            metric_id = mx.get("did")
                            if metric_id:
                                local_dossier_lookup[str(metric_id).strip().upper()] = {
                                    "name": mx.get("n"),
                                    "physical_name": None,
                                    "type": "MEASURE",
                                    "data_type": "DECIMAL",
                                    "formula": mx.get("f"),
                                    "is_local_derived": True
                                }

            # Absorber instancias de ejecución de datos (gsi) activas en este archivo
            def find_data_instances(obj):
                if isinstance(obj, dict):
                    if "gsi" in obj and "k" in obj:
                        k_upper = str(obj["k"]).strip().upper()
                        if k_upper not in visual_data_instances or len(obj.get("gsi", {}).get("rows", [])) > 0:
                            visual_data_instances[k_upper] = obj
                    for val in obj.values():
                        find_data_instances(val)
                elif isinstance(obj, list):
                    for item in obj:
                        find_data_instances(item)

            find_data_instances(data.get("data", {}))

        # ==========================================================
        # 2. FASE DE CONSTRUCCIÓN CANÓNICA (CON DATA CONSOLIDADA)
        # ==========================================================
        for unit_key, unit_data in defn_units.items():
            if unit_data.get("t") in [521, 522]:
                
                data_instance = visual_data_instances.get(unit_key, {})
                gsi = data_instance.get("gsi", {})
                dz = data_instance.get("dz", unit_data.get("dz", {}))
                
                vis_prop = dz.get("visProp", {}) if dz else {}
                shape = vis_prop.get("fmt", {}).get("Shape", "Table")
                visual_type = self.VISUAL_TYPE_MAPPING.get(shape, "TABLE")
                
                resolved_page_name = self._resolve_page_name(unit_key, defn_units, page_map)

                visual = CanonicalVisual(
                    visual_id=unit_key,
                    title=unit_data.get("ttl", unit_data.get("n", "Untitled")),
                    visual_type=visual_type,
                    dataset_id=data_instance.get("datasetId") or unit_data.get("datasetId"),
                    page_name=resolved_page_name
                )

                fmts = unit_data.get("fmts", {})
                visual.top = self._sanitize_geometry(fmts.get("top"))
                visual.left = self._sanitize_geometry(fmts.get("left"))
                visual.width = self._sanitize_geometry(fmts.get("width"))
                visual.height = self._sanitize_geometry(fmts.get("height"))

                if gsi:
                    for row in gsi.get("rows", []):
                        if row.get("t") == 12:
                            visual.x_axis.append(VisualField(field_id=row.get("did"), field_name=row.get("n")))
                    for col in gsi.get("cols", []):
                        if col.get("t") == 12:
                            visual.x_axis.append(VisualField(field_id=col.get("did"), field_name=col.get("n")))
                    for metric in gsi.get("mx", []):
                        visual.y_axis.append(VisualField(field_id=metric.get("did"), field_name=metric.get("n")))
                else:
                    visual.title = f"[REQUIRES RE-EXPORT] {visual.title}"

                color_units = dz.get("ColorBy", {}).get("TemplateUnit", []) if dz else []
                for color in color_units:
                    visual.color_by.append(VisualField(field_id=color.get("id"), field_name=color.get("n")))

                visuals.append(visual)

        return visuals, local_dossier_lookup