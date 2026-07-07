import pyparsing as pp
import re
from src.utils.logger import get_logger

logger = get_logger(__name__)

# =====================================================================
# 🌳 1. DEFINICIÓN DE LOS NODOS SEMÁNTICOS (AST Profundo)
# =====================================================================

class SemanticContext:
    """Almacena el contexto global y el inyector del Parser para recursión"""
    def __init__(self, global_symbol_table, name_to_guid, global_json, parser, dataset_lookup_local):
        self.symbols = global_symbol_table
        self.name_to_guid = name_to_guid
        self.global_json = global_json
        self.parser = parser  # 🚀 El AST se pasa a sí mismo para poder expandir hijos
        self.dataset_lookup_local = dataset_lookup_local or {} # 🚀 CATÁLOGO FÍSICO INYECTADO
        self.deps = set()

    def resolver_filtro(self, guid):
        """Busca la definición de un filtro en el JSON de MSTR"""
        def _decodificar(exp_node):
            try:
                nds = exp_node.get("nds", [])
                if not nds: return None
                nodo_filtro = nds[0]
                
                # Extraemos el nombre crudo del atributo en MSTR
                attr_name = nodo_filtro.get("a", {}).get("n", "")
                name_lower = attr_name.lower()
                
                # 🚀 BÚSQUEDA INTELIGENTE EN EL CATÁLOGO FÍSICO (Igual que ColumnNode)
                p_attr = None
                target_guid = self.name_to_guid.get(name_lower)
                
                if target_guid and self.dataset_lookup_local:
                    info = self.dataset_lookup_local.get(target_guid)
                    if info: p_attr = info.get("physical_name")
                    
                if not p_attr and self.dataset_lookup_local:
                    info = self.dataset_lookup_local.get(name_lower) or self.dataset_lookup_local.get(name_lower.replace(" ", "_"))
                    if info: p_attr = info.get("physical_name")
                    
                if not p_attr and target_guid in self.symbols:
                    p_attr = self.symbols[target_guid].get("physical_name")
                    
                p_attr = p_attr or attr_name.replace(" ", "_")

                # Extraemos los valores del filtro
                valores = [e.get("n", "") for e in nodo_filtro.get("es", [])]
                if not valores: return None
                
                if len(valores) == 1:
                    return f"{{{p_attr}}} = '{valores[0]}'"
                else:
                    vals_str = ", ".join([f"'{v}'" for v in valores])
                    return f"in({{{p_attr}}}, [{vals_str}])"
            except:
                return None

        def _buscar(nodo, target_id):
            if isinstance(nodo, dict):
                if nodo.get("did") == target_id and "exp" in nodo:
                    return _decodificar(nodo["exp"])
                for v in nodo.values():
                    r = _buscar(v, target_id)
                    if r: return r
            elif isinstance(nodo, list):
                for item in nodo:
                    r = _buscar(item, target_id)
                    if r: return r
            return None

        return _buscar(self.global_json, guid)

class ASTNode:
    def resolve(self, ctx: SemanticContext) -> dict:
        raise NotImplementedError()

class LiteralNode(ASTNode):
    def __init__(self, value):
        self.value = value
    def resolve(self, ctx):
        return {"formula": str(self.value), "base_col": str(self.value), "is_aggregated": False}

