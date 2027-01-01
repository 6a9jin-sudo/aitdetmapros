from django.conf import settings
from django.core.files.storage import FileSystemStorage


def image_upload_storage():
    if settings.CLOUDINARY_IMAGES_ENABLED:
        from cloudinary_storage.storage import MediaCloudinaryStorage

        return MediaCloudinaryStorage()
    return FileSystemStorage()


def audio_upload_storage():
    if settings.CLOUDINARY_IMAGES_ENABLED:
        from cloudinary_storage.storage import VideoMediaCloudinaryStorage

        return VideoMediaCloudinaryStorage()
    return FileSystemStorage()


def trained_model_upload_storage():
    if settings.CLOUDINARY_IMAGES_ENABLED:
        from cloudinary_storage.storage import RawMediaCloudinaryStorage

        return RawMediaCloudinaryStorage()
    return FileSystemStorage()
