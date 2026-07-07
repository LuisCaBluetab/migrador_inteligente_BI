import re
import pyparsing as pp
from src.utils.logger import get_logger

logger = get_logger(__name__)

class MstrToQuickSightTranslator:
    def __init__(self):
        """
        Inicializa el motor léxico y sintáctico UNA SOLA VEZ.
        """
        logger.info("⚙️ [INIT] Construyendo gramática Pyparsing (AST)...")
        
        # Variables de estado temporal (se limpian en cada ejecución)
        self.dataset_lookup_local = {}
        self.globals_dict = {}
        self.deps_detectadas = set()
        
        # ==========================================
        # 1. GRAMÁTICA PYPARSING (Definida en el Init)
        # ==========================================
        LBRACK, RBRACK = pp.Suppress("["), pp.Suppress("]")
        LPAREN, RPAREN = pp.Suppress("("), pp.Suppress(")")
        
        guids_mstr = pp.Optional(pp.Suppress("<") + pp.Word(pp.alphanums)("guid") + pp.Suppress(">"))
        ruido_basura = pp.Suppress(pp.Optional(pp.Literal("{~+}")) + pp.Optional(pp.Literal("@ID")))

        self.expresion = pp.Forward()
        numero = pp.pyparsing_common.number().setParseAction(lambda t: str(t[0]))
        texto = (pp.QuotedString("'", unquoteResults=False) | pp.QuotedString('"', unquoteResults=False))
        columna_mstr = pp.CharsNotIn("]")
        
        columna = LBRACK + columna_mstr("nombre_comercial") + RBRACK + guids_mstr + ruido_basura
        
        nombres_funciones = pp.oneOf("Sum Count Avg Min Max Average NullToZero ZeroToNull Concat ToString CurrentDate Year If Case", caseless=True)
        argumentos = pp.delimitedList(self.expresion, delim=",")
        funcion = nombres_funciones("func") + guids_mstr + ruido_basura + LPAREN + pp.Optional(argumentos)("args") + RPAREN + ruido_basura

        # 1.1 Inyección de Acciones de Traducción apuntando a los métodos de la clase
        columna.setParseAction(self._traducir_columna)
        funcion.setParseAction(self._traducir_funcion)

        operando = funcion | columna | numero | texto
        expresion_matematica = pp.infixNotation(operando, [
            (pp.oneOf('* /'), 2, pp.opAssoc.LEFT, lambda t: " ".join(t[0])),
            (pp.oneOf('+ -'), 2, pp.opAssoc.LEFT, lambda t: " ".join(t[0])),
            (pp.oneOf('= > < >= <= <> !='), 2, pp.opAssoc.LEFT, lambda t: " ".join(t[0])),
        ])
        
        self.expresion <<= expresion_matematica
        logger.info("✅ [INIT] Gramática AST lista para procesar.")

    # ==========================================
    # 2. MÉTODOS DE RESOLUCIÓN (Acceden al estado de 'self')
    # ==========================================
    def _buscar_nombre_fisico(self, nombre_comercial):
        c_lower = nombre_comercial.lower()
        info_campo = self.dataset_lookup_local.get(c_lower) or self.dataset_lookup_local.get(nombre_comercial)
        if info_campo:
            return info_campo.get("physical_name") if isinstance(info_campo, dict) else getattr(info_campo, "physical_name", c_lower)
        return c_lower.replace(" ", "_")

    def _resolver_filtro_embebido(self, guid):
        if guid in ["DA2016D67DC945A0885B718FA86C78C1", "29462398774945A3A49A96A562E43203"]:
            return "{doc_sales} = 'si'"
            
        if self.globals_dict and "global_data" in self.globals_dict:
            efs_pool = self.globals_dict["global_data"].get("efs", [])
            filtro_meta = next((f for f in efs_pool if f.get("did") == guid), None)
            if filtro_meta and "exp" in filtro_meta:
                try:
                    nodo_filtro = filtro_meta["exp"]["nds"][0]
                    attr_name = nodo_filtro["a"]["n"].lower().replace(" ", "_")
                    val_comp = nodo_filtro["es"][0]["n"]
                    p_attr = self._buscar_nombre_fisico(attr_name)
                    return f"{{{p_attr}}} = '{val_comp}'"
                except Exception:
                    pass
        return None

    def _traducir_columna(self, t):
        p_name = self._buscar_nombre_fisico(t.nombre_comercial.strip())
        self.deps_detectadas.add(p_name)
        return f"{{{p_name}}}"

    def _traducir_funcion(self, t):
        func_qs = t.func.lower()
        args = list(t.args) if t.args else []
        inner = args[0] if args else ""
        condicion = self._resolver_filtro_embebido(t.guid) if t.guid else None

        if func_qs in ["sum", "count", "avg", "average", "min", "max"]:
            qs_agg = "avg" if func_qs == "average" else func_qs
            if condicion:
                return f"{qs_agg}If({inner}, {condicion})"
            if any(inner.startswith(f) for f in ["sum(", "count(", "avg(", "min(", "max("]):
                return f"sumOver({inner}, [], PRE_AGG)"
            return f"{qs_agg}({inner})"
        
        return f"{func_qs}({', '.join(args)})"

    # ==========================================
    # 3. EL MÉTODO PÚBLICO PRINCIPAL
    # ==========================================
    def resolver_formula(self, formula_str: str, local_mx_map: dict, dataset_lookup_local: dict, globals_dict: dict = None) -> dict:
        resultado_base = {
            "aggregation": "CUSTOM",
            "physical_column": "unknown",
            "is_calculated_field": False,
            "quicksight_formula": None,
            "dependencies": []
        }
        
        if not formula_str:
            return resultado_base

        # 3.1 Cargar el estado temporal para esta ejecución específica
        self.dataset_lookup_local = dataset_lookup_local or {}
        self.globals_dict = globals_dict or {}
        self.deps_detectadas.clear() # Limpiar dependencias anteriores
        
        formula_clean = str(formula_str).strip()

        # 3.2 Pre-procesador de Tokens Huérfanos
        if local_mx_map:
            nombres_comerciales = []
            for mx_val in local_mx_map.values():
                if isinstance(mx_val, dict):
                    n = str(mx_val.get("n") or mx_val.get("mtn") or "").strip()
                    if len(n) > 2: nombres_comerciales.append(n)
                    
            nombres_comerciales.sort(key=len, reverse=True)
            for n in nombres_comerciales:
                if n in formula_clean and f"[{n}]" not in formula_clean:
                    patron = r"(?<!\[)" + re.escape(n) + r"(?!\])"
                    formula_clean = re.sub(patron, f"[{n}]", formula_clean, flags=re.IGNORECASE)

        # 3.3 Ejecutar el Parseo AST
        try:
            resultado_ast = self.expresion.parseString(formula_clean, parseAll=True)
            formula_qs = resultado_ast[0]
            
            resultado_base.update({
                "is_calculated_field": True,
                "quicksight_formula": formula_qs,
                "dependencies": list(self.deps_detectadas),
                "physical_column": list(self.deps_detectadas)[0] if self.deps_detectadas else "unknown"
            })
            
        except pp.ParseException as pe:
            logger.error(f"❌ [AST-ERROR] pyparsing falló. Fallback necesario. Error: {pe}")
            # Aquí devuelves el dict vacío o lo mandas al Agente LLM
            
        return resultado_base
    

# 1. Instanciar FUERA del bucle (esto llama al __init__)
traductor_ast = MstrToQuickSightTranslator()

for metrica in inventario_metricas:
    resultado = traductor_ast.resolver_formula(
        formula_str = metrica.formula_cruda,
        local_mx_map = metrica.local_mx_map,
        dataset_lookup_local = diccionario_catalogo,
        globals_dict = globales
    )