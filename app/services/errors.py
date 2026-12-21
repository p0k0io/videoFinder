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
