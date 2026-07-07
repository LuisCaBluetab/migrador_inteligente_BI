import os
import sys
import re
from pathlib import Path
import pandas as pd
import boto3
from botocore.exceptions import ClientError

# ==========================================================
# 🔐 EXTRACCIÓN SEGURA DE INFRAESTRUCTURA AWS
# ==========================================================
BUCKET_NAME = os.getenv("S3_BUCKET_NAME")
AWS_PROFILE = os.getenv("AWS_PROFILE", "258827140833_PowerUserAccess")

if not BUCKET_NAME:
    print("❌ ERROR DE CONFIGURACIÓN: Falta la variable de entorno 'S3_BUCKET_NAME'.")
    print("👉 Ejecuta en tu PowerShell: `$env:S3_BUCKET_NAME='tu-nombre-de-bucket'`")
    sys.exit(1)

try:
    session = boto3.Session(profile_name=AWS_PROFILE)
    s3_client = session.client('s3', region_name='us-east-1')
except Exception as e:
    print(f"❌ Error de autenticación AWS SSO: {str(e)}")
    print("👉 Recuerda ejecutar primero: `aws sso login --profile 258827140833_PowerUserAccess`")
    sys.exit(1)

CSV_FOLDER = Path("data/input/csv")
OUTPUT_SQL_PATH = Path("data/output/setup_athena.sql")
OUTPUT_SQL_PATH.parent.mkdir(parents=True, exist_ok=True)

def clean_table_name(filename: str) -> str:
    name = filename.lower()
    name = re.sub(r'\.csv$', '', name)
    name = re.sub(r'^\d+_(?:original_aws_)?', '', name)
    name = re.sub(r'[^a-z0-9_]', '_', name)
    name = re.sub(r'_+', '_', name).strip('_')
    return name

def orquestar_data_lake_s3():
    print(f"📦 [1/3] Verificando existencia de tu bucket S3: '{BUCKET_NAME}'...")
    try:
        s3_client.head_bucket(Bucket=BUCKET_NAME)
        print("   ✅ Bucket localizado y accesible.")
    except ClientError as e:
        if e.response['Error']['Code'] == '404':
            print(f"   ✨ El bucket no existe. Creándolo en la región us-east-1...")
            try:
                s3_client.create_bucket(Bucket=BUCKET_NAME)
                print("   ✅ Bucket creado exitosamente.")
            except Exception as ex:
                print(f"   ❌ No se pudo crear el bucket: {str(ex)}")
                sys.exit(1)
        else:
            print(f"   ❌ Error de S3: {str(e)}")
            sys.exit(1)

    if not CSV_FOLDER.exists():
        print(f"❌ Error local: La ruta origen '{CSV_FOLDER.resolve()}' está ausente.")
        return

    csv_files = list(CSV_FOLDER.glob("*.csv"))
    if not csv_files:
        print(f"⚠️  No se encontraron archivos .csv en '{CSV_FOLDER.resolve()}'")
        return

    athena_ddl_statements = []
    print(f"\n🚀 [2/3] Iniciando normalización adaptativa y carga hacia S3...")
    
    for file_path in csv_files:
        if file_path.name.startswith("__"):
            continue

        table_name = clean_table_name(file_path.name)
        print(f"   👉 Analizando estructuración de: '{file_path.name}'...")
        
        try:
            # 🎯 SNIFFER SEMÁNTICO: Detectar si el archivo usa Pipe o Coma leyendo la cabecera
            with open(file_path, 'r', encoding='utf-8') as f_sniff:
                first_line = f_sniff.readline()
            
            detect_sep = "|" if first_line.count('|') >= first_line.count(',') else ","
            print(f"      ↳ [DETECCIÓN] Separador identificado: '{detect_sep}'")

            df = pd.read_csv(
                file_path, 
                sep=detect_sep, 
                encoding="utf-8", 
                dtype=str, 
                on_bad_lines='skip',
                quoting=3
            )
            
            # Formatear columnas a minúsculas y reemplazar espacios por guiones bajos (Obligatorio en Athena)
            cleaned_columns = [col.strip().lower().replace(' ', '_') for col in df.columns]
            df.columns = cleaned_columns

            # Guardamos el archivo temporal estandarizado con PIPE para homogeneizar el Data Lake en S3
            temp_clean_path = CSV_FOLDER / f"__tmp_clean_{file_path.name}"
            df.to_csv(temp_clean_path, sep="|", index=False, encoding="utf-8")

            s3_key_folder = f"public/{table_name}/"
            s3_target_file = f"{s3_key_folder}{table_name}.csv"

            print(f"      ➔ Almacenando en S3: s3://{BUCKET_NAME}/{s3_target_file} ...")
            s3_client.upload_file(str(temp_clean_path), BUCKET_NAME, s3_target_file)
            
            if temp_clean_path.exists():
                temp_clean_path.unlink()

            # 🔮 CONSTRUCCIÓN DE LA DDL APUNTANDO A LA BD CORRECTA (bbva_poc_migration)
            columns_schema = ",\n    ".join([f"`{col}` STRING" for col in cleaned_columns])
            
            ddl = f"""-- ➔ Estructura para la tabla: bbva_poc_migration.{table_name}
CREATE EXTERNAL TABLE IF NOT EXISTS bbva_poc_migration.{table_name} (
    {columns_schema}
)
ROW FORMAT DELIMITED
FIELDS TERMINATED BY '|' 
STORED AS TEXTFILE
LOCATION 's3://{BUCKET_NAME}/public/{table_name}/'
TBLPROPERTIES ('skip.header.line.count'='1');
\n"""
            athena_ddl_statements.append(ddl)
            print(f"      ✅ Metadatos listos.")

        except Exception as e:
            print(f"      ❌ Error de procesamiento: {str(e)}")

    print(f"\n💾 [3/3] Guardando libreto SQL consolidado para AWS Athena...")
    try:
        with open(OUTPUT_SQL_PATH, 'w', encoding='utf-8') as f_sql:
            f_sql.write("CREATE DATABASE IF NOT EXISTS bbva_poc_migration;\n\n")
            f_sql.writelines(athena_ddl_statements)
        print(f"✅ ¡PROCESO CONCLUIDO! Corre de nuevo las queries de: {OUTPUT_SQL_PATH}")
    except Exception as e:
        print(f"❌ Error guardando el ejecutable SQL: {str(e)}")

if __name__ == "__main__":
    orquestar_data_lake_s3()