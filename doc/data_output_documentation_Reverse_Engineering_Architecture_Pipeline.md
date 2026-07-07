# Documentación de Arquitectura de Migración: Motor de Ingeniería Semántica y Linaje (`main.py`)

Este documento actúa como la especificación contractual y lógica del **Motor de Migración Unificado (Capa Core: `main.py`)**. Está diseñado para proporcionar contexto técnico absoluto a ingenieros y agentes de IA encargados de la factoría de migración masiva de los **600 reportes** desde MicroStrategy (Dossiers y Documentos RSD) hacia la infraestructura analítica gobernada en **AWS QuickSight (Caché SPICE sobre Aurora PostgreSQL / Athena)**.

---

## 1. Inventario y Especificación de Funciones Forenses

El script implementa una arquitectura desacoplada basada en barreras de extracción recursivas, análisis sintáctico-gramatical y puentes conectores de metadatos. A continuación se detallan todas las funciones del pipeline:

### `cargar_config_externa(file_name: str) -> Dict[str, Any]`
* **Propósito:** Hidratar las variables globales del motor con la verdad de la infraestructura en AWS.
* **Lógica:** Accede al directorio `config/` y levanta archivos JSON clave. Carga:
    * `aws_infrastructure.json`: ID de cuenta AWS, región base y ARNs de Data Sources QuickSight.
    * `aurora_inventory.json`: Listado físico de tablas aprovisionadas en las instancias de RDS Aurora.
    * `cube_overrides.json`: Mapeos forzados de queries SQL personalizados para cubos complejos en memoria.
* **Caso Atípico:** Si el archivo no existe, la función captura el error en log, retorna un diccionario vacío y el pipeline aplica fallbacks genéricos o ARNs por defecto para evitar la interrupción del proceso.

### `encontrar_todos_los_datasets(nodo: Any) -> Dict[str, Any]`
* **Propósito:** Escáner Agnóstico de Fuentes. Localiza bloques de orígenes de datos sin importar el nivel de anidamiento dentro del árbol JSON de MicroStrategy.
* **Lógica:** Algoritmo recursivo profundo (*Deep-Traversal*). Si el nodo actual es un diccionario y contiene la clave `"datasets"`, extrae y consolida sus elementos internos (`mx` para métricas, `att` para atributos). Si encuentra listas u otros diccionarios, se sumerge de forma iterativa.

### `resolver_columna_y_funcion_recursiva(formula_str: str, local_mx_map: dict, fields_lista: list) -> tuple`
* **Propósito:** Compilador Gramatical Semántico. Desenrolla expresiones complejas con directivas avanzadas de MicroStrategy (ej: `Count<UseLookup...>(Interactionid@ID){~+}`) para mapearlas contra el nombre físico de Aurora.
* **Lógica:** 1.  Aplica una expresión regular robusta `(\w+)(?:<.*?>)?\(([^@\s\)]+)(?:@\w+)?\)` para aislar la función (ej: `Count`) y el token interno del objeto comercial (ej: `Interactionid`).
    2.  Traduce funciones nativas de MicroStrategy a agregaciones ANSI SQL de QuickSight (`COUNT`, `AVERAGE`, `SUM`, `MIN`, `MAX`).
    3.  **Luis Fix Secuencial:** Barre la lista real de campos ya poblados (`fields_lista`). Si el token comercial coincide con el nombre comercial (`name`) o físico (`physical_name`), devuelve de inmediato la agregación y la columna de Aurora.
    4.  Si el token interno corresponde a otra métrica compuesta dentro de `local_mx_map`, se invoca recursivamente a sí misma hasta llegar a la columna de hechos raíz.
* **Caso Atípico:** Expresiones de división pura (como `[A] / [B]`) son forzadas automáticamente al tag semántico `AVERAGE`. Si la expresión no tiene correspondencia, retorna `("SUM", "unknown")`.

### `descubrir_nombre_columna_forense(...) -> Optional[str]`
* **Propósito:** Rastreador de Linaje Alternativo. Cuando el ID comercial no tiene match directo, interroga al catálogo relacional local, tokens analíticos CSI y pases de queries SQL de MicroStrategy.
* **Lógica:**
    * *Ruta Catálogo:* Busca el identificador de formulario (`cid`) dentro del árbol relacional y extrae la columna física real (`cln`).
    * *Ruta CSI Log:* Aplica regex `\[Nombre\]@\[Columna\]` sobre el log analítico embebido.
    * *Ruta SQL Pass:* Busca expresiones de proyección explícita como `"a11"."columna_real" AS "alias"`.

