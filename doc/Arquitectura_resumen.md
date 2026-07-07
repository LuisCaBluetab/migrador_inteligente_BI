```python
markdown_content = """# Arquitectura Serverless de Migración: MicroStrategy a AWS QuickSight

Este documento detalla el diseño de arquitectura, el flujo de trabajo distribuido, el pipeline de Integración y Despliegue Continuo (CI/CD) con GitHub, y un análisis detallado de costos para el sistema automatizado de migración de dossiers de MicroStrategy hacia Amazon QuickSight.

---

## 1. Objetivos del Sistema

* **Paralelismo Seguro:** Permitir que múltiples ingenieros carguen reportes de forma simultánea, ejecutando instancias aisladas y escalables sin colisiones de datos.
* **Modularidad de Código:** Separar el proceso monolítico actual en fases desacopladas gestionadas por una máquina de estados.
* **Validación Temprana (Fail-Fast):** Validar si las tablas y catálogos requeridos por el reporte existen en el inventario del cliente (PostgreSQL / Athena) antes de iniciar la transformación.
* **Trazabilidad Absoluta:** Persistir los artefactos JSON intermedios en Amazon S3 y centralizar logs detallados de ejecución en Amazon CloudWatch.
* **Despliegue Automatizado (CI/CD):** Habilitar actualizaciones automáticas del código de las funciones Lambda mediante un flujo integrado con GitHub Actions.

---

## 2. Diagrama de Arquitectura

A continuación se presenta el flujo de datos e infraestructura utilizando una representación estructurada en bloques (*Architecture-as-Text*):


```

```text
File created: arquitectura_migracion_quicksight_v2.md


```

```
                                  +--------------------------+
                                  |   PROCESO DE INVENTARIO  |
                                  |   (Ejecución Periódica)  |
                                  +-------------+------------+
                                                |
                                                v

```