class ColumnNode(ASTNode):
    def __init__(self, name):
        self.name = name.strip()
        
    def resolve(self, ctx):
        name_lower = self.name.lower()
        guid = ctx.name_to_guid.get(name_lower)
        
        def _get_physical(simbolo=None):
            p_name = None
            target_guid = simbolo.get("mstr_id") if simbolo else guid
            
            # 1. Búsqueda exacta por GUID en el catálogo de AWS (Mantiene mayúsculas originales)
            if target_guid and ctx.dataset_lookup_local:
                info = ctx.dataset_lookup_local.get(target_guid)
                if info: p_name = info.get("physical_name")
                
            # 2. Búsqueda de rescate por nombre
            if not p_name and ctx.dataset_lookup_local:
                # Buscamos en el catálogo usando minúsculas para encontrar el match, 
                # PERO devolvemos el physical_name original (con sus mayúsculas intactas)
                info = ctx.dataset_lookup_local.get(name_lower) or ctx.dataset_lookup_local.get(name_lower.replace(" ", "_"))
                if info: p_name = info.get("physical_name")
                
            # 3. Fallback a lo que haya en la tabla de símbolos (que también viene del catálogo)
            if not p_name and simbolo:
                p_name = simbolo.get("physical_name") or simbolo.get("name")
                
            # Retornamos sin alterar la capitalización
            return p_name or self.name

        if guid and guid in ctx.symbols:
            simbolo = ctx.symbols[guid]
            ctx.deps.add(guid)
            
            if simbolo.get("_is_processing"):
                p_col = f"{{{_get_physical(simbolo)}}}"
                return {"formula": p_col, "base_col": p_col, "is_aggregated": False}
            
            if simbolo.get("quicksight_formula"):
                return {
                    "formula": simbolo["quicksight_formula"],
                    "base_col": simbolo.get("base_col") or f"{{{_get_physical(simbolo)}}}",
                    "is_aggregated": simbolo.get("is_aggregated", False)
                }
            
            elif simbolo.get("raw_formula"):
                logger.info(f"🔄 [AST-DEEP-TRACE] Expandiendo dependencia anidada: [{simbolo['name']}]")
                simbolo["_is_processing"] = True
                try:
                    ast_hijo = ctx.parser.parseString(str(simbolo["raw_formula"]).strip(), parseAll=True)[0]
                    res_hijo = ast_hijo.resolve(ctx)
                    
                    simbolo["quicksight_formula"] = res_hijo["formula"]
                    simbolo["base_col"] = res_hijo["base_col"]
                    simbolo["is_aggregated"] = res_hijo["is_aggregated"]
                    return res_hijo
                finally:
                    simbolo["_is_processing"] = False
                    
            else:
                p_col = f"{{{_get_physical(simbolo)}}}"
                return {"formula": p_col, "base_col": p_col, "is_aggregated": False}
        else:
            p_col = f"{{{_get_physical(None)}}}"
            return {"formula": p_col, "base_col": p_col, "is_aggregated": False}

