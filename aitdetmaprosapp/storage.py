from django.conf import settings
from django.core.files.storage import FileSystemStorage


def image_upload_storage():
    if settings.CLOUDINARY_IMAGES_ENABLED:
        from cloudinary_storage.storage import MediaCloudinaryStorage

        return MediaCloudinaryStorage()
    return FileSystemStorage()