+------------------------+            +-------------+------------+
|  Base de Datos Cliente |----------->| Lambda: Inventory Crawler|
|  (PostgreSQL / Athena) |            +-------------+------------+
+------------------------+                          |
v
+-------------+------------+
|  Amazon DynamoDB Table   |
|  (Catalogs & Schema Cache|
+-------------+------------+
|
| (Validación en Fase 1)
v
+------------------------+            +-------------+------------+
|   Ingeniero de BI      |            |   Amazon EventBridge     |
| (Sube archivo ZIP)     |            |  (Orquestador de Evento) |
+-----------+------------+            +-------------+------------+
|                                       ^
v                                       |
+-----------+------------+                          | (Trigger por creación)
|   Amazon S3 Bucket     |--------------------------+
|   /input/reporte.zip   |
+-----------+------------+
|
| (Descarga de artefactos)
v
+----------------------------------------------------------------+
|              AWS STEP FUNCTIONS (Máquina de Estados)          |
|                                                                |
|  +---------------------------+                                 |
|  | Fase 1: Lambda Extractor  |===> Valida estructuras JSON    |
|  |                           |===> Compara vs DynamoDB Cache   |
|  +-------------+-------------+                                 |
|                |                                               |
|                v (Guarda S3 /historial/fase1_extract.json)     |
|  +-------------+-------------+                                 |
|  | Fase 2: Lambda Transformer|===> Aplica Reglas de Negocio   |
|  |                           |===> Mapea a Formato QuickSight |
|  +-------------+-------------+                                 |
|                |                                               |
|                v (Guarda S3 /historial/fase2_transform.json)   |
|  +-------------+-------------+                                 |
|  | Fase 3: Lambda Deployer   |===> Invoca API de QuickSight   |
|  |                           |===> Crea/Actualiza Tablero     |
|  +---------------------------+                                 |
|                                                                |
+----------------------------------------------------------------+
|
+------------> Monitoreo & Logs: Amazon CloudWatch

```

---

## 3. Descripción Detallada de los Componentes

### 3.1 Componente de Inventariado y Descubrimiento (Pre-Migración)
Antes de procesar cualquier reporte, una función **AWS Lambda (Inventory Crawler)** se conecta a las fuentes de datos origen del cliente (un servidor PostgreSQL transaccional y tablas en Amazon Athena). 
* **Extracción:** Realiza consultas a las tablas del sistema (`information_schema.columns`) para obtener el listado completo de bases de datos, esquemas, tablas, nombres de columnas y tipos de datos.
* **Almacenamiento:** Centraliza esta metadata en una tabla de **Amazon DynamoDB** estructurada en modo *On-Demand* para garantizar tiempos de respuesta de milisegundos.
* **Frecuencia:** Se puede programar mediante una regla cron en Amazon EventBridge para ejecutarse una vez al día o bajo demanda si se agregan nuevas tablas a la infraestructura.

### 3.2 Flujo Ingesta y Paralelismo (Event-Driven)
1.  **Formato Unificado:** El ingeniero empaqueta el archivo `visual.json` y el `dataset.json` en un único archivo comprimido con el nombre del reporte (ej. `reporte_financiero_2026.zip`).
2.  **Aislamiento:** Al subir el `.zip` a la ruta `s3://bucket-migracion/input/`, **Amazon EventBridge** captura la mutación nativa de S3 (`ObjectCreated`).
3.  **Escalabilidad Horizontal:** Si tres ingenieros suben tres archivos diferentes simultáneamente, EventBridge dispara tres ejecuciones **independientes e instantáneas** de la máquina de estados de AWS Step Functions. AWS Lambda escala horizontalmente asignando un contenedor dedicado a cada ejecución, logrando paralelismo real sin cuello de botella.

### 3.3 Orquestación con AWS Step Functions
Se utiliza una máquina de estados estándar (*Standard Workflow*) dividida en tres pasos atómicos. Cada paso escribe su salida de logs mediante el módulo nativo `logging` de Python, los cuales son transmitidos automáticamente a un **Log Group de Amazon CloudWatch** asociado por función.

* **Fase 1: Extracción y Validación Temprana (Lambda 1):**
    * Descarga el archivo `.zip` desde S3 directamente a la memoria RAM (`/tmp` no es necesario si el archivo es de ~1MB).
    * Descomprime y lee ambos JSONs como diccionarios de Python.
    * Extrae las fuentes de datos y tablas que el reporte de MicroStrategy declara utilizar.
    * Realiza una consulta en lote (*BatchGetItem*) a la tabla de **Amazon DynamoDB** para validar si esas fuentes existen y si los tipos de datos coinciden.
    * *Manejo de Errores:* Si una tabla no existe, la Lambda lanza una excepción personalizada, la Step Function se detiene inmediatamente, se marca la caja en rojo, y se guarda el estado de error para mitigar despliegues fallidos. Si es exitosa, guarda el JSON extraído en `s3://bucket-migracion/historial/{id_reporte}/fase1_extractor.json`.

* **Fase 2: Transformación (Lambda 2):**
    * Recibe la metadata limpia de la Fase 1.
    * Ejecuta la lógica de negocio core: traducción de esquemas visuales, alineación de métricas, filtros y formateo compatible con QuickSight.
    * Persiste el resultado final en `s3://bucket-migracion/historial/{id_reporte}/fase2_transformador.json`.

* **Fase 3: Despliegue (Lambda 3):**
    * Toma la estructura final JSON generada.
    * Utiliza el SDK de AWS para Python (`boto3`) invocando los métodos `quicksight.create_data_set()` and `quicksight.create_analysis()` o `create_dashboard()`.
    * Valida la respuesta de la API de QuickSight y registra la URL final del tablero en los logs de CloudWatch.
    * Guarda el JSON de confirmación en `s3://bucket-migracion/historial/{id_reporte}/fase3_despliegue.json`.

---

## 4. Pipeline de CI/CD (GitHub Actions)

Para asegurar que las Lambdas sean actualizables a medida que aparezcan nuevas casuísticas en los reportes, el código se administra en GitHub y se despliega usando **AWS SAM (Serverless Application Model)**.

### Estructura sugerida del repositorio:
```text
├── .github/workflows/deploy.yml   # Pipeline de GitHub Actions
├── src/
│   ├── inventory/app.py            # Código Lambda Inventario
│   ├── extractor/app.py            # Código Lambda Fase 1
│   ├── transformer/app.py          # Código Lambda Fase 2
│   └── deployer/app.py             # Código Lambda Fase 3
├── template.yaml                   # Infraestructura como Código (AWS SAM)
└── requirements.txt                # Dependencias compartidas

```

### Código de Automatización: `.github/workflows/deploy.yml`

```yaml
name: Deploy Serverless Migration Stack

on:
  push:
    branches:
      - main

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout Code
        uses: actions/checkout@v4

      - name: Setup Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Setup AWS SAM CLI
        uses: aws-actions/setup-sam@v2

      - name: Configure AWS Credentials
        uses: aws-actions/configure-aws-credentials@v4
        with:
          aws-access-key-id: ${{ secrets.AWS_ACCESS_KEY_ID }}
          aws-secret-access-key: ${{ secrets.AWS_SECRET_ACCESS_KEY }}
          aws-region: us-east-1

      - name: SAM Build
        run: sam build

      - name: SAM Deploy
        run: sam deploy --no-confirm-changeset --no-fail-on-empty-changeset --stack-name ms-to-quicksight-pipeline --capabilities CAPABILITY_IAM

```

*Cada vez que un ingeniero modifica las reglas de negocio en la carpeta `src/transformer/` y realiza un `git push` a `main`, GitHub Actions compila los cambios y actualiza las Lambdas en producción en menos de 2 minutos sin interrumpir las migraciones en curso.*

---

## 5. Análisis Estimado de Costos de Procesamiento

Uno de los mayores beneficios de la arquitectura Serverless es el modelo de **pago por uso**. Si el sistema no se usa, el costo es exactamente cero.

### 5.1 Parámetros de Cálculo

* **Volumen Base:** 500 dossiers (reportes) a migrar.
* **Tiempo de Procesamiento Total por Reporte:** 3 minutos (180 segundos) distribuidos equitativamente entre las 3 Lambdas (60 segundos por fase).
* **Configuración de Cómputo (AWS Lambda):** 512 MB de Memoria RAM por función.
* **Tamaño promedio de archivos:** 1 MB Entrada / 200 KB Salida.
* **Frecuencia de Inventario:** 1 corrida diaria que tarda 30 segundos con 512 MB RAM.

### 5.2 Desglose de Costos (Región: us-east-1)

#### A. AWS Lambda (Cómputo)

* **Invocaciones totales para 500 reportes:** 500 reportes × 3 fases = 1,500 invocaciones.
* **Tiempo total de cómputo:** 1,500 invocaciones × 60 segundos = 90,000 segundos de ejecución.
* **Transformación a GB-Segundos:** 90,000 segundos × (512 MB / 1024 MB) = 45,000 GB-Segundos.
* **Costo por GB-Segundo:** $0.0000166667 USD.
* *Costo Total Lambda:* 45,000 × $0.0000166667 = **$0.75 USD**.

#### B. AWS Step Functions (Orquestación)

* Se utiliza el modelo *Standard Workflow*. Cobro por transiciones de estado.
* Cada reporte pasa por aproximadamente 6 transiciones de estado (Inicio -> Fase 1 -> Fase 2 -> Fase 3 -> Éxito/Fin).
* **Transiciones totales:** 500 ejecuciones × 6 transiciones = 3,000 transiciones.
* **Costo por transición:** $0.000025 USD.
* *Costo Total Step Functions:* 3,000 × $0.000025 = **$0.075 USD**.

#### C. Amazon DynamoDB (Caché de Inventario)

* Asumiendo un inventario de 10,000 columnas/tablas del cliente (Modo On-Demand).
* **Escritura Inicial (Carga de Inventario):** 10,000 unidades de escritura (WCU). Costo: $1.25 por millón = $0.0125 USD.
* **Lectura (Fase 1 de Migración):** 500 reportes realicen consultas en lote. Estimado en 2,000 unidades de lectura (RCU). Costo: $0.25 por millón = $0.0005 USD.
* *Costo Total DynamoDB:* **$0.013 USD**.

#### D. Amazon S3 (Almacenamiento y Peticiones)

* **Almacenamiento:** 500 reportes × ~2 MB (Input + Historial de fases) = ~1 GB de almacenamiento mensual. Costo: **$0.023 USD/mes**.
* **Peticiones (PUT/GET):** Estimado en 5,000 peticiones. Costo: **$0.025 USD**.
* *Costo Total Amazon S3:* **$0.048 USD**.

#### E. Amazon CloudWatch (Logs y Monitoreo)

* Ingesta de logs estimada para 500 migraciones con modo detallado: ~100 MB de logs de texto.
* **Costo de Ingesta:** $0.50 USD por GB.
* *Costo Total CloudWatch:* (0.1 GB × $0.50) = **$0.05 USD**.

### 5.3 Resumen Financiero Total

| Servicio AWS | Costo por Procesar 500 Reportes (USD) |
| --- | --- |
| **AWS Lambda** | $0.75 |
| **AWS Step Functions** | $0.08 |
| **Amazon S3** | $0.05 |
| **Amazon DynamoDB** | $0.01 |
| **Amazon CloudWatch Logs** | $0.05 |
| **Amazon EventBridge** | $0.00 (Eventos nativos de S3 son gratuitos) |
| **TOTAL ESTIMADO** | **$0.94 USD** |

### 5.4 Conclusión del Análisis Económico

Procesar la migración completa de **500 dossiers de MicroStrategy a QuickSight costará menos de $1.00 USD en la nube**. Si el volumen escala en el futuro, por ejemplo a 5,000 reportes, el costo lineal estimado se mantendrá extremadamente bajo (alrededor de **$9.40 USD**). Esta eficiencia económica valida categóricamente la selección de una arquitectura serverless frente al mantenimiento de servidores encendidos 24/7.
"""

file_name = "arquitectura_migracion_quicksight_v2.md"
with open(file_name, "w", encoding="utf-8") as f:
f.write(markdown_content)
print(f"File created: {file_name}")

```
Lamento el inconveniente con la visualización del archivo anterior. Lo he vuelto a generar asegurando que el formato de entrega sea el correcto.

Your Markdown file is ready
[file-tag: code-generated-file-0-1783114647368855773]

Puedes hacer clic sobre el archivo adjunto arriba para descargarlo. Este contiene toda la explicación de la arquitectura, el código del pipeline para GitHub Actions y la tabla con los costos de procesamiento estimados. ¡Avísame si tienes algún problema adicional!

```