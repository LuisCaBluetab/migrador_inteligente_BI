import boto3
from typing import Dict, Any, Optional
from botocore.exceptions import ClientError
from src.utils.logger import get_logger

logger = get_logger(__name__)

class AWSDatasetService:

    @staticmethod
    def _get_quicksight_client(profile_name: Optional[str] = None) -> boto3.client:
        """Inicializa de forma segura el cliente de QuickSight utilizando boto3."""
        if profile_name:
            session = boto3.Session(profile_name=profile_name)
            return session.client('quicksight', region_name='us-east-1')
        return boto3.client('quicksight', region_name='us-east-1')

    @classmethod
    def deploy_dataset(
        cls, 
        payload: Dict[str, Any], 
        user_arn: str, 
        group_arn: str, 
        profile_name: Optional[str] = None
    ) -> Optional[str]:
        """
        Inyecta permisos de acceso y despliega el Dataset en AWS QuickSight.
        Retorna el DataSetArn generado por AWS si la operación es exitosa.
        """
        client = cls._get_quicksight_client(profile_name)
        dataset_id = payload.get("DataSetId")

        # ==========================================================
        # DEFINICIÓN DE PERMISOS (Gobierno de Datos)
        # ==========================================================
        # Otorgamos control total tanto al usuario SSO como al grupo BTAdminGroup
        permissions = [
            {
                "Principal": user_arn,
                "Actions": [
                    "quicksight:DescribeDataSet", 
                    "quicksight:DescribeDataSetPermissions", 
                    "quicksight:PassDataSet", 
                    "quicksight:DescribeIngestion", 
                    "quicksight:ListIngestions", 
                    "quicksight:UpdateDataSet", 
                    "quicksight:DeleteDataSet", 
                    "quicksight:CreateIngestion", 
                    "quicksight:CancelIngestion", 
                    "quicksight:UpdateDataSetPermissions"
                ]
            },
            {
                "Principal": group_arn,
                "Actions": [
                    "quicksight:DescribeDataSet", 
                    "quicksight:DescribeDataSetPermissions", 
                    "quicksight:PassDataSet", 
                    "quicksight:DescribeIngestion", 
                    "quicksight:ListIngestions", 
                    "quicksight:UpdateDataSet", 
                    "quicksight:DeleteDataSet", 
                    "quicksight:CreateIngestion", 
                    "quicksight:CancelIngestion", 
                    "quicksight:UpdateDataSetPermissions"
                ]
            }
        ]

        # Inyectar los permisos directamente en nuestro payload canónico
        payload["Permissions"] = permissions

        logger.info(f"Enviando petición a AWS para crear el Dataset: {dataset_id}...")
        
        try:
            # Desempaquetamos el diccionario directo en los argumentos de la API
            response = client.create_data_set(**payload)
            dataset_arn = response.get("Arn")
            logger.info(f"✅ Dataset creado exitosamente en AWS. ARN: {dataset_arn}")
            return dataset_arn
            
        except ClientError as e:
            error_msg = e.response['Error']['Message']
            logger.error(f"❌ Falló la creación del Dataset en AWS QuickSight: {error_msg}")
            return None