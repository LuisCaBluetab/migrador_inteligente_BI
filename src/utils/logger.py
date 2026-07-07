import logging
from pathlib import Path

def get_logger(name: str) -> logging.Logger:
    """
    Configura y retorna un logger industrial que escribe simultáneamente
    en la consola y en un archivo físico de texto dentro de la carpeta /logs.
    """
    logger = logging.getLogger(name)
    
    # Evitamos duplicar handlers si la función se invoca múltiples veces en el ciclo
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        
        # Formato estructurado para marcas de tiempo e importancia del evento
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        
        # 1. Asegurar la existencia de la carpeta de logs local
        log_dir = Path("logs")
        log_dir.mkdir(exist_ok=True)
        
        # 2. Configurar el guardado en archivo de texto (Modo 'Append')
        file_handler = logging.FileHandler(log_dir / "automation_migration.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.setLevel(logging.INFO)
        logger.addHandler(file_handler)
        
        # 3. Configurar la salida en vivo para la pantalla (Consola)
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.setLevel(logging.INFO)
        logger.addHandler(stream_handler)
        
    return logger