### `detectar_si_es_cubo_mstr(raw_json: dict) -> bool`
* **Propósito:** Identificador de Tipología de Fuente.
* **Lógica:** Recorre el JSON buscando la directiva de motor en memoria de MicroStrategy: `xt == 368`. Si la localiza, clasifica la fuente como un Cubo Inteligente.

### `extraer_tabla_y_esquema_de_cubo(raw_json: dict) -> tuple`
* **Propósito:** Extractor de Metadatos Físicos de Cubos.
* **Lógica:** Busca los nodos estructurales de origen del cubo (`srce`), extrayendo el nombre de la tabla de la base de datos (`tbn` o `tbal`) y su espacio de nombres o esquema (`ns`), usualmente resolviendo a `public`.

### `extraer_mapa_gsi_desde_data(nodo) -> dict` / `extraer_mapa_vftext_desde_data(nodo) -> dict`
* **Propósito:** Extractores de Matrices de Gráficos y Filtros.
* **Lógica:** Extraen el nodo `gsi` (posición de campos en filas/columnas del visual) y `vftext` (fórmulas textuales de filtros interactivos aplicados por la interfaz de MicroStrategy).

### `encontrar_metadata_campo(...) -> dict`
* **Propósito:** Validador Semántico Local. Cruza un ID o nombre comercial contra el diccionario de búsqueda global para clasificar el objeto en `DIMENSION` o `MEASURE` y extraer su columna analítica asociada.

### `extraer_json_de_html(text: str) -> Optional[str]`
* **Propósito:** Decoupler de Maquetas Web.
* **Lógica:** Identifica la variable JavaScript corporativa `docModelData:` dentro de los archivos HTML exportados de MicroStrategy Web y extrae el string puro del JSON balanceando las llaves `{}` de apertura y cierre.

---

## 2. Flujo Secuencial del Pipeline Semántico (Orden Invertido)

Para blindar la consistencia contractual del Blueprint y evitar campos huérfanos, el motor ejecuta un flujo secuencial rigurosamente ordenado:

```
[Inicio Pipeline]
       │
       ▼
1. Carga de Configuraciones Externas (AWS, Aurora RDS, Cube Overrides)
       │
       ▼
2. Escaneo y Bundle de Maquetas Visuales (.json / .html) por Report ID (oid)
       │
       ▼
3. Inicialización del Dossier y Clasificación de Objeto (DOSSIER o DOCUMENT)
       │
       ▼
4. PASO 1 (LUIS FIX SECUENCIAL): Ingesta analítica previa de Métricas Derivadas
   │  ↳ Recorre 'datasets_root' antes que el layout visual.
   │  ↳ Ejecuta 'resolver_columna_y_funcion_recursiva' contra el ADN de Aurora.
   │  ↳ Genera el mapa analítico 'user_derived_metrics' e inyecta campos en caliente en el pool.
       │
       ▼
5. PASO 2: Extracción y Parseo de Componentes Visuales del Layout (Gráficos/Grillas)
       │
       ▼
6. PASO 3: Enriquecimiento Semántico e Intercepción Visual de Ejes
   │  ↳ Mapea ejes 'x_axis' e 'y_axis'.
   │  ↳ Cruza 'visual_field_id' contra el mapa 'user_derived_metrics' poblado en el Paso 4.
   │  ↳ Reemplaza marcadores "unknown" por la columna física relacional y función calculada real.
       │
       ▼
7. PASO 4: Escáner Forensic-Scanner de Selectores Interactivos (111) y Textos (106)
       │
       ▼
8. PASO 5: Consolidación, Resumen de Validación de Catálogo (Glue) y Serialización del Blueprint
       │
       ▼
  [Fin JSON]
```

---

## 3. Matriz de Búsqueda, Mapeo e Inyección de Metadatos

Esta matriz detalla qué busca el motor, dónde reside la información originalmente en MicroStrategy, cómo se transforma y el tratamiento ante excepciones:

