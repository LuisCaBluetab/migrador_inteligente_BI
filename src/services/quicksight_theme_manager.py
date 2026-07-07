import os
import sys
import boto3
from pathlib import Path
import json
from src.utils.logger import get_logger

logger = get_logger(__name__)

AWS_PROFILE = os.getenv("AWS_PROFILE", "258827140833_PowerUserAccess")
AWS_REGION = "us-east-1"
THEME_ID_BBVA = "theme-bbva-corporate"

try:
    session = boto3.Session(profile_name=AWS_PROFILE, region_name=AWS_REGION)
    qs_client = session.client('quicksight')
except Exception as e:
    logger.error(f"❌ Error inicializando sesión de AWS: {str(e)}")
    sys.exit(1)

def desplegar_o_actualizar_tema_corporativo():
    """
    CONTROL CENTRAL DE DISEÑO:
    Crea o sobreescribe en caliente el tema visual de BBVA en AWS.
    Se ejecuta de forma independiente cuando se requieran cambios de diseño.
    """
    print("\n" + "="*70)
    logger.info("🎨 INICIANDO ACTUALIZACIÓN DEL TEMA VISUAL CORPORATIVO BBVA")
    print("="*70 + "\n")

    # 1. Cargar el Account ID de la configuración global
    infra_config_path = Path("config/aws_infrastructure.json")
    if not infra_config_path.exists():
        logger.error("❌ No se encontró el archivo config/aws_infrastructure.json")
        return
    with open(infra_config_path, 'r') as f:
        account_id = json.load(f).get("aws_account_id")

    # 🎯 CONFIGURACIÓN DEFINITIVA DE COLORES (CORREGIDA)
    config_colores = {
        "DataColorPalette": {
            "Colors": ["#004481", "#1464A5", "#2DCCCD", "#D4ED17", "#F8CD51", "#FB5215", "#673AB7", "#E91E63"],
            "EmptyFillColor": "#F2F2F2"
        },
        "UIColorPalette": {
            "Accent": "#004481",
            "AccentForeground": "#FFFFFF",
            "PrimaryBackground": "#FFFFFF",      # 🎯 CANVAS: El lienzo de fondo de la hoja ahora sí es GRIS CLARO
            "SecondaryBackground": "#F4F6F9",    # 🎯 TILES: Las tarjetas de los gráficos ahora sí son BLANCO PURO
            "PrimaryForeground": "#004481",      
            "SecondaryForeground": "#333333"
        },
        "Sheet": {
            "Tile": {"Border": {"Show": False}}, # Tableros limpios sin bordes marcados
            "TileLayout": {"Gutter": {"Show": True}}
        },
        # ==========================================================
        # 🪐 MOTOR DE TIPOGRAFÍA DE SUBTÍTULOS (AISLADO PARA TEXT BOXES)
        # ==========================================================
        "Typography": {
            "VisualSubtitleFontConfiguration": {
                "FontConfiguration": {
                    "FontSize": {"Absolute": "24px"},   # 🎯 24px solo para los Text Boxes
                    "FontWeight": {"Name": "BOLD"}       # 🎯 Negrilla solo para los Text Boxes
                },
                "TextAlignment": "CENTER"                # 🎯 Centrado solo para los Text Boxes
            }
        }
    }

    try:
        qs_client.describe_theme(AwsAccountId=account_id, ThemeId=THEME_ID_BBVA)
        logger.info(f"🔄 Tema '{THEME_ID_BBVA}' detectado en AWS. Actualizando parámetros en caliente...")
        qs_client.update_theme(
            AwsAccountId=account_id,
            ThemeId=THEME_ID_BBVA,
            Name="BBVA Corporate Theme",
            BaseThemeId="CLASSIC",
            Configuration=config_colores
        )
        logger.info("✅ ¡Tema visual corporativo actualizado con éxito en AWS!")
    except qs_client.exceptions.ResourceNotFoundException:
        logger.info(f"✨ Tema '{THEME_ID_BBVA}' no existe. Creando base de estilos por primera vez...")
        qs_client.create_theme(
            AwsAccountId=account_id,
            ThemeId=THEME_ID_BBVA,
            Name="BBVA Corporate Theme",
            BaseThemeId="CLASSIC",
            Configuration=config_colores
        )
        logger.info("✅ ¡Tema visual corporativo creado con éxito en AWS!")

if __name__ == "__main__":
    desplegar_o_actualizar_tema_corporativo()