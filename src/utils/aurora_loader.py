import os
import sys
from pathlib import Path
import pandas as pd
from sqlalchemy import create_engine, text

# ==========================================================
# 🔐 EXTRACCIÓN SEGURA DE VARIABLES DE ENTORNO NATIVAS
# ==========================================================
DB_USER = os.getenv("AURORA_USER")
DB_PASS = os.getenv("AURORA_PASS")
DB_HOST = os.getenv("AURORA_HOST")
DB_PORT = os.getenv("AURORA_PORT", "5432")

# Control de Seguridad: Detener la ejecución si falta infraestructura crítica
if not all([DB_USER, DB_PASS, DB_HOST]):
    print("❌ ERROR DE SEGURIDAD: Faltan variables de entorno obligatorias.")
    print("👉 Asegúrate de ejecutar en tu PowerShell:")
    print("   `$env:AURORA_USER='...'` y `$env:AURORA_PASS='...'` y `$env:AURORA_HOST='...'`")
    sys.exit(1)

# Nombre de la base de datos de emulación para el proyecto BBVA
TARGET_DB_NAME = "bbva_poc_migration"  

# Ruta estándar local hacia la carpeta de datos
CSV_FOLDER = Path("data/input/csv")

# Catálogo vivo de mapeo de archivos a tablas Postgres
MAPE_MIGRACION_CSV = {
    "3_cb_pg_engi_alpha_errors_canales_v3.csv": "t_engi_alpha_errors_canales_v2",
    "3_cb_pg_engi_alpha_errors_kusu_his.csv": "cb_pg_engi_alpha_errors_kusu_his",
    "3_cb_pg_engi_kpis_ivr_call.csv": "t_engi_kpis_ivr_call",
    "3_Geographies - Client 360 - acquiring_service.csv": "pg_ncib_acquiring360",
    "3_t_eng1_report_pqrs.csv": "report_pqrs"
}

def inicializar_infraestructura_aws():
    print("🚀 [1/3] Conectando al motor master de AWS mediante variables de entorno...")
    
    # Conexión inicial segura a la BD por defecto de administración
    master_url = f"postgresql://{DB_USER}:{DB_PASS}@{DB_HOST}:{DB_PORT}/postgres"
    master_engine = create_engine(master_url)
    
    # Forzar modo autocommit requerido por PostgreSQL para la manipulación de BDs
    autocommit_engine = master_engine.execution_options(isolation_level="AUTOCOMMIT")
    
    with autocommit_engine.connect() as conn:
        result = conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{TARGET_DB_NAME}'"))
        db_exists = result.scalar()
        
        if not db_exists:
            print(f"✨ Base de datos '{TARGET_DB_NAME}' no localizada. Creándola de forma autónoma...")
            conn.execute(text(f"CREATE DATABASE {TARGET_DB_NAME}"))
            print(f"✅ Entorno '{TARGET_DB_NAME}' listo.")
        else:
            print(f"ℹ️  Entorno '{TARGET_DB_NAME}' verificado en la nube. Avanzando al aprovisionamiento.")

    print(f"\n🔌 [2/3] Redirigiendo túnel de datos hacia la base de datos destino: '{TARGET_DB_NAME}'...")
    target_url = f"postgresql://{DB_USER}:{DB_PASS}@{DB_HOST}:{DB_PORT}/{TARGET_DB_NAME}"
    target_engine = create_engine(target_url)
    
    print(f"\n📦 [3/3] Iniciando volcado masivo de archivos planos indexados...")
    if not CSV_FOLDER.exists():
        print(f"❌ Error: El directorio local de orígenes '{CSV_FOLDER.resolve()}' está ausente.")
        return

    for csv_file_name, target_table in MAPE_MIGRACION_CSV.items():
        file_path = CSV_FOLDER / csv_file_name
        
        if not file_path.exists():
            print(f"⚠️  Saltando: No se encontró el archivo '{csv_file_name}' en disco.")
            continue
            
        print(f"   👉 Inyectando '{csv_file_name}' ➔ public.{target_table}...")
        
        try:
            # Mantener strings nativos para resguardar la limpieza forense de llaves alfanuméricas
            df = pd.read_csv(file_path, sep=",", encoding="utf-8", dtype=str)
            df.columns = [col.strip().lower() for col in df.columns]
            
            df.to_sql(
                name=target_table,
                con=target_engine,
                schema="public",
                if_exists="replace",
                index=False,
                chunksize=5000
            )
            print(f"      ✅ Éxito: Pobladas {len(df)} filas.")
            
        except Exception as e:
            print(f"      ❌ Error crítico procesando '{target_table}': {str(e)}")

    print("\n" + "="*60 + "\n")
    print("🎯 INFRAESTRUCTURA DE DATOS DESPLEGADA EN AWS CON CREDENCIALES SEGURAS.")

if __name__ == "__main__":
    inicializar_infraestructura_aws()