| Elemento Semántico | Ubicación en MicroStrategy de Origen | Método de Extracción / Regla de Negocio | Campo Destino en Blueprint | Comportamiento en Casos Atípicos (Edge Cases) |
| :--- | :--- | :--- | :--- | :--- |
| **Métrica de Usuario Derivada** | Nodo `datasets -> {ds_id} -> mx` donde `um: true`. Contiene fórmula nativa en atributo `f`. | Parseo por regex de la propiedad `f`. Sincroniza funciones de agregación (`Count` $ightarrow$ `COUNT`). | `report_datasets_pool -> user_derived_metrics` | Si el token no tiene equivalencia física en Aurora, devuelve `"unknown"` y frena la inyección para proteger el JSON. |
| **Medida Usada en Gráfico** | Layout de la hoja $ightarrow$ Unidad Visual $ightarrow$ Eje Vertical `y_axis`. | **Mapeo Cruzado por Identificador:** Toma el `visual_field_id` e intercepta el mapa `user_derived_metrics`. | `chapters -> pages_structure -> measures_used -> physical_column_source` | Si no es una métrica de usuario, consulta a la base de datos RDS. Si sigue sin resolverse, se cataloga provisionalmente como `"unknown"`. |
| **Filtros Ocultos / Panel** | Unidades del Layout $ightarrow$ Propiedad interna `vftext` o nodo raíz `efs`. | Barrido de strings por expresiones lógicas. Regex captura variables entre llaves `{Campo}` y las cruza contra el lookup. | `report_datasets_pool -> fields` (Auto-inyección por demanda) | Si el filtro invoca un campo ausente en el query base, el inyector muta el payload de QuickSight agregándolo como tipo `STRING`. |
| **Selectores Interactivos (111)** | Layout del Layout $ightarrow$ `units` con propiedad de tipo `t: 111`. | Extrae `srcid` (campo origen) y `multi` (indica si es multi-selección). Escanea el CSI log asociado al selector. | `chapters -> pages_structure -> FILTER_CONTROL` | Si el selector está en la barra superior común de la hoja, el motor lo replica de forma elástica en todas las páginas asociadas del capítulo. |
| **Eje de Apertura (Color/Leyenda)** | Layout de MicroStrategy $ightarrow$ Unidad $ightarrow$ Nodo `gsi -> cols` o `gsi -> rows`. | Detecta si los atributos lúdicos están posicionados en la dimensión opuesta al eje X tradicional del gráfico. | `chapters -> pages_structure -> dimensions_used -> axis: "COLUMN"` | Si el nodo `gsi` está corrupto o ausente debido a una versión web vieja de MicroStrategy, se asigna por defecto el rol de eje de fila `"ROW"`. |

---

## 4. Gestión Resiliente de Casos Atípicos (Edge Cases)

Para garantizar la estabilidad industrial del pipeline a lo largo de la factoría de **600 reportes**, el script implementa compuertas de contingencia automatizadas:

1.  **HTML Dumps (Estructuras RSD Document):** Si el motor detecta que el archivo de entrada no es un JSON puro sino una maqueta web `.html` (Documento RSD), activa el módulo forense `extraer_json_de_html`, purga los caracteres de escape web con sanitización de barras invertidas, crea un archivo volátil temporal e inicializa el pipeline tipificándolo de forma automática como `mstr_object_type: "DOCUMENT"`.
2.  **Cubos Inteligentes en Memoria:** Cuando el origen de datos es un cubo en memoria de MicroStrategy, el campo `raw_sql` del query de origen ANSI-SQL no existe. El motor intercepta este comportamiento, inyecta por metadatos un query virtual generalizado `SELECT * FROM schema.table` y asume que el modo de importación elástica hacia AWS QuickSight debe ser obligatoriamente **`SPICE` (In-Memory)** para emular el comportamiento original.
3.  **Puente de Auto-Inyección de Campos Ausentes:** Si un control visual o filtro del Layout demanda una columna relacional base que no fue declarada en el dataset original del cubo, el script activa una inyección reactiva en caliente (`🧬 [METADATA-INJECTION]`). Esto significa que expande dinámicamente tanto la lista de `fields` lógicos en el Blueprint como el nodo físico **`PhysicalTableMap.CustomSql.Columns`**, garantizando que cuando el publicador consuma el contrato, el query hacia AWS Aurora ya porte la columna física requerida para evitar cajas grises vacías en producción.

---

### 💡 Directiva para Agentes de IA
*Este archivo Markdown representa el mapa de la verdad de la compilación semántica. Cada vez que un agente de visuales o datasets intente desplegar componentes en AWS QuickSight, debe validar su estructura visual estrictamente contra el nodo `report_datasets_pool` consolidado e hidratado en este paso por el motor.*
