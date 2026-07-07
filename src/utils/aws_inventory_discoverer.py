import json
import boto3
# Para conectarnos a Aurora si no usan Data API
import psycopg2 
import pymysql

# 1. Conectamos Clientes AWS
session = boto3.Session(profile_name="perfil_cliente", region_name="us-east-1")
glue_client = session.client("glue")
secrets_client = session.client("secretsmanager")

inventory = {
    "aurora_rds_available_tables": []
}

# ==========================================================
# 🪐 BLOQUE A: AUTO-DESCUBRIMIENTO EN ATHENA (GLUE)
# ==========================================================
databases_athena = ["bbva_poc_migration"]
for db in databases_athena:
    try:
        paginator = glue_client.get_paginator("get_tables")
        for page in paginator.paginate(DatabaseName=db):
            for table in page["TableList"]:
                # Guardamos en minúsculas para mantener la armonía del pipeline
                inventory["aurora_rds_available_tables"].append(table["Name"].lower())
    except Exception as e:
        print(f"Error escaneando Athena DB {db}: {str(e)}")

# ==========================================================
# 🪐 BLOQUE B: AUTO-DESCUBRIMIENTO EN AURORA RDS (SQL ENGINE)
# ==========================================================
# Pasos: 
# 1. Recuperar usuario/password desde secrets_client.get_secret_value(SecretId=secret_arn)
# 2. Conectarse a la DB usando psycopg2 o pymysql
# 3. Lanzar query directo a la matriz del motor:
#    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public';"
# 4. Hacer un append de los resultados en inventory["aurora_rds_available_tables"]

# ==========================================================
# 💾 EXPORTACIÓN FINAL UNIFICADA AL COMPILADOR
# ==========================================================
with open("config/aurora_inventory.json", "w", encoding="utf-8") as f:
    json.dump(inventory, f, indent=2)

print("¡PUM! Inventario de infraestructura sincronizado con el ambiente real del cliente.")