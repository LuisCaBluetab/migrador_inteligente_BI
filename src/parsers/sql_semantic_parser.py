import re
from typing import Dict, Any

class SQLSemanticParser:
    @staticmethod
    def extract_aggregation_rules(csi_text: str) -> Dict[str, Any]:
        """
        Analiza el log SQL de MicroStrategy (Query Engine) para aislar de forma
        automatizada qué función de agregación se aplicó a nivel de base de datos.
        """
        if not csi_text or not isinstance(csi_text, str):
            return {}

        semantic_rules = {}

        # 🌟 CORREGIDO: Cambiados los cuantificadores perezosos (+?) por codiciosos (+) 
        # para evitar la truncación de nombres de columnas y alias técnicos (ej: "WJXBFS1")
        sql_function_pattern = r'(SUM|COUNT|AVG|MIN|MAX)\s*\(\s*(?:["\w_\-\.]+?\.)?["\']?([\w_\-]+)["\']?\s*\)\s*(?:AS\s*["\']?([\w_\-]+)["\']?)?'
        
        matches = re.findall(sql_function_pattern, csi_text.upper())

        for func, physical_col, alias in matches:
            key = alias if alias else physical_col
            semantic_rules[key] = {
                "physical_column_source": physical_col.lower(),
                "aggregation_function": func,
                "is_calculated_metric": True
            }

        return semantic_rules