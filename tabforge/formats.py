from .exporters import export_gp5_bytes, export_gp7_bytes, export_musicxml_bytes

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".pdf"}
EXPORTERS = {
    "gp": export_gp7_bytes,
    "gp5": export_gp5_bytes,
    "musicxml": export_musicxml_bytes,
}
