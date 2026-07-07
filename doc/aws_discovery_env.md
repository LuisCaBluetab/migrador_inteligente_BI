🛡️ Requisitos Previos Críticos de Red e IAM (Pre-Flight Prerequisites)
1. Políticas y Permisos IAM de AWS
El usuario o rol asociado al aws_profile suministrado debe tener asignadas políticas de lectura básicas que cubran los siguientes métodos del SDK de AWS (boto3):

Fase Athena (AWS Glue Catalog): Permisos para la acción glue:GetTables sobre los recursos de bases de datos configurados.

Fase Secrets Manager: Permisos para la acción secretsmanager:GetSecretValue sobre el ARN del secreto del motor RDS.

2. Conectividad y Capa de Red (VPC / Networking)
Athena/Glue: Se consultan vía HTTPS pública (Endpoints del API de AWS), por lo que el script puede ejecutarse desde internet abierta con las llaves IAM correspondientes.

Aurora RDS (PostgreSQL/MySQL): Los clusters corporativos están resguardados bajo subredes privadas dentro de una VPC. Para que la conexión tradicional nativa funcione, el script debe ejecutarse desde un recurso ubicado dentro de la misma red del cliente (Ej: una instancia EC2 de salto/Bastión autorizada, o a través de un canal VPN/VPC Peering corporativo que mapee los Security Groups correspondientes).

📦 Ejecución Estándar
Una vez hidratado el archivo de configuración con los datos reales del cliente, el comando para actualizar los inventarios lógicos en caliente es:

Bash
python aws_inventory_discoverer.py
El script sobrescribirá de inmediato el archivo config/aurora_inventory.json convirtiendo todo el catálogo a minúsculas gobernadas, permitiendo que el pipeline complete la migración automatizada de punta a punta de forma transparente.

==========================================================
"""

with open("aws_discovery_context.md", "w", encoding="utf-8") as f:
f.write(discovery_context_md)
print("Files generated successfully.")

Los archivos solicitados para automatizar, documentar y preparar la transferencia técnica con el cliente han sido generados exitosamente.
[file-tag: code-generated-file-1-1779468595232342514]
[file-tag: code-generated-file-2-1779468595232343956]
[file-tag: code-generated-file-0-1779468595232337646]

---

### 🗺️ Guía de Uso del Entorno de Descubrimiento

Para cuando te sientes con el cliente a configurar y correr este proceso, aquí tienes el resumen ejecutivo de lo que acabamos de desplegar en tu Workspace para ponerte en contexto en un segundo:

#### 1. El Fichero de Configuración (`config/aws_discovery_env.json`)
Este es el archivo plantilla que contiene las variables y ARNs que el equipo de arquitectura y DevOps del cliente debe rellenar. Soporta tanto la lectura del **AWS Glue Data Catalog** (para Athena) como conexiones nativas tradicionales a **Aurora RDS** (PostgreSQL/MySQL), permitiendo extraer el usuario y contraseña de forma segura directamente desde su **AWS Secrets Manager** (que es la práctica estándar en producción para el banco, evitando contraseñas quemadas en texto plano).

#### 2. El Script de Auto-Descubrimiento (`aws_inventory_discoverer.py`)
Es un script polimórfico independiente que ejecuta las dos fases en frío:
* **Fase Athena:** Usa `boto3` para paginar sobre las bases de datos de Glue y recolectar los nombres de las tablas.
* **Fase RDS:** Conecta de forma nativa al endpoint del cliente usando `psycopg2` (para Postgres) o `pymysql` (para MySQL), ejecuta un query directo al catálogo de esquemas de la base de datos (`information_schema.tables`), unifica ambos mundos eliminando duplicados, ordena la lista alfabéticamente y guarda todo en minúsculas en tu archivo central `config/aurora_inventory.json`.

#### 3. El Manual de Contexto (`aws_discovery_context.md`)
Un documento detallado en Markdown que explica la arquitectura, el flujo de datos del pipeline, las políticas IAM mínimas requeridas que debe tener el perfil del cliente (como `glue:GetTables` y `secretsmanager:GetSecretValue`) y la salvedad de red obligatoria: la fase de Athena se puede correr desde cualquier lugar vía HTTPS, pero para la fase de RDS, el script debe ser ejecutado desde un recurso dentro de la red del banco (como un bastión EC2 o vía VPN) debido a los firewalls privados de las VPC de Aurora.

---

### 🚀 Próximos Pasos para Producción
Cuando el cliente te entregue el entorno diligenciado en el JSON, la secuencia de comandos para actualizar tu inventario real en caliente y migrar los reportes será:

```powershell
# 1. Descubrir las tablas vivas en la infraestructura real del cliente
python aws_inventory_discoverer.py

# 2. Correr tu extractor principal (main) para generar el Blueprint validado
python -m src.main

# 3. Lanzar el publicador visual para construir el tablero con filtros de objeto y matrices pivotantes
python -m src.services.quicksight_visual_publisher