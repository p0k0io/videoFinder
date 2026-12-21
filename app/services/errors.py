class InvalidVideoError(Exception):
    """El archivo recibido no es un vídeo válido."""


class UnsupportedMediaError(Exception):
    """El contenedor o códec no es compatible con el procesamiento."""


class VideoTooLargeError(Exception):
    """El archivo supera el tamaño máximo configurado."""


class DuplicateVideoError(Exception):
    """Ya existe un vídeo registrado con el mismo SHA-256."""

    def __init__(self, video_id: str, sha256: str):
        super().__init__(f"El vídeo ya existe: {video_id}")
        self.video_id = video_id
        self.sha256 = sha256


class FrameExtractionError(Exception):
    """FFmpeg no pudo extraer los fotogramas."""


class FramesAlreadyExistError(Exception):
    """Ya existe una carpeta de fotogramas para el video_id indicado."""


class InvalidSamplingProfileError(ValueError):
    """El perfil de muestreo solicitado no existe."""


class FingerprintError(Exception):
    """No se pudieron generar o leer las huellas visuales."""


class FingerprintsAlreadyExistError(Exception):
    """Ya existen huellas para el video_id indicado."""


class InvalidFingerprintProfileError(ValueError):
    """El perfil de huellas solicitado no está soportado."""


class PartitionStoreError(Exception):
    """Error en el almacenamiento en particiones."""


class VideoAlreadyPersistedError(PartitionStoreError):
    """El vídeo ya está persistido en las particiones."""


class IndexingError(Exception):
    """Error al construir, actualizar o consultar los índices FAISS."""
