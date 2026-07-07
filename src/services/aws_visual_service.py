import boto3
import json
from typing import Dict, Any, Optional
from botocore.exceptions import ClientError
from src.utils.logger import get_logger

logger = get_logger(__name__)

class AWSVisualService:

    @staticmethod
    def _get_quicksight_client(profile_name: Optional[str] = None) -> boto3.client:
        """Inicializa de forma segura el cliente de QuickSight utilizando boto3."""
        if profile_name:
            session = boto3.Session(profile_name=profile_name)
            return session.client('quicksight', region_name='us-east-1')
        return boto3.client('quicksight', region_name='us-east-1')

    @classmethod
    def deploy_analysis(
        cls, 
        analysis_id: str,
        name: str,
        definition: Dict[str, Any], 
        account_id: str,
        user_arn: str, 
        group_arn: str, 
        profile_name: Optional[str] = None
    ) -> Optional[str]:
        """
        Envía la definición canónica del layout a la API create_analysis de QuickSight.
        Inyecta automáticamente permisos para el usuario y el grupo administrador.
        """
        client = cls._get_quicksight_client(profile_name)

        # ==========================================================
        # DEFINICIÓN DE PERMISOS VISUALES (Gobierno de Datos)
        # ==========================================================
        permissions = [
            {
                "Principal": user_arn,
                "Actions": [
                    "quicksight:RestoreAnalysis", 
                    "quicksight:UpdateAnalysisPermissions", 
                    "quicksight:DeleteAnalysis", 
                    "quicksight:QueryAnalysis", 
                    "quicksight:DescribeAnalysisPermissions", 
                    "quicksight:DescribeAnalysis", 
                    "quicksight:UpdateAnalysis"
                ]
            },
            {
                "Principal": group_arn,
                "Actions": [
                    "quicksight:RestoreAnalysis", 
                    "quicksight:UpdateAnalysisPermissions", 
                    "quicksight:DeleteAnalysis", 
                    "quicksight:QueryAnalysis", 
                    "quicksight:DescribeAnalysisPermissions", 
                    "quicksight:DescribeAnalysis", 
                    "quicksight:UpdateAnalysis"
                ]
            }
        ]

        logger.info(f"Enviando estructura visual a AWS para compilar el Análisis: {analysis_id}...")
        
        try:
            response = client.create_analysis(
                AwsAccountId=account_id,
                AnalysisId=analysis_id,
                Name=name,
                Permissions=permissions,
                Definition=definition
            )
            analysis_arn = response.get("Arn")
            logger.info(f"✅ ¡Petición de Análisis aceptada por AWS SDK! ARN: {analysis_arn}")
            return analysis_arn
            
        except ClientError as e:
            error_msg = e.response['Error']['Message']
            logger.error(f"❌ Error crítico al enviar la estructura visual a AWS: {error_msg}")
            return None

    @classmethod
    def diagnose_analysis(
        cls, 
        analysis_id: str, 
        account_id: str, 
        profile_name: Optional[str] = None
    ) -> str:
        """
        Consulta la salud y estado del análisis en QuickSight.
        Si la creación falló, extrae y muestra detalladamente los errores lógicos del JSON.
        """
        client = cls._get_quicksight_client(profile_name)
        logger.info(f"Auditando estado de compilación en la nube para el análisis: {analysis_id}...")
        
        try:
            response = client.describe_analysis(
                AwsAccountId=account_id,
                AnalysisId=analysis_id
            )
            
            analysis_data = response.get("Analysis", {})
            status = analysis_data.get("Status")
            errors = analysis_data.get("Errors", [])
            
            logger.info(f"📊 Estado reportado por AWS QuickSight: {status}")
            
            if errors:
                logger.error(f"❌ QuickSight detectó errores de consistencia en el JSON transformado:")
                print(json.dumps(errors, indent=4, ensure_ascii=False))
                return "CREATION_FAILED"
            
            if status in ["CREATION_SUCCESSFUL", "UPDATE_SUCCESSFUL"]:
                logger.info("✅ ¡El Análisis es 100% saludable y está listo para ser visualizado en la consola web!")
                return "SUCCESS"
                
            return str(status)
            
        except Exception as e:
            logger.error(f"Error al auditar la salud del análisis: {str(e)}")
            return "DIAGNOSTIC_ERROR"