class FunctionNode(ASTNode):
    def __init__(self, func_name, args, is_absolute, filter_guid):
        self.func_name = func_name.lower()
        self.args = args
        self.is_absolute = is_absolute
        self.filter_guid = filter_guid
        
    def resolve(self, ctx):
        child_res = self.args[0].resolve(ctx) if self.args else {"formula": "", "base_col": "", "is_aggregated": False}
        inner_formula = child_res["formula"]
        base_col = child_res["base_col"]
        is_child_agg = child_res["is_aggregated"]
        
        condicion_qs = ""
        if self.filter_guid:
            condicion_qs = ctx.resolver_filtro(self.filter_guid)
            
        agg_funcs = {"sum": "sum", "count": "count", "avg": "avg", "average": "avg", "min": "min", "max": "max"}
        
        # ⚙️ EVALUACIÓN ESTRUCTURAL (Sin limpiar strings)
        if self.func_name in agg_funcs:
            qs_agg = agg_funcs[self.func_name]
            
            if condicion_qs:
                return {"formula": f"{qs_agg}If({inner_formula}, {condicion_qs})", "base_col": base_col, "is_aggregated": True}
                
            if self.is_absolute:
                # 🚀 LUIS FIX: Si es absoluto, usamos percentOfTotal en lugar de un sumOver pesado
                # En MSTR un Sum absoluto suele usarse para el denominador de un cálculo de %Participación
                # Pero si es una división, el BinaryOpNode se encargará. Si estamos en el nodo de la función:
                inner_agg = inner_formula if is_child_agg else f"{qs_agg}({inner_formula})"
                
                # AWS QuickSight maneja los totales absolutos de forma más elegante en las visualizaciones
                # Retornamos un sumOver genérico (que el CircuitBreaker mandará a visual_metrics)
                # O si estamos seguros de que es una métrica pura, un percentOfTotal directo.
                return {"formula": f"sumOver({inner_agg}, [])", "base_col": base_col, "is_aggregated": True}
                
            if is_child_agg:
                # El nodo hijo ya está agregado (Ej. Avg apuntando a una Suma).
                # QuickSight exige aplicar la función al origen base.
                return {"formula": f"{qs_agg}({base_col})", "base_col": base_col, "is_aggregated": True}
                
            return {"formula": f"{qs_agg}({inner_formula})", "base_col": base_col, "is_aggregated": True}
            
        else:
            # 🚀 LUIS FIX: Traducción de Funciones MSTR a Funciones QuickSight (Escalables)
            
            if self.func_name == "currentdate": 
                return {"formula": "now()", "base_col": "now()", "is_aggregated": False}
                
            if self.func_name == "year": 
                return {"formula": f"extract('YYYY', {inner_formula})", "base_col": base_col, "is_aggregated": is_child_agg}
                
            if self.func_name == "month": 
                # 🚀 LUIS FIX: truncDate mantiene el tipo DATETIME para ordenar cronológicamente (Ene, Feb, Mar...)
                # En la capa visual de QuickSight ya se le dará formato visual "MMM YYYY" (Apr 2026)
                return {"formula": f"truncDate('MM', {inner_formula})", "base_col": base_col, "is_aggregated": is_child_agg}
                
            if self.func_name == "todatetime": 
                # Escalable para cualquier reporte: 
                # Forzamos toString() para que no falle si la BD ya lo entrega como DATETIME, 
                # y luego lo parseamos con el formato ISO por defecto que QuickSight entiende.
                qs_formula = f"parseDate(toString({inner_formula}), 'yyyy-MM-dd HH:mm:ss')"
                return {"formula": qs_formula, "base_col": base_col, "is_aggregated": is_child_agg}
            
            if self.func_name == "dayofweek":
                return {"formula": f"extract('WD', {inner_formula})", "base_col": base_col, "is_aggregated": is_child_agg}
                
            # Fallback genérico para cualquier otra función
            return {"formula": f"{self.func_name}({inner_formula})", "base_col": base_col, "is_aggregated": is_child_agg}

class BinaryOpNode(ASTNode):
    def __init__(self, t):
        self.tokens = t[0]
        
    def resolve(self, ctx):
        res_left = self.tokens[0].resolve(ctx)
        formula_final = res_left["formula"]
        base_col = res_left["base_col"]
        is_agg = res_left["is_aggregated"]
        
        i = 1
        while i < len(self.tokens):
            op = self.tokens[i]
            res_right = self.tokens[i+1].resolve(ctx)
            
            # 🚀 LUIS FIX: Detección inteligente de métricas de %Participación
            # Si es una división y el denominador es un sumOver absoluto sobre la misma columna...
            if op == "/" and "sumOver" in res_right['formula'] and base_col == res_right['base_col']:
                # ...lo reemplazamos por el equivalente exacto y óptimo en QuickSight
                logger.info(f" 🚀 [AST] Detección de %Participación: Optimizando '{formula_final} / {res_right['formula']}' a percentOfTotal()")
                formula_final = f"percentOfTotal(sum({base_col}))"
                is_agg = True
            else:
                formula_final = f"({formula_final} {op} {res_right['formula']})"
                is_agg = is_agg or res_right["is_aggregated"]
                
            i += 2
            
        return {"formula": formula_final, "base_col": base_col, "is_aggregated": is_agg}

# =====================================================================
# ⚙️ 2. EL CONSTRUCTOR SINTÁCTICO (PyParsing)
# =====================================================================

