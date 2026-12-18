"""FretScan 本地识谱。"""

from .pdf_vector import PageRecognitionResult, extract_vector_pdf_page
from .pipeline import RecognitionOutput, recognize_documents
from .preprocess import PageInput, load_inputs
from .raster_pipeline import recognize_raster_page
from .cancel import RecognitionCancelled

__all__ = [
    "RecognitionCancelled",
    "PageInput",
    "PageRecognitionResult",
    "RecognitionOutput",
    "load_inputs",
    "recognize_documents",
    "recognize_raster_page",
    "extract_vector_pdf_page",
]