class MstrToQuickSightTranslator:
    def __init__(self):
        logger.info("⚙️ [INIT] Construyendo Compilador AST basado en Nodos con Descenso Recursivo...")
        
        LBRACK, RBRACK = pp.Suppress("["), pp.Suppress("]")
        LPAREN, RPAREN = pp.Suppress("("), pp.Suppress(")")
        
        basura_conocida = pp.Literal("{~+}") | pp.Literal("@ID")
        ruido_basura = pp.Suppress(pp.ZeroOrMore(basura_conocida))

        tag_pre_parser = pp.Optional(pp.Suppress("<") + pp.CharsNotIn(">")("tag_pre_content") + pp.Suppress(">"))
        tag_post_parser = pp.Optional(pp.Suppress("<") + pp.CharsNotIn(">")("tag_post_content") + pp.Suppress(">"))
        tag_auto = pp.Optional(pp.Literal("{@auto}")("es_absoluto"))
        
        self.expresion = pp.Forward()
        numero = pp.pyparsing_common.number().setParseAction(lambda t: LiteralNode(t[0]))
        texto = (pp.QuotedString("'", unquoteResults=False) | pp.QuotedString('"', unquoteResults=False)).setParseAction(lambda t: LiteralNode(t[0]))
        
        columna_con_corchetes = LBRACK + pp.CharsNotIn("]")("nombre_comercial") + RBRACK + ruido_basura
        
        funciones_excluidas = "Sum Count Avg Min Max Average NullToZero ZeroToNull Concat ToString ToDateTime CurrentDate Year Month Day DayOfWeek If Case".split()
        kw_excluidas = pp.MatchFirst([pp.CaselessKeyword(k) for k in funciones_excluidas])
        
        columna_sin_corchetes = ~kw_excluidas + pp.Word(pp.alphas, pp.alphanums + "_ ")("nombre_comercial") + ruido_basura
        
        columna = columna_con_corchetes | columna_sin_corchetes
        columna.setParseAction(lambda t: ColumnNode(t.nombre_comercial))
        
        nombres_funciones = kw_excluidas
        argumentos = pp.delimitedList(self.expresion, delim=",")
        
        funcion = nombres_funciones("func") + tag_pre_parser + ruido_basura + LPAREN + pp.Optional(argumentos)("args") + RPAREN + ruido_basura + tag_post_parser + tag_auto + ruido_basura
        funcion.setParseAction(self._crear_nodo_funcion)

        operando = funcion | columna | numero | texto
        expresion_matematica = pp.infixNotation(operando, [
            (pp.oneOf('* /'), 2, pp.opAssoc.LEFT, lambda t: BinaryOpNode(t)),
            (pp.oneOf('+ -'), 2, pp.opAssoc.LEFT, lambda t: BinaryOpNode(t)),
            (pp.oneOf('= > < >= <= <> !='), 2, pp.opAssoc.LEFT, lambda t: BinaryOpNode(t)),
        ])
        
        self.expresion <<= expresion_matematica

    def _crear_nodo_funcion(self, t):
        is_absolute = bool(t.get("es_absoluto"))
        filter_guid = None
        for tag in [t.get("tag_pre_content"), t.get("tag_post_content")]:
            if tag:
                ts = str(tag).strip()
                if len(ts) == 32 and "=" not in ts: filter_guid = ts
        
        args = list(t.args) if t.args else []
        return FunctionNode(t.func, args, is_absolute, filter_guid)

    def resolver_formula(self, formula_str: str, global_symbol_table: dict, global_json: dict, dataset_lookup_local: dict = None) -> dict:
        if not formula_str:
            return {"is_calculated_field": False}

        # 1. Construir índice inverso seguro
        name_to_guid = {}
        for guid, data in global_symbol_table.items():
            name_to_guid[data["name"].lower()] = guid
            if data.get("physical_name"):
                name_to_guid[data["physical_name"].lower()] = guid

        # 2. 🚀 INYECTAR EL PARSER AL CONTEXTO (Permite descender por el árbol)
        ctx = SemanticContext(global_symbol_table, name_to_guid, global_json, self.expresion, dataset_lookup_local)
        
        try:
            ast_root = self.expresion.parseString(str(formula_str).strip(), parseAll=True)[0]
            resultado = ast_root.resolve(ctx)
            
            return {
                "is_calculated_field": True,
                "quicksight_formula": resultado["formula"],
                "base_col": resultado["base_col"],
                "is_aggregated": resultado["is_aggregated"],
                "dependencies_guids": list(ctx.deps)
            }
            
        except Exception as e:
            logger.error(f"❌ [AST] Fallo compilando fórmula: {formula_str}. Detalle: {e}")
            